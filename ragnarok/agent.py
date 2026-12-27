"""Agent loop: user message -> recall memory -> (LLM picks skills) -> run -> respond.
Everything is logged (NFR4.1), working state is checkpointed (NFR3.2)."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
from pathlib import Path
from typing import Callable

from .speed import direct_reply
from .config import Config
from .llm import LLM
from .log import ExecutionLog
from .skills import SkillRegistry, normalize_args

SYSTEM_PROMPT = (
    "You are Ragnarok, a private personal assistant running entirely on the user's "
    "machine. Use the provided tools when they help. For greetings, chat and general questions, just answer "
    "in plain words and never say that no function matches. Be concise. "
    "Never say an action was done (sent, saved, deleted, scheduled) unless a tool result in this conversation says it "
    "succeeded. If a tool result says PENDING or error, tell the user exactly that."
)
MAX_HISTORY = 30


_MENTIONS_DATE = re.compile(
    r"\b(?:today|tonight|tomorrow|(?:mon|tues|wednes|thurs|fri|satur|sun)day|week(?:end)?|month|year|next|due|by|days?|date|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|\d+(?:st|nd|rd|th))\b|\d[-/]\d", re.I)


_ASKS_TASK = re.compile(r"\b(?:add|create|make)\b.*\b(?:task|to-?do)\b", re.I)


_OTHER_DAY = re.compile(r"\b(?:day after|today|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I)
_DATE_ARG = {"add_event": "start", "add_task": "due"}


def _fix_dates(skill: str, args: dict, said: str) -> dict:
    """Small models get dates wrong, so settle the clear cases here."""
    key = _DATE_ARG.get(skill)
    if skill == "add_task" and _ASKS_TASK.search(said) and not _MENTIONS_DATE.search(said):
        return {k: v for k, v in args.items() if k != "due"}                  # invented due date
    if key and args.get(key) and re.search(r"\btomorrow\b", said, re.I) and not _OTHER_DAY.search(said):
        day = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        return {**args, key: day + str(args[key])[10:]}                       # keep the time
    return args


_GREETING = re.compile(r"\W*(?:say )?(?:hi|hello|hey|thanks|thank you|good (?:morning|afternoon|evening|night))(?: there| ragnarok)?\W*", re.I)
_ABOUT_MAIL = re.compile(r"\b(?:e-?mails?|mails?|send|reply|message)\b", re.I)
_ASKS_TO_REMEMBER = re.compile(r"\b(?:remember|memor\w+|note that|keep in mind|don't forget)\b", re.I)
SEND_SKILLS = {"send_email", "gmail_send", "outlook_send_mail"}


def _fitting(tools: list[dict], history: list[dict]) -> list[dict]:
    """A small model will use whatever it is handed, so leave out tools the words give no reason for."""
    said = [m.get("content") or "" for m in history if m["role"] == "user"]
    if _GREETING.fullmatch(said[-1]):
        return []
    skip = set()
    if not any(_ABOUT_MAIL.search(text) for text in said[-3:]):   # a follow-up like "yes, do it" still counts
        skip |= SEND_SKILLS
    if not any(_ASKS_TO_REMEMBER.search(text) for text in said[-3:]):
        skip.add("remember")        # facts are picked up after the reply anyway; this only costs a model call
    return [t for t in tools if t["function"]["name"] not in skip]


def always_deny(skill_name: str, args: dict) -> bool:
    return False


def atomic_write_json(path: Path, data) -> None:
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, path)


class Agent:
    quick_replies = False    # True in interactive use: a simple action's result is the reply
    on_token = None          # set by voice to hear the first answer as it is written
    background_learning = False    # True in interactive use: reply first, remember afterwards

    def __init__(self, llm: LLM, registry: SkillRegistry, config: Config | None = None,
                 approve: Callable[[str, dict], bool] = always_deny, memory=None,
                 policy=None, restore: bool = False, router=None,
                 deferred_approvals: bool = False):
        self.llm, self.registry = llm, registry
        self.config = config or Config()
        self.approve = approve
        self.memory = memory            # MemoryManager | None
        self.policy = policy            # permissions.Policy | None
        self.router = router            # intent.SkillRouter | None
        self.deferred_approvals = deferred_approvals  # True: risky calls are queued for the UI instead of asked inline
        self.log = ExecutionLog(self.config.log_path)
        self.state_path = self.config.data_dir / "state.json"
        self.history: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self._blocked: list[tuple[str, str, str]] = []   # risky actions that did NOT happen this turn
        self._learning: threading.Thread | None = None
        if restore:
            self.load_state()

    # state recovery
    def save_state(self) -> None:
        atomic_write_json(self.state_path, {"history": self.history})

    def load_state(self) -> bool:
        if not self.state_path.exists():
            return False
        try:
            self.history = json.loads(self.state_path.read_text(encoding="utf-8"))["history"]
            return True
        except (json.JSONDecodeError, KeyError):
            return False

    def _trim(self) -> None:
        if len(self.history) > MAX_HISTORY:
            self.history = self.history[:1] + self.history[-(MAX_HISTORY - 1):]
            while len(self.history) > 1 and self.history[1].get("role") == "tool":
                del self.history[1]

    def _flag(self, skill, kind: str, detail: str) -> None:
        if skill.risky:
            self._blocked.append((skill.name, kind, detail))

    def _verdict(self) -> str:
        """Plain status for risky actions that did not happen. Replaces the model's wording,
        because a small model may claim 'email sent' when nothing was sent."""
        if not self._blocked:
            return ""
        lines = []
        for name, kind, detail in self._blocked:
            if kind == "pending":
                lines.append(f"WAITING FOR APPROVAL - NOT done yet: {name} {detail}")
            elif kind == "denied":
                lines.append(f"Not done - you declined: {name} {detail}")
            else:
                lines.append(f"Could not complete {name}: {detail}")
        if any(k == "pending" for _, k, _ in self._blocked):
            lines.append("Open the Approvals tab and click Approve (or run `ragnarok approvals list`).")
        return "\n".join(lines)

    def _run_tool(self, name: str, args: dict) -> str:
        skill = self.registry.get(name)
        if skill is None:
            return f"error: unknown skill '{name}'"
        try:
            args = normalize_args(skill, args)
        except (ValueError, TypeError) as e:
            self.log.record("bad_arguments", skill=name, error=str(e))
            self._flag(skill, "failed", f"bad arguments: {e}")
            return f"error: bad arguments for '{name}': {e}"
        if self.policy is not None and not self.policy.allows(name):
            self.log.record("blocked_by_role", skill=name, role=self.policy.role)
            self._flag(skill, "failed", f"your role '{self.policy.role}' may not use it")
            return f"error: role '{self.policy.role}' may not use '{name}'"
        if skill.precheck is not None:           # don't ask the user to approve something that cannot work
            problem = skill.precheck()
            if problem:
                self.log.record("precheck_failed", skill=name, error=problem)
                self._flag(skill, "failed", problem)
                return problem
        if skill.risky and not self.approve(name, args):
            if self.deferred_approvals:
                self.log.record("approval_pending", skill=name, args=args)
                self._flag(skill, "pending", json.dumps(args, ensure_ascii=False, default=str)[:200])
                return ("PENDING: this action needs the user's approval and has NOT been done yet. It is queued in the Ragnarok UI "
                        "(Pending approvals) and will run automatically once approved. Do not call it again; tell the user it is "
                        "waiting for their approval.")
            self.log.record("denied", skill=name, args=args)
            self._flag(skill, "denied", json.dumps(args, ensure_ascii=False, default=str)[:200])
            return "error: user did not approve this action"
        try:
            result = str(skill.func(**args))
            self.log.record("tool_result", skill=name, args=args, result=result[:2000])
            if result.startswith("error"):
                self._flag(skill, "failed", result)
            return result
        except Exception as e:  # NFR3.1: a failing tool must not crash the run
            self.log.record("tool_error", skill=name, args=args, error=repr(e))
            self._flag(skill, "failed", f"{type(e).__name__}: {e}")
            return f"error: {type(e).__name__}: {e}"

    def _learn(self, user_text: str, reply: str) -> None:
        """Extract facts. In the background the reply is not held up by a second model call."""
        if not self.background_learning:
            self.memory.extract_and_store(self.llm, user_text, reply)
            return
        self.wait_for_memory()
        self._learning = threading.Thread(target=self.memory.extract_and_store, args=(self.llm, user_text, reply), daemon=True)
        self._learning.start()

    def wait_for_memory(self, timeout: float | None = None) -> None:
        if self._learning:
            self._learning.join(timeout)

    @staticmethod
    def _now_message() -> dict:
        """Small models don't know today's date; without this 'tomorrow 3pm' becomes a wrong calendar entry."""
        n = dt.datetime.now().astimezone()
        day = lambda i: f"{n + dt.timedelta(days=i):%A} {n + dt.timedelta(days=i):%Y-%m-%d}"
        week = ", ".join(day(i) for i in range(2, 8))
        return {"role": "system", "content": (
            f"Tomorrow is {day(1)}. After that: {week}. "
            f"Current date and time: {n:%A %d %B %Y, %H:%M} ({n.tzname()}, UTC{n:%z}). Use it to turn words like today, "
            "tomorrow or Friday into exact dates (YYYY-MM-DD) and times (24-hour HH:MM) when calling tools.")}

    def _context_messages(self, user_text: str) -> list[dict]:
        ctx = [self._now_message()]
        if not self.memory:
            return ctx
        facts = self.memory.recall(user_text, k=5)
        if not facts:
            return ctx
        self.log.record("memory_recall", query=user_text, facts=[f.text for f in facts])
        bullet = "\n".join(f"- {f.text}" for f in facts)
        return ctx + [{"role": "system", "content": f"Relevant things you know about the user:\n{bullet}"}]

    def run(self, user_text: str) -> str:
        self.history.append({"role": "user", "content": user_text})
        self._blocked = []
        self.tool_outcomes: list[bool] = []
        self.log.record("user", text=user_text)
        if self.memory:
            self.memory.log_episode("user", user_text)
        ctx = self._context_messages(user_text)
        tools = [t for t in self.registry.tools()
                 if self.policy is None or self.policy.allows(t["function"]["name"])]
        if self.router is not None:
            keep = set(self.router.top(user_text, k=6))
            tools = [t for t in tools if t["function"]["name"] in keep]
            self.log.record("intent_shortlist", skills=sorted(keep))
        tools = _fitting(tools, self.history)
        reply = "I couldn't finish within the step limit."

        for step in range(self.config.max_steps):
            # once something was refused, the real outcome replaces the model's words, so say nothing early
            live = {"on_token": self.on_token} if self.on_token and not self._blocked else {}
            last = max(i for i, m in enumerate(self.history) if m["role"] == "user")
            msg = self.llm.chat(self.history[:last] + ctx + self.history[last:], tools=tools, **live)
            self.history.append(msg)
            calls = msg.get("tool_calls") or []
            if not calls:
                reply = msg.get("content", "")
                self.log.record("assistant", text=reply)
                break
            for call in calls:
                fn = call["function"]
                args = fn.get("arguments", {}) or {}
                self.log.record("tool_call", skill=fn["name"], args=args)
                if isinstance(args, str):
                    fn["arguments"] = {}  # keep history valid for the next Ollama request
                if isinstance(args, dict):
                    args = fn["arguments"] = _fix_dates(fn["name"], args, user_text)
                out = self._run_tool(fn["name"], args)
                self.tool_outcomes.append(not out.startswith(("error", "PENDING")))
                self.history.append({"role": "tool", "content": out, "tool_name": fn["name"]})
            self.save_state()
            if self.quick_replies and step == 0 and len(calls) == 1:
                if quick := direct_reply(fn["name"], out, user_text):
                    reply = quick
                    self.history.append({"role": "assistant", "content": reply})
                    self.log.record("assistant", text=reply)
                    break
        else:
            self.log.record("max_steps_reached")

        verdict = self._verdict()
        if verdict:                       # never let the model's wording stand in for what really happened
            reply = verdict
            last = self.history[-1] if self.history else {}
            if last.get("role") == "assistant" and not last.get("tool_calls"):
                last["content"] = reply
            else:
                self.history.append({"role": "assistant", "content": reply})
            self.log.record("verdict", text=reply)

        if self.memory:
            self.memory.log_episode("assistant", reply)
            # The viewer role handles outside text (email, dropped files): never turn that into "facts".
            if self.policy is None or self.policy.role != "viewer":
                self._learn(user_text, reply)
        self._trim()
        self.save_state()
        return reply
