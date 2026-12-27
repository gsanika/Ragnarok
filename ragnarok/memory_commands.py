"""Spoken or typed memory commands that work every time, without asking the language model."""
from __future__ import annotations

import re

_REMEMBER = re.compile(r"(?:please )?remember(?: that|:|,)? (?!to\b|when\b|if\b)((?:(?:that )?(?:my|i|i'm|the|our)\b).+)", re.I)
_LIST = re.compile(r"(?:what do you (?:remember|know)(?: about me)?|(?:show |list )?my memories)", re.I)
_ABOUT = re.compile(r"what do you (?:remember|know) about (.+)", re.I)
FORGET = re.compile(r"(?:please )?forget memory (?:number )?#?(\d+)", re.I)


def memory_command(text: str, memory, policy) -> str | None:
    """The reply to a memory command, or None if the text is something else."""
    said = text.strip().rstrip(".!?")
    if m := _REMEMBER.fullmatch(said):
        skill, run = "remember", lambda: f"Got it. I saved that as memory {memory.remember(m.group(1), importance=0.7, source='user')}."
    elif _LIST.fullmatch(said):
        skill, run = "recall", lambda: _listing(memory.store.facts(), "I don't have any memories yet.")
    elif m := _ABOUT.fullmatch(said):
        skill, run = "recall", lambda: _listing(memory.recall(m.group(1), k=5), f"I don't remember anything about {m.group(1)}.")
    elif m := FORGET.fullmatch(said):
        skill, run = "forget", lambda: "Forgotten." if memory.delete(int(m.group(1))) else "There is no memory with that number."
    else:
        return None
    if not policy.allows(skill):
        return f"I'm not allowed to do that in the {policy.role} role."
    return run()


def _listing(facts, empty: str) -> str:
    return "\n".join(f"{f.id}. {f.text}" for f in facts) or empty
