import json

import httpx
import pytest

from ragnarok.agent import Agent, _fitting
from ragnarok.config import Config
from ragnarok.documents import pages, study_command
from ragnarok.llm import OllamaClient
from ragnarok.memory import HashEmbedder
from ragnarok.runtime import Runtime
from ragnarok.skills import SkillRegistry
from ragnarok.speed import Sentences, direct_reply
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


def test_simple_actions_need_one_model_call(tmp_path):
    registry = SkillRegistry()
    registry.register(name="add_task", description="x")(lambda title: "task 1 added")

    class Once:
        calls = 0

        def chat(self, messages, tools=None):
            Once.calls += 1
            return {"role": "assistant", "tool_calls": [{"function": {"name": "add_task", "arguments": {"title": "x"}}}]}

    agent = Agent(Once(), registry, Config(data_dir=tmp_path))
    agent.quick_replies = True
    assert agent.run("add a task called x") == "Done: task 1 added" and Once.calls == 1
    assert direct_reply("add_task", "error: no", "add a task") is None
    assert direct_reply("add_task", "ok", "add a task and email it") is None
    assert direct_reply("list_events", "none", "am I free on Friday") is None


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
