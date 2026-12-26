import pytest

from ragnarok import desktop
from ragnarok.permissions import Policy
from ragnarok.skills import SkillRegistry
from ragnarok.voice import WAKE, VoiceAgent, quick_command


@pytest.mark.parametrize("said, expected", [
    ("Open Notepad.", ("open_app", {"name": "Notepad"})),
    ("please open youtube.com", ("open_website", {"url": "youtube.com"})),
    ("search for rock and roll", ("search_web", {"query": "rock and roll"})),
    ("find file resume", ("find_files", {"name": "resume"})),
    ("volume down", ("media_control", {"action": "volume down"})),
    ("what's my battery level?", ("system_status", {})),
    ("open notepad and write a poem", None),
    ("remind me to call mom", None),
])
def test_quick_commands(said, expected):
    assert quick_command(said) == expected


def test_wake_word():
    assert WAKE.match("Hey Ragnarok, open chrome")
    assert not WAKE.match("open chrome ragnarok")


def test_unsafe_targets_are_refused(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(desktop, "_launch", opened.append)
    monkeypatch.setattr(desktop.webbrowser, "open", opened.append)
    monkeypatch.setattr(desktop.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "setup.exe").write_text("x")
    (tmp_path / "notes.txt").write_text("x")
    assert desktop.open_app("powershell").startswith("error")
    assert desktop.open_website("evil.com/?secret=1").startswith("error")
    assert desktop.open_website("file:///etc/passwd").startswith("error")
    assert desktop.open_file("setup.exe").startswith("error")
    assert desktop.open_file(str(tmp_path.parent)).startswith("error")
    assert opened == []
    assert desktop.open_file("notes.txt") == "opened notes.txt"


class Log:
    def record(self, *a, **k):
        pass


class Runtime:
    def __init__(self, role="assistant"):
        self.registry, self.policy, self.ran = SkillRegistry(), Policy(role), []
        self.agent = type("A", (), {"log": Log(), "history": [], "save_state": lambda s: None})()

        @self.registry.register(risky=True)
        def close_app(name: str) -> str:
            self.ran.append(name)
            return f"closed {name}"

    def chat(self, text):
        return f"model: {text}"


def test_risky_command_needs_confirmation():
    rt = Runtime()
    assert VoiceAgent(rt, lambda: "no", lambda t: None).handle("close notepad") == "Okay, I did not do it."
    assert rt.ran == []
    VoiceAgent(rt, lambda: "confirm", lambda t: None).handle("close notepad")
    assert rt.ran == ["notepad"]


def test_sending_mail_cannot_be_confirmed_by_voice():
    agent = VoiceAgent(Runtime(), lambda: "yes", lambda t: None, typed=lambda prompt: "")
    assert not agent.confirm("send_email", {"to": "a@b.com"})


def test_viewer_role_and_fallback_to_model():
    agent = VoiceAgent(Runtime("viewer"), lambda: "", lambda t: None)
    assert "not allowed" in agent.handle("close notepad")
    assert agent.handle("tell me a joke") == "model: tell me a joke"


def test_wake_loop():
    said = iter(["open chrome", "Ragnarok tell me a joke", "Ragnarok, quit"])
    spoken = []
    VoiceAgent(Runtime(), lambda: next(said), spoken.append).run(wake_word=True)
    assert spoken == ["Ragnarok is listening.", "model: tell me a joke", "Goodbye."]
