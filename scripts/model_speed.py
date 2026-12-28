"""How fast and how reliable is a chat model at picking tools? Set RAGNAROK_CHAT_MODEL to choose it."""
import os
import statistics
import time

from ragnarok import selftest
from ragnarok.config import Config
from ragnarok.llm import OllamaClient


class Timed(OllamaClient):
    times: list[float] = []

    def chat(self, *args, **kwargs):
        start = time.time()
        try:
            return super().chat(*args, **kwargs)
        finally:
            self.times.append(time.time() - start)


llm = Timed(Config())
llm.warm_up()
checks = selftest.model_checks(llm)
passed = sum(c.status == selftest.PASS for c in checks)
for c in checks:
    print(f"{c.status}  {c.name}  {c.detail}")
line = f"{llm.config.chat_model}: {passed}/{len(checks)} correct, typical model call {statistics.median(llm.times):.0f}s"
print(line)
if os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
        f.write(line + "\n")
