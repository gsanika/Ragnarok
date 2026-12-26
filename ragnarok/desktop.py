"""Laptop control skills. A fixed set of actions: there is no 'run any command' skill.

Opening executables, shells and URLs that carry data in them is refused, so text the model
reads (mail, files) cannot turn into code execution or a silent upload through these skills.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"

# spoken name -> (Windows target, macOS app, Linux program)
APPS = {
    "notepad": ("notepad", "TextEdit", "gedit"),
    "calculator": ("calc", "Calculator", "gnome-calculator"),
    "paint": ("mspaint", None, None),
    "file explorer": ("explorer", "Finder", "nautilus"),
    "chrome": ("chrome", "Google Chrome", "google-chrome"),
    "edge": ("msedge", "Microsoft Edge", "microsoft-edge"),
    "firefox": ("firefox", "Firefox", "firefox"),
    "vs code": ("code", "Visual Studio Code", "code"),
    "spotify": ("spotify:", "Spotify", "spotify"),
    "settings": ("ms-settings:", "System Settings", "gnome-control-center"),
}
BLOCKED_APPS = ("powershell", "command prompt", "cmd", "terminal", "registry", "regedit", "uninstall", "run")
SAFE_FILES = {".pdf", ".txt", ".md", ".docx", ".xlsx", ".pptx", ".csv", ".png", ".jpg", ".jpeg", ".mp3", ".mp4", ".wav"}
FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")
MEDIA_KEYS = {"volume up": 0xAF, "volume down": 0xAE, "mute": 0xAD, "play pause": 0xB3, "next": 0xB0, "previous": 0xB1}


def _launch(target: str) -> None:
    if WINDOWS:
        os.startfile(shutil.which(target) or target)      # type: ignore[attr-defined]
    elif MAC:
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


def _start_menu() -> dict[str, str]:
    """Installed Windows apps, from Start menu shortcuts."""
    found = {}
    for var in ("APPDATA", "PROGRAMDATA"):
        root = Path(os.environ.get(var, "")) / "Microsoft/Windows/Start Menu/Programs"
        if os.environ.get(var) and root.is_dir():
            for link in root.rglob("*.lnk"):
                found[link.stem.lower()] = str(link)
    return found


def open_app(name: str) -> str:
    key = name.lower().strip().removeprefix("the ").removesuffix(" app")
    key = {"google chrome": "chrome", "visual studio code": "vs code", "explorer": "file explorer"}.get(key, key)
    if any(word in key.split() or word == key for word in BLOCKED_APPS):
        return f"error: opening '{name}' by voice is not allowed."
    if key in APPS:
        target = APPS[key][0 if WINDOWS else 1 if MAC else 2]
        if target is None:
            return f"error: '{name}' is not available on this system."
        if MAC:
            subprocess.Popen(["open", "-a", target])
        elif WINDOWS:
            _launch(target)
        elif shutil.which(target):
            subprocess.Popen([target])
        else:
            return f"error: '{name}' is not installed."
        return f"opened {key}"
    menu = _start_menu() if WINDOWS else {}
    match = next((p for n, p in sorted(menu.items(), key=lambda i: len(i[0]))
                  if key in n and not any(b in n for b in BLOCKED_APPS)), None)
    if not match:
        return f"error: I could not find an app called '{name}'."
    _launch(match)
    return f"opened {Path(match).stem}"


def open_website(url: str) -> str:
    url = url.strip() if "://" in url else "https://" + url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or "." not in parts.netloc or " " in url:
        return "error: that is not a web address."
    if parts.query or parts.fragment or "@" in parts.netloc:
        return "error: only plain web addresses can be opened. Use search_web to search."
    webbrowser.open(url)
    return f"opened {url}"


def search_web(query: str) -> str:
    webbrowser.open("https://www.google.com/search?q=" + quote_plus(query[:200]))
    return f"searching the web for {query[:200]}"


def find_files(name: str) -> str:
    """Search the usual user folders by file name."""
    wanted, hits, seen = name.lower().strip(), [], 0
    for folder in FOLDERS:
        for root, dirs, files in os.walk(Path.home() / folder):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "node_modules"]
            for f in files:
                seen += 1
                if wanted in f.lower():
                    hits.append(str(Path(root) / f))
            if len(hits) >= 10 or seen > 50_000:
                return "\n".join(hits[:10]) or "no matching files"
    return "\n".join(hits[:10]) or "no matching files"


def open_file(path: str) -> str:
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.home() / target
    target = target.resolve()
    if Path.home().resolve() not in target.parents:
        return "error: only files inside your user folder can be opened."
    if not target.exists():
        return "error: that file does not exist."
    if not target.is_dir() and target.suffix.lower() not in SAFE_FILES:
        return f"error: opening {target.suffix or 'this kind of'} files is not allowed."
    _launch(str(target))
    return f"opened {target.name}"


def media_control(action: str) -> str:
    code = MEDIA_KEYS.get(action.lower().strip())
    if code is None:
        return f"error: unknown action. Use one of: {', '.join(MEDIA_KEYS)}."
    if not WINDOWS:
        return "error: media control is only supported on Windows."
    presses = 5 if "volume" in action else 1          # one press is only 2% volume
    for _ in range(presses):
        ctypes.windll.user32.keybd_event(code, 0, 0, 0)
        ctypes.windll.user32.keybd_event(code, 0, 2, 0)
    return f"done: {action}"


def system_status() -> str:
    disk = shutil.disk_usage(Path.home())
    text = f"{disk.free / 1e9:.0f} GB free of {disk.total / 1e9:.0f} GB disk"
    if WINDOWS:
        class Power(ctypes.Structure):
            _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("percent", ctypes.c_ubyte),
                        ("saver", ctypes.c_byte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
        power = Power()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)) and power.percent <= 100:
            text = f"battery {power.percent}%{' and charging' if power.ac == 1 else ''}, " + text
    return text


def take_screenshot() -> str:
    try:
        from PIL import ImageGrab
        import time
        path = Path.home() / "Pictures" / f"ragnarok-{time.strftime('%Y%m%d-%H%M%S')}.png"
        path.parent.mkdir(exist_ok=True)
        ImageGrab.grab().save(path)
    except Exception as e:
        return f"error: screenshot failed ({type(e).__name__})."
    return f"saved screenshot to {path}"


def lock_screen() -> str:
    if not WINDOWS:
        return "error: locking is only supported on Windows."
    ctypes.windll.user32.LockWorkStation()
    return "locked the screen"


def close_app(name: str) -> str:
    key = name.lower().strip()
    if key not in APPS or key in ("file explorer", "settings"):
        return f"error: I can't close '{name}'."
    target = APPS[key][0 if WINDOWS else 1 if MAC else 2]
    if target is None:
        return f"error: '{name}' is not available on this system."
    image = {"calc": "CalculatorApp", "spotify:": "spotify", "code": "Code"}.get(target, target)
    cmd = ["taskkill", "/IM", f"{image}.exe"] if WINDOWS else ["pkill", "-x", image]
    done = subprocess.run(cmd, capture_output=True).returncode == 0
    return f"closed {key}" if done else f"error: {key} does not seem to be running."


SKILLS = [
    (open_app, "Open an application on this laptop, e.g. notepad, chrome, vs code, spotify.", False),
    (open_website, "Open a web address in the browser, e.g. youtube.com.", False),
    (search_web, "Search the web in the browser.", False),
    (find_files, "Find files by name in Desktop, Documents, Downloads and media folders.", False),
    (open_file, "Open a document, picture, media file or folder by its path.", False),
    (media_control, "Volume and media keys: volume up, volume down, mute, play pause, next, previous.", False),
    (system_status, "Battery level and free disk space of this laptop.", False),
    (take_screenshot, "Take a screenshot and save it to Pictures.", False),
    (lock_screen, "Lock the laptop screen.", False),
    (close_app, "Close a running application (unsaved work may prompt or be lost).", True),
]


def register_desktop(registry) -> None:
    for func, description, risky in SKILLS:
        registry.register(description=description, risky=risky)(func)
