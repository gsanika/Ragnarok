import json

import httpx
import pytest

from ragnarok.agent import Agent, _fitting
from ragnarok.config import Config
from ragnarok.crypto import Vault
from ragnarok.documents import Library, pages, study_command
from ragnarok.llm import OllamaClient
from ragnarok.memory import HashEmbedder
from ragnarok.runtime import Runtime
from ragnarok.skills import SkillRegistry
from ragnarok.speed import Sentences
from ragnarok.voice import VoiceAgent


def test_study_questions_are_recognised():
    assert study_command("What does my DBMS pdf say about normalization?") == ("normalization", "DBMS")
    assert study_command("search my notes for deadlock") == ("deadlock", "")
    assert study_command("list my study files") == ("", "")
    for other in ("what does my note shopping.md say?", "search for python internships", "add a task"):
        assert study_command(other) is None


class Reader:
    def __init__(self):
        self.seen = []

    def chat(self, messages, tools=None, on_token=None):
        assert tools is None
        self.seen.append(messages[-1]["content"])
        for token in ["A deadlock is ", "a circular wait. ", "Avoid it."]:
            if on_token:
                on_token(token)
        return {"role": "assistant", "content": "A deadlock is a circular wait. Avoid it."}


def _runtime(tmp_path, llm):
    study = tmp_path / "study"
    study.mkdir()
    (study / "os.txt").write_text("A deadlock happens when processes wait for each other in a circle.")
    (study / "dbms.txt").write_text("Normalization removes repeated data from tables.")
    config = Config(data_dir=tmp_path / "data")
    config.study_dir = study
    return Runtime(config, llm=llm, embedder=HashEmbedder())


def test_answers_from_the_right_file_and_keeps_it_out_of_history(tmp_path):
    llm = Reader()
    rt = _runtime(tmp_path, llm)
    before = list(rt.agent.history)
    reply = rt.chat("search my notes for deadlock")
    assert reply.endswith("(From os.txt, page 1.)")
    assert "circle" in llm.seen[0] and rt.agent.history == before
    assert b"deadlock" not in (tmp_path / "data" / "study_index.bin").read_bytes()
    assert "Normalization" in (rt.chat("what does my dbms notes say about tables") and llm.seen[1])
    assert "repeated" in llm.seen[1] and "circle" not in llm.seen[1]
    rt.close()


def test_voice_speaks_sentences_once_and_adds_the_source(tmp_path):
    rt, said = _runtime(tmp_path, Reader()), []
    VoiceAgent(rt, None, said.append).answer("search my notes for deadlock")
    assert said == ["A deadlock is a circular wait.", "Avoid it.", "(From os.txt, page 1.)"]
    rt.close()


def test_tool_calls_written_as_text_are_not_spoken():
    said = []
    live = Sentences(said.append)
    live.feed('{"name": "x"}. ')
    live.finish()
    assert said == []


def test_streaming_reads_text_and_tool_calls():
    lines = [{"message": {"content": "Hi "}}, {"message": {"content": "there."}},
             {"message": {"content": "", "tool_calls": [{"function": {"name": "t", "arguments": {}}}]}}]
    client = OllamaClient(Config())
    body = "\n".join(map(json.dumps, lines))
    client._http = httpx.Client(base_url="http://test", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)))
    tokens = []
    message = client.chat([], on_token=tokens.append)
    assert tokens == ["Hi ", "there."] and message["content"] == "Hi there." and message["tool_calls"]


def _pdf(text: str) -> bytes:
    """A one-page PDF with real, selectable text."""
    stream = f"BT /F1 12 Tf 40 700 Td ({text}) Tj ET".encode()
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj%s endobj\n" % (n, body)
    table = b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"xref\n0 6\n0000000000 65535 f \n%strailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (table, len(out))


def test_reads_pdf_text(tmp_path):
    pytest.importorskip("pypdf")
    path = tmp_path / "a.pdf"
    path.write_bytes(_pdf("Paging avoids external fragmentation"))
    assert "Paging avoids external fragmentation" in pages(path)[0]


def test_remember_tool_only_when_asked():
    tools = [{"function": {"name": n}} for n in ("remember", "recall")]
    names = lambda said: [t["function"]["name"] for t in _fitting(tools, [{"role": "user", "content": said}])]
    assert names("explain what an operating system does") == ["recall"]
    assert names("remember that I like tea") == ["remember", "recall"]


def test_short_subject_names_pick_the_file(tmp_path):
    (tmp_path / "OS_unit1.txt").write_text("threads share memory")
    (tmp_path / "AI.txt").write_text("threads of reasoning share memory")
    (tmp_path / "scan.txt").write_text("")
    library = Library(tmp_path, tmp_path, HashEmbedder(), Vault(tmp_path))
    assert {key for key, _, _ in library.search("threads memory", "OS")} == {"OS_unit1.txt"}
    assert "scan.txt (no readable text" in library.answer(None, "")


def test_no_source_is_named_when_nothing_was_found(tmp_path):
    (tmp_path / "a.txt").write_text("paging")

    class Unsure:
        def chat(self, messages, tools=None):
            return {"content": "I could not find it in your files."}

    library = Library(tmp_path, tmp_path, HashEmbedder(), Vault(tmp_path))
    assert library.answer(Unsure(), "what is a monad") == "I could not find it in your files."


def test_voice_does_not_repeat_what_was_heard():
    said = []

    class Agent:
        on_token = None

    voice = VoiceAgent.__new__(VoiceAgent)
    voice.speak, voice.rt = said.append, type("R", (), {"agent": Agent()})()

    def handle(text):
        for token in ["Let me look. ", "It is done."]:
            voice.rt.agent.on_token(token)
        return "It is done."

    voice.handle = handle
    voice.answer("x")
    assert said == ["Let me look.", "It is done."]
