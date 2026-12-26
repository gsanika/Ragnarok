"""Spoken reminders, one-phrase routines and personality lines for the voice agent."""
from __future__ import annotations

import datetime as dt
import json
import random
import re
import threading
from pathlib import Path

from .agent import atomic_write_json

UNITS = {"second": 1, "minute": 60, "hour": 3600}
_AMOUNT = r"(\d+) (second|minute|hour)s?"
_CLOCK = r"(?:(today|tomorrow) )?at (\d{1,2})(?:[:.](\d{2}))? ?(a\.?m\.?|p\.?m\.?)?(?: (today|tomorrow))?"


def parse_reminder(said: str, now: dt.datetime | None = None) -> tuple[dt.datetime, str] | None:
    """'remind me in 20 minutes to stretch' or 'remind me to call mom at 6 pm'. None if unclear."""
    now = now or dt.datetime.now()
    said = said.strip().rstrip("!?").removesuffix(".") if not said.strip().lower().endswith(("a.m.", "p.m.")) else said.strip()
    m = re.fullmatch(r"(?:please )?remind me (.+)", said, re.I)
    if not m:
        return None
    rest = m.group(1)
    for when in (rf"in {_AMOUNT}", _CLOCK):
        found = (re.fullmatch(rf"(?P<when>{when}) (?:to |that )?(?P<what>.+)", rest, re.I)
                 or re.fullmatch(rf"(?:to |that )?(?P<what>.+?) (?P<when>{when})", rest, re.I))
        if not found:
            continue
        time_text = found.group("when")
        relative = re.fullmatch(rf"in {_AMOUNT}", time_text, re.I)
        if relative:
            due = now + dt.timedelta(seconds=int(relative.group(1)) * UNITS[relative.group(2).lower()])
            return due, found.group("what")
        day1, hour, minute, half, day2 = re.fullmatch(_CLOCK, time_text, re.I).groups()
        hour, minute = int(hour), int(minute or 0)
        if hour > 23 or minute > 59 or (half and not 1 <= hour <= 12):
            return None
        if half:
            hour = hour % 12 + (12 if half.lower().startswith("p") else 0)
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        day = (day1 or day2 or "").lower()
        if day == "tomorrow":
            due += dt.timedelta(days=1)
        elif due <= now:
            # "at 6" said at 3 pm means 6 this evening; otherwise it is the next day.
            later = due + dt.timedelta(hours=12)
            due = later if not half and hour < 12 and later > now else due + dt.timedelta(days=1)
        return due, found.group("what")
    return None


class Reminders:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "reminders.json"
        self._lock = threading.Lock()

    def _load(self) -> list[dict]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []

    def add(self, due: dt.datetime, text: str) -> str:
        with self._lock:
            atomic_write_json(self.path, self._load() + [{"due": due.isoformat(timespec="seconds"), "text": text}])
        day = "" if due.date() == dt.date.today() else due.strftime(" on %d %B")
        return f"I'll remind you to {text} at {due.strftime('%I:%M %p').lstrip('0')}{day}."

    def pending(self) -> list[dict]:
        return sorted(self._load(), key=lambda r: r["due"])

    def pop_due(self, now: dt.datetime | None = None) -> list[str]:
        stamp = (now or dt.datetime.now()).isoformat(timespec="seconds")
        with self._lock:
            items = self._load()
            due = [r for r in items if r["due"] <= stamp]
            if due:
                atomic_write_json(self.path, [r for r in items if r["due"] > stamp])
        return [r["text"] for r in due]


DEFAULT_ROUTINES = {
    "study mode": ["open vs code", "open notepad", "remind me in 25 minutes to take a break"],
    "break time": ["play pause", "remind me in 5 minutes to get back to work"],
    "good night": ["mute", "lock the screen"],
}


def load_routines(data_dir: Path) -> dict[str, list[str]]:
    """data/routines.json is written on first use so it is easy to edit."""
    path = Path(data_dir) / "routines.json"
    if not path.exists():
        atomic_write_json(path, DEFAULT_ROUTINES)
    try:
        return {k.lower(): list(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
    except (OSError, json.JSONDecodeError, AttributeError, TypeError):
        return DEFAULT_ROUTINES


_VERBS = r"(?:open|launch|start|close|search|google|find|take|lock|mute|volume|play|next|previous|remind|go to|visit)"
_PREFIX = r"^(?:please |start |switch to |activate )+"


def phrase(said: str) -> str:
    """How a spoken phrase is compared: no punctuation at the ends, no 'please' or 'start'."""
    return re.sub(_PREFIX, "", said.strip().rstrip(".!?"), flags=re.I).lower()


def parse_teaching(said: str) -> tuple[str, list[str]] | None:
    """'when I say project time, open vs code then open github.com' -> (name, steps)."""
    m = re.fullmatch(rf"(?:please )?when(?:ever)? i say (.+?)[,:]? (?=(?:please )?{_VERBS}\b)(.+)",
                     said.strip().rstrip(".!?"), re.I)
    if not m:
        return None
    split = rf",? (?:and )?then |, (?:and )?(?={_VERBS}\b)| and (?={_VERBS}\b)"
    steps = [s.strip(" .,") for s in re.split(split, m.group(2), flags=re.I)]
    return phrase(m.group(1).strip(" \"',")), [s for s in steps if s]


def save_routine(data_dir: Path, name: str, steps: list[str] | None) -> bool:
    """Add or replace a routine; steps=None removes it. False if there was nothing to remove."""
    routines = load_routines(data_dir)
    if steps is None:
        if routines.pop(name, None) is None:
            return False
    else:
        routines[name] = steps
    atomic_write_json(Path(data_dir) / "routines.json", routines)
    return True


# Added only after a command succeeded. Errors and confirmations stay plain.
LINES = {
    "normal": [],
    "sarcastic": ["Done. Try not to look so surprised.", "Another heroic feat of clicking, handled.",
                  "There. You may now resume pretending to work."],
    "viking": ["By Odin, it is done!", "The deed is done. Fetch the mead!", "Victory! The bards will sing of this."],
    "filmy": ["Picture abhi baaki hai, mere dost!", "Mission successful. Cue the background music!",
              "Ho gaya! Interval ke baad aur action."],
}


class Personality:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "personality.txt"
        saved = self.path.read_text(encoding="utf-8").strip() if self.path.exists() else ""
        self.mode = saved if saved in LINES else "normal"

    def set(self, mode: str) -> str:
        self.mode = mode
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(mode, encoding="utf-8")
        return f"{mode.title()} mode on. " + (random.choice(LINES[mode]) if LINES[mode] else "")

    def flavour(self, result: str) -> str:
        return f"{result}. {random.choice(LINES[self.mode])}" if LINES[self.mode] else result
