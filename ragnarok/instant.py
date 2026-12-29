"""Everyday requests answered straight from the skill, without waiting for the language model.

Only whole, unmistakable sentences match. Anything with more in it goes to the model as before.
"""
from __future__ import annotations

import datetime as dt
import re

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WHEN = rf"today|tomorrow|{'|'.join(_DAYS)}"
_TIME = re.compile(r"(?:what(?:'s| is)? (?:the )?time(?: is it)?(?: now)?|what time is it(?: now)?)", re.I)
_DATE = re.compile(r"(?:what(?:'s| is)? (?:the date|today's date|the date today)|what day is it(?: today)?)", re.I)
_SUM = re.compile(r"(?:what(?:'s| is)|calculate) ([\d\s.()+*/%-]*\d[\d\s.()]*)", re.I)
_ADD = re.compile(rf"(?:please )?add (?:a )?(?:task|to-?do)(?: called| named| to|:)? (?P<title>.+?)(?: (?:by|due|on|for) (?P<when>{_WHEN}))?", re.I)
_UNSURE = re.compile(r"\b(?:then|and (?:email|send|save|remind|add)|next|week|month|january|february|march|april|may|june|july|"
                     r"august|september|october|november|december|at \d|in \d|\d(?:st|nd|rd|th)|tonight|" + _WHEN + r")\b", re.I)
_SIMPLE = [(re.compile(p, re.I), skill) for p, skill in (
    (r"(?:(?:show|list)(?: me)?(?: my)?(?: open)? tasks|what (?:are my tasks|tasks do i have(?: open)?))", "list_tasks"),
    (r"(?:(?:show|list)(?: me)?(?: my)? (?:events|calendar)|what(?:'s| is) on my calendar)", "list_events"),
    (r"(?:show|list)(?: me)?(?: my)? notes", "list_notes"))]
_DONE = re.compile(r"(?:complete|finish|tick off) task ([0-9a-f]{6})", re.I)


def _day(word: str, today: dt.date) -> str:
    word = word.lower()
    ahead = {"today": 0, "tomorrow": 1}.get(word)
    if ahead is None:
        ahead = (_DAYS.index(word) - today.weekday()) % 7 or 7
    return (today + dt.timedelta(days=ahead)).isoformat()


def instant_reply(text: str, registry, policy, now: dt.datetime | None = None) -> str | None:
    """The reply, or None if this needs the model."""
    said = text.strip().rstrip(".!?")
    now = now or dt.datetime.now()
    if _TIME.fullmatch(said):
        return f"It is {now:%I:%M %p}."
    if _DATE.fullmatch(said):
        return f"Today is {now:%A, %d %B %Y}."

    skill, args = None, []
    if m := _ADD.fullmatch(said):
        title = m.group("title").strip()
        if _UNSURE.search(title):
            return None
        due = _day(m.group("when"), now.date()) if m.group("when") else ""
        skill, args = "add_task", [title, "", due]
    elif m := _DONE.fullmatch(said):
        skill, args = "complete_task", [m.group(1).lower()]
    elif (m := _SUM.fullmatch(said)) and re.search(r"\d\s*[+*/%-]|\)\s*[+*/%-]", m.group(1)):
        skill, args = "calculate", [m.group(1).strip()]
    else:
        skill = next((s for pattern, s in _SIMPLE if pattern.fullmatch(said)), None)

    found = registry.get(skill) if skill else None
    if found is None or found.risky or not policy.allows(skill):
        return None                       # let the normal path handle, explain or refuse it
    try:
        result = str(found.func(*args))
    except Exception:
        return None
    if skill == "add_task":
        return f"Added task: {args[0]}" + (f", due {args[2]}." if args[2] else ".")
    return result
