"""Sandboxed execution (FR2.3).

Two backends:
  * docker  - no network, read-only root, memory/CPU/pid caps (used when `docker` works)
  * process - isolated interpreter (-I), empty env, throwaway cwd, rlimits on CPU, memory,
              file size and process count, hard wall-clock timeout (POSIX only)
The process backend does NOT block network access; prefer docker for untrusted code.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass

MAX_OUT = 8000
IMAGE = "python:3.12-slim"


@dataclass
class SandboxResult:
    ok: bool
    stdout: str
    stderr: str
    returncode: int
    timed_out: bool = False
    backend: str = "process"

    def text(self) -> str:
        out = self.stdout.strip()
        if self.timed_out:
            return f"error: timed out\n{out}"
        if not self.ok:
            return f"error (exit {self.returncode}): {self.stderr.strip()[-1500:]}\n{out}".strip()
        return out or "(no output)"


def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


def _image_ready() -> bool:
    """Download the image before the run, so the download doesn't count against the code's time limit."""
    try:
        if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=15).returncode == 0:
            return True
        return subprocess.run(["docker", "pull", IMAGE], capture_output=True, timeout=300).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _process_env() -> dict:
    """Nearly empty environment. Windows needs SYSTEMROOT for Python to work properly."""
    if os.name == "nt":
        return {k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    return {"PATH": "/usr/bin:/bin"}


def _limits(cpu_s: int, mem_mb: int):
    def apply():
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        resource.setrlimit(resource.RLIMIT_AS, (mem_mb * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_FSIZE, (10 * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
        os.setsid()
    return apply


def _run_windows_limited(cmd: list[str], work: str, timeout: int, mem_mb: int):
    """Limit a Windows child process with a job object."""
    if os.name != "nt":
        raise RuntimeError("Windows job-object sandbox is only available on Windows")

    import ctypes
    from ctypes import wintypes

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.windll.kernel32
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError("CreateJobObjectW failed")
    try:
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info.ProcessMemoryLimit = mem_mb * 1024 * 1024
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise OSError("SetInformationJobObject failed")

        create_suspended = 0x4
        p = subprocess.Popen(cmd, cwd=work, env=_process_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, creationflags=create_suspended)
        if not kernel32.AssignProcessToJobObject(job, p._handle):
            p.kill()
            raise OSError("AssignProcessToJobObject failed")

        class THREADENTRY32(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ThreadID", wintypes.DWORD),
                ("th32OwnerProcessID", wintypes.DWORD),
                ("tpBasePri", ctypes.c_long),
                ("tpDeltaPri", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
            ]

        snapshot = kernel32.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD
        if snapshot == ctypes.c_void_p(-1).value:
            p.kill()
            raise OSError("CreateToolhelp32Snapshot failed")
        try:
            thread = THREADENTRY32()
            thread.dwSize = ctypes.sizeof(thread)
            if not kernel32.Thread32First(snapshot, ctypes.byref(thread)):
                p.kill()
                raise OSError("Thread32First failed")
            resumed = False
            while True:
                if thread.th32OwnerProcessID == p.pid:
                    thread_handle = kernel32.OpenThread(0x2, False, thread.th32ThreadID)  # THREAD_SUSPEND_RESUME
                    if thread_handle:
                        kernel32.ResumeThread(thread_handle)
                        kernel32.CloseHandle(thread_handle)
                        resumed = True
                        break
                if not kernel32.Thread32Next(snapshot, ctypes.byref(thread)):
                    break
        finally:
            kernel32.CloseHandle(snapshot)
        if not resumed:
            p.kill()
            raise OSError("Could not resume Windows sandbox process")

        timed_out = False
        try:
            stdout, stderr = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kernel32.TerminateJobObject(job, 1)
            stdout, stderr = p.communicate(timeout=5)
        return p.returncode, stdout[:MAX_OUT], stderr[:MAX_OUT], timed_out
    finally:
        kernel32.CloseHandle(job)


def run_python(code: str, timeout: int = 10, mem_mb: int = 256, backend: str = "auto") -> SandboxResult:
    use_docker = backend == "docker" or (backend == "auto" and docker_available() and _image_ready())
    with tempfile.TemporaryDirectory(prefix="ragnarok-sbx-") as work:
        path = os.path.join(work, "main.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write(code)
        container = f"ragnarok-{uuid.uuid4().hex[:12]}"
        limit = timeout + 20 if use_docker else timeout       # starting a container is not the code's time
        if use_docker:
            cmd = ["docker", "run", "--rm", "--name", container, "--network", "none", "--read-only", "--memory", f"{mem_mb}m",
                   "--cpus", "1", "--pids-limit", "64", "-v", f"{work}:/work:ro", "-w", "/work",
                   IMAGE, "python", "-I", "main.py"]
            kwargs = {}
            name = "docker"
        else:
            cmd = [sys.executable, "-I", path]
            kwargs = {"preexec_fn": _limits(timeout + 1, mem_mb)} if os.name == "posix" else {}
            name = "process"
        try:
            if name == "process" and os.name == "nt":
                returncode, stdout, stderr, timed_out = _run_windows_limited(cmd, work, timeout, mem_mb)
                return SandboxResult(returncode == 0, stdout, stderr, returncode, timed_out=timed_out, backend=name)
            p = subprocess.run(cmd, cwd=work, env=_process_env() if name == "process" else None,
                               capture_output=True, text=True, timeout=limit, **kwargs)
            return SandboxResult(p.returncode == 0, p.stdout[:MAX_OUT], p.stderr[:MAX_OUT], p.returncode, backend=name)
        except subprocess.TimeoutExpired as e:
            if use_docker:                                    # killing the client leaves the container running
                subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=30)
            out = (e.stdout or b"")
            out = out.decode() if isinstance(out, bytes) else out
            return SandboxResult(False, out[:MAX_OUT], "", -1, timed_out=True, backend=name)
