"""Answer sooner: speak sentences as they are written."""
from __future__ import annotations

import queue
import re
import threading

_END = re.compile(r"(?<=[.!?])\s+|\n+")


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
