"""Answer sooner: speak sentences as they are written, and skip a second model call when a tool says it all."""
from __future__ import annotations

import queue
import re
import threading

_END = re.compile(r"(?<=[.!?])\s+|\n+")
_DONE = {"add_task", "add_event", "complete_task", "write_note", "send_email", "delete_note", "delete_event",
         "open_app", "open_website", "search_web", "media_control", "system_status", "take_screenshot",
         "lock_screen", "close_app"}
_SHOW = {"list_tasks", "list_events", "list_notes", "check_email", "find_files"}
_ASKS_TO_SEE = re.compile(r"\W*(?:show|list|check|find|what (?:are|is|do i have)|do i have|any)\b", re.I)
_SEVERAL = re.compile(r"\b(?:and|then|also)\b|,", re.I)


def direct_reply(skill: str, result: str, said: str) -> str | None:
    """The tool's own result as the reply, when nothing is left for the model to add."""
    if result.startswith(("error", "PENDING")) or _SEVERAL.search(said):
        return None
    if skill in _DONE:
        return f"Done: {result}"
    if skill in _SHOW and _ASKS_TO_SEE.match(said):
        return result
    return None


class Sentences:
    """Collect streamed text and hand over each finished sentence, on its own thread."""

    def __init__(self, say):
        self.text, self._pending, self._jobs = "", "", queue.Queue()
        self._say = say
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    def _work(self) -> None:
        while (sentence := self._jobs.get()) is not None:
            self._say(sentence)

    def feed(self, token: str) -> None:
        self.text += token
        if self.text.lstrip().startswith("{"):       # a tool call written out as text: never read it aloud
            return
        self._pending += token
        *ready, self._pending = _END.split(self._pending)
        for sentence in ready:
            if sentence.strip():
                self._jobs.put(sentence.strip())

    def finish(self) -> None:
        if self._pending.strip():
            self._jobs.put(self._pending.strip())
        self._pending = ""
        self._jobs.put(None)
        self._thread.join()
