import pytest

from ragnarok.config import Config
from ragnarok.memory import HashEmbedder
from ragnarok.runtime import Runtime
from ragnarok.voice import VoiceAgent


class NoModel:
    def chat(self, messages, tools=None):
        raise AssertionError("memory commands must not need the model")


def _runtime(tmp_path, **kw):
    return Runtime(Config(data_dir=tmp_path), llm=NoModel(), embedder=HashEmbedder(), **kw)


def test_remembers_across_restarts(tmp_path):
    rt = _runtime(tmp_path)
    assert "memory 1" in rt.chat("Remember that my exam is on 12 May.")
    rt.close()
    rt = _runtime(tmp_path)
    assert "exam is on 12 May" in rt.chat("what do you remember?")
    assert "exam" in rt.chat("what do you remember about my exam")
    assert rt.chat("forget memory 1") == "Forgotten."
    assert "any memories" in rt.chat("my memories")
    rt.close()


def test_viewer_cannot_save(tmp_path):
    rt = _runtime(tmp_path, role="viewer")
    assert "not allowed" in rt.chat("remember that my name is X")
    assert not rt.store.facts()
    rt.close()


@pytest.mark.parametrize("text", ["remember to call mom", "remind me to call mom", "do you remember when we met"])
def test_other_requests_still_go_to_the_model(tmp_path, text):
    rt = _runtime(tmp_path)
    with pytest.raises(AssertionError):
        rt.chat(text)
    rt.close()


def test_voice_asks_before_forgetting(tmp_path):
    rt = _runtime(tmp_path)
    voice = VoiceAgent(rt, lambda: "no", lambda _: None)
    voice.handle("remember that I like chai")
    assert voice.handle("forget memory 1") == "Okay, I kept it." and rt.store.facts()
    voice.listen = lambda: "confirm"
    assert voice.handle("forget memory 1") == "Forgotten." and not rt.store.facts()
    rt.close()
