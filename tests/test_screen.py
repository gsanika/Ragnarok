import json

import httpx
import pytest

from ragnarok import screen
from ragnarok.config import Config
from ragnarok.llm import OllamaClient, OllamaError
from ragnarok.permissions import Policy
from ragnarok.skills import SkillRegistry
from ragnarok.voice import VoiceAgent


@pytest.mark.parametrize("said, question", [
    ("what's this error", "what's this error"),
    ("what is on my screen", "what is on my screen"),
    ("explain this screen", "explain this screen"),
    ("look at my screen and tell me what to click", "tell me what to click"),
    ("fix this error", "fix this error"),
])
def test_screen_questions(said, question):
    assert screen.screen_question(said) == question


@pytest.mark.parametrize("said", ["open notepad", "lock the screen", "take a screenshot", "what's on today"])
def test_other_requests_are_not_screen_questions(said):
    assert screen.screen_question(said) is None


class FakeLLM:
    def __init__(self):
        self.asked = []

    def see(self, prompt, image):
        self.asked.append((prompt, image))
        return "A file is missing."


class Runtime:
    def __init__(self, data_dir, role="assistant"):
        self.config = Config(data_dir=data_dir)
        self.llm, self.policy, self.registry = FakeLLM(), Policy(role), SkillRegistry()
        self.history = []
        log = type("Log", (), {"record": lambda _, *a, **k: None})()
        self.agent = type("Agent", (), {"log": log, "history": self.history})()

    def chat(self, text):
        raise AssertionError("screen questions must not reach the tool-using agent")


def test_answers_from_the_screen_without_touching_the_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "capture", lambda: b"png")
    rt = Runtime(tmp_path)
    assert VoiceAgent(rt, None, lambda _: None).handle("What's this error?") == "A file is missing."
    prompt, image = rt.llm.asked[0]
    assert image == b"png" and prompt.endswith("what's this error")
    assert rt.history == []


def test_viewer_role_cannot_look(tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "capture", lambda: pytest.fail("captured"))
    said = VoiceAgent(Runtime(tmp_path, "viewer"), None, lambda _: None).handle("explain this screen")
    assert "not allowed" in said


def _client(handler):
    client = OllamaClient(Config())
    client._http = httpx.Client(base_url="http://test", transport=httpx.MockTransport(handler))
    return client


def test_see_sends_the_picture_and_no_tools():
    def handler(request):
        body = json.loads(request.content)
        assert body["model"] == "qwen2.5vl:3b" and "tools" not in body
        assert body["messages"][0]["images"] == ["cG5n"]
        return httpx.Response(200, json={"message": {"content": " hello "}})
    assert _client(handler).see("what is this", b"png") == "hello"


def test_missing_vision_model_says_how_to_get_it():
    with pytest.raises(OllamaError, match="ollama pull qwen2.5vl:3b"):
        _client(lambda r: httpx.Response(404)).see("x", b"png")
