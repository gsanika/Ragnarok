import datetime as dt

import pytest

from ragnarok.agent import Agent
from ragnarok.config import Config
from ragnarok.instant import instant_reply
from ragnarok.memory import HashEmbedder, MemoryManager, MemoryStore
from ragnarok.permissions import Policy
from ragnarok.runtime import Runtime
from ragnarok.skills import SkillRegistry

NOW = dt.datetime(2026, 12, 28, 18, 5)        # a Monday


class NoModel:
    def chat(self, messages, tools=None):
        raise AssertionError("this must not need the model")


def test_everyday_requests_skip_the_model(tmp_path):
    rt = Runtime(Config(data_dir=tmp_path), llm=NoModel(), embedder=HashEmbedder())
    assert rt.chat("Add a task called revise DBMS by Friday.").startswith("Added task: revise DBMS, due ")
    assert "revise DBMS" in rt.chat("show my tasks")
    assert "3973" in rt.chat("calculate 137 * 29") and "3973" in rt.chat("what is 137 * 29?")
    assert rt.chat("what time is it").startswith("It is ")
    assert rt.chat("list my notes") == "(none)"
    rt.close()


def test_dates_are_worked_out(tmp_path):
    seen = []
    registry = SkillRegistry()
    registry.register(name="add_task", description="x")(lambda title, project="", due="": seen.append((title, due)) or "ok")
    say = lambda text: instant_reply(text, registry, Policy("assistant"), NOW)
    say("add a task submit form by friday")
    say("add task call Sam due tomorrow")
    assert seen == [("submit form", "2027-01-01"), ("call Sam", "2026-12-29")]


@pytest.mark.parametrize("said", ["add a task submit form next week", "add a task buy milk then email Sam",
                                  "add a task call mom at 5", "what is normalization", "what is 3", "calculate my marks",
                                  "show my tasks for the project"])
def test_anything_more_goes_to_the_model(said):
    registry = SkillRegistry()
    registry.register(name="add_task", description="x")(lambda *a: pytest.fail("ran"))
    assert instant_reply(said, registry, Policy("assistant"), NOW) is None


def test_viewer_cannot_add(tmp_path):
    registry = SkillRegistry()
    registry.register(name="add_task", description="x")(lambda *a: pytest.fail("ran"))
    assert instant_reply("add a task x", registry, Policy("viewer"), NOW) is None


def test_memory_step_only_after_something_about_the_user(tmp_path):
    class Counting:
        calls = 0

        def chat(self, messages, tools=None):
            Counting.calls += 1
            return {"role": "assistant", "content": "[]"}

    agent = Agent(Counting(), SkillRegistry(), Config(data_dir=tmp_path), memory=MemoryManager(MemoryStore(tmp_path), HashEmbedder()))
    agent.background_learning = True
    agent.run("open the window")
    agent.wait_for_memory()
    assert Counting.calls == 1
    agent.run("my exam is in May")
    agent.wait_for_memory()
    assert Counting.calls == 3
