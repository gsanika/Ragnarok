"""Speak commands with the system voice, transcribe them with Whisper, and check they are understood."""
import sys
import tempfile
import time
from pathlib import Path

import pyttsx3
from faster_whisper import WhisperModel

from ragnarok.voice import WAKE, quick_command

COMMANDS = {"Ragnarok, open notepad": "open_app", "Ragnarok, volume up": "media_control",
            "Ragnarok, what is my battery level": "system_status", "Ragnarok, take a screenshot": "take_screenshot",
            "Ragnarok, lock the screen": "lock_screen", "Ragnarok, search for python internships": "search_web"}

folder = Path(tempfile.mkdtemp())
engine = pyttsx3.init()
files = {}
for i, text in enumerate(COMMANDS):
    files[text] = folder / f"{i}.wav"
    engine.save_to_file(text, str(files[text]))
engine.runAndWait()

model = WhisperModel(sys.argv[1] if len(sys.argv) > 1 else "base", device="cpu", compute_type="int8")
passed = 0
for text, skill in COMMANDS.items():
    start = time.time()
    segments, _ = model.transcribe(str(files[text]), language="en", vad_filter=True)
    heard = " ".join(s.text.strip() for s in segments)
    wake = WAKE.match(heard)
    match = quick_command(heard[wake.end():]) if wake else None
    ok = bool(match and match[0] == skill)
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  said={text!r} heard={heard!r} ({time.time() - start:.1f}s)", flush=True)
print(f"{passed}/{len(COMMANDS)} voice commands understood")
sys.exit(0 if passed == len(COMMANDS) else 1)
