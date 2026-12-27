"""Speak commands with the system voice, transcribe them with Whisper, and check they are understood."""
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

from ragnarok.voice import WAKE, quick_command

COMMANDS = {"Ragnarok, open notepad": "open_app", "Ragnarok, volume up": "media_control",
            "Ragnarok, what is my battery level": "system_status", "Ragnarok, take a screenshot": "take_screenshot",
            "Ragnarok, lock the screen": "lock_screen", "Ragnarok, search for python internships": "search_web"}



def samples(path) -> np.ndarray:
    """16 kHz mono floats, which is what the app gets from the microphone."""
    with wave.open(str(path)) as f:
        data = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        data = data.reshape(-1, f.getnchannels()).mean(axis=1)
        length = int(len(data) * 16000 / f.getframerate())
    return np.interp(np.linspace(0, len(data), length, endpoint=False), np.arange(len(data)), data).astype(np.float32)


folder = Path(tempfile.mkdtemp())
files = {}
for i, text in enumerate(COMMANDS):
    files[text] = folder / f"{i}.wav"
    # pyttsx3 wrote empty files on CI, so ask Windows speech directly.
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    f"$s.SetOutputToWaveFile('{files[text]}'); $s.Speak('{text}'); $s.Dispose()"], check=True)
    print(f"{text!r}: {len(samples(files[text])) / 16000:.1f}s of audio")

model = WhisperModel(sys.argv[1] if len(sys.argv) > 1 else "base", device="cpu", compute_type="int8")
passed = 0
for text, skill in COMMANDS.items():
    start = time.time()
    segments, _ = model.transcribe(samples(files[text]), language="en", vad_filter=True)
    heard = " ".join(s.text.strip() for s in segments)
    wake = WAKE.match(heard)
    match = quick_command(heard[wake.end():]) if wake else None
    ok = bool(match and match[0] == skill)
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  said={text!r} heard={heard!r} ({time.time() - start:.1f}s)", flush=True)
print(f"{passed}/{len(COMMANDS)} voice commands understood")
sys.exit(0 if passed == len(COMMANDS) else 1)
