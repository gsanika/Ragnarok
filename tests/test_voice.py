import datetime as dt
import tempfile
from pathlib import Path

import pytest

from ragnarok import desktop
from ragnarok.helpers import Personality, Reminders, parse_reminder, parse_teaching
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
    ("Open NodePad.", ("open_app", {"name": "notepad"})),
    ("open the pod bay doors", None),
])
def test_quick_commands(said, expected):
    assert quick_command(said) == expected


@pytest.mark.parametrize("heard", ["Ragnarok", "ragnarock,", "Rag na rok", "Ragnorak", "Ragnarök"])
def test_wake_word_spellings(heard):
    assert WAKE.match(f"{heard} open chrome")


def test_wake_word():
    assert not WAKE.match("Ragnar is a viking")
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
        self.config = type("C", (), {"data_dir": Path(tempfile.mkdtemp())})()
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


NOW = dt.datetime(2026, 12, 26, 15, 0)


@pytest.mark.parametrize("said, due, what", [
    ("Remind me in 20 minutes to stretch.", "2026-12-26T15:20", "stretch"),
    ("remind me to call mom in 2 hours", "2026-12-26T17:00", "call mom"),
    ("remind me at 6 to study", "2026-12-26T18:00", "study"),
    ("remind me to revise at 9 a.m.", "2026-12-27T09:00", "revise"),
    ("remind me tomorrow at 5:30 pm to submit", "2026-12-27T17:30", "submit"),
])
def test_reminder_times(said, due, what):
    when, text = parse_reminder(said, NOW)
    assert (when.isoformat(timespec="minutes"), text) == (due, what)


def test_vague_reminder_goes_to_the_model():
    assert parse_reminder("remind me to call mom", NOW) is None


def test_reminder_fires_once(tmp_path):
    reminders = Reminders(tmp_path)
    reminders.add(NOW, "stretch")
    assert reminders.pop_due(NOW) == ["stretch"]
    assert reminders.pop_due(NOW) == []


def test_routine_and_personality():
    agent = VoiceAgent(Runtime(), lambda: "no", lambda t: None)
    (agent.data_dir / "routines.json").write_text(
        '{"study mode": ["close notepad", "remind me in 5 minutes to rest", "delete everything"]}')
    reply = agent.handle("Start study mode")
    assert "did not do it" in reply and "rest" in reply and "skipped 'delete everything'" in reply
    assert agent.rt.ran == []
    assert agent.handle("viking mode").startswith("Viking mode on.")
    assert Personality(agent.data_dir).mode == "viking"


def test_parse_teaching():
    said = "When I say project time, open VS Code, then open github.com and search for rock and roll."
    assert parse_teaching(said) == (
        "project time", ["open VS Code", "open github.com", "search for rock and roll"])
    assert parse_teaching("when I say hello") is None


def test_teach_run_and_forget():
    agent = VoiceAgent(Runtime(), lambda: "confirm", lambda t: None)
    assert agent.handle("When I say wrap up, close notepad").startswith("Learned")
    assert agent.rt.ran == []                      # teaching never runs the steps
    agent.handle("wrap up")
    assert agent.rt.ran == ["notepad"]
    assert agent.handle("forget wrap up") == "Forgot 'wrap up'."
    assert agent.handle("wrap up") == "model: wrap up"


def test_teaching_rejects_unknown_steps_and_needs_confirmation():
    agent = VoiceAgent(Runtime(), lambda: "no", lambda t: None)
    assert "don't understand" in agent.handle("when I say boom, open notepad then delete everything")
    assert agent.handle("when I say wrap up, close notepad") == "Okay, I did not save it."


def test_my_day_shows_only_todays_events(tmp_path):
    asked = []
    registry = SkillRegistry()
    registry.register(name="list_events", description="x")(lambda date="": asked.append(date) or "none")
    registry.register(name="list_tasks", description="x")(lambda: "none")
    rt = type("R", (), {"config": type("C", (), {"data_dir": tmp_path})(), "registry": registry, "policy": Policy("assistant")})()
    VoiceAgent(rt, None, lambda _: None).handle("what's on today")
    assert asked == [dt.date.today().isoformat()]
