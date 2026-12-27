"""Voice front end: microphone -> local Whisper -> agent -> spoken reply. Nothing leaves the laptop.

Simple commands ("open notepad", "volume up") skip the language model, so they are fast and
reliable even with a small model. Everything else goes to the normal agent loop.
"""
from __future__ import annotations

import datetime as dt
import difflib
import json
import queue
import re
import threading
import time
from pathlib import Path

from . import screen
from .desktop import APPS
from .documents import study_command
from .speed import Sentences
from .helpers import LINES, Personality, Reminders, load_routines, parse_reminder, parse_teaching, phrase, save_routine
from .llm import OllamaError
from .memory_commands import FORGET
from .skills import normalize_args

WAKE = re.compile(r"^\W*(?:(?:hey|ok|okay)\W+)?(?:rag[\s-]?n[aeo][\s-]?r?[\s-]?(?:o|ö|a)(?:k|ck|g))\b\W*", re.I)
STOP = {"stop listening", "exit", "quit", "goodbye"}
# Actions too costly to confirm by voice (a misheard word or a video could say "yes").
TYPE_TO_CONFIRM = {"send_email", "gmail_send", "outlook_send_mail", "delete_note", "delete_event", "run_python"}

_SITE = r"([\w-]+(?:\.[\w-]+)+(?:/\S*)?)"
COMMANDS = [
    (rf"(?:open|go to|visit) {_SITE}", "open_website", "url"),
    (rf"(?:open|launch|start) (?:the )?({'|'.join(APPS)}|google chrome|visual studio code)(?: app)?", "open_app", "name"),
    (r"(?:search(?: the web| google)? for|google) (.+)", "search_web", "query"),
    (r"(?:find|search for) (?:the |my )?files? (?:called |named )?(.+)", "find_files", "name"),
    (r"(?:turn (?:the )?)?(volume up|volume down|mute|play pause|next|previous)(?: track| song)?", "media_control", "action"),
    (r"(?:what(?:'s| is) )?(?:my )?battery(?: level| status)?", "system_status", None),
    (r"(?:take (?:a )?)?screenshot", "take_screenshot", None),
    (r"lock (?:the |my )?(?:screen|laptop|computer)", "lock_screen", None),
    (r"close (?:the )?(.+)", "close_app", "name"),
]


def quick_command(text: str) -> tuple[str, dict] | None:
    """Match a whole utterance to one skill. Anything longer or vaguer goes to the model."""
    said = re.sub(r"^(?:please |can you |could you )+", "", text.strip().rstrip(".!?"), flags=re.I)
    said = re.sub(r",? please$", "", said, flags=re.I)
    if re.search(r"\b(and|then)\b", said, re.I) and not said.lower().startswith(("search", "google")):
        return None                                     # several steps: let the model plan it
    for pattern, skill, arg in COMMANDS:
        m = re.fullmatch(pattern, said, re.I)
        if m:
            return skill, {arg: m.group(1)} if arg else {}
    # Speech recognition often misses a letter ("open nodepad"), so allow a near match on app names.
    m = re.fullmatch(r"(?:open|launch|start) (?:the )?([a-z ]+?)(?: app)?", said, re.I)
    close = difflib.get_close_matches(m.group(1).lower(), list(APPS), n=1, cutoff=0.8) if m else []
    return ("open_app", {"name": close[0]}) if close else None


class VoiceAgent:
    look_delay = 0      # seconds to switch windows before looking at the screen

    def __init__(self, runtime, listen, speak, typed=input):
        self.rt, self.listen, self.speak, self.typed = runtime, listen, speak, typed
        data = Path(runtime.config.data_dir)
        self.data_dir, self.reminders, self.personality = data, Reminders(data), Personality(data)

    def confirm(self, skill: str, args: dict) -> bool:
        what = f"{skill.replace('_', ' ')} {json.dumps(args, ensure_ascii=False)[:200]}"
        if skill in TYPE_TO_CONFIRM:
            self.speak(f"Please check the screen and type yes to allow {skill.replace('_', ' ')}.")
            return self.typed(f"\n  Allow {what}? [type yes] ").strip().lower() == "yes"
        self.speak(f"Should I {skill.replace('_', ' ')} {' '.join(map(str, args.values()))[:80]}? Say confirm.")
        return self.listen().strip().lower().rstrip(".!") in ("confirm", "yes confirm", "yes")

    def _call(self, skill_name: str, *args: str) -> str:
        skill = self.rt.registry.get(skill_name)
        if not skill or not self.rt.policy.allows(skill_name):
            return "not available"
        return str(skill.func(*args))

    def teach(self, name: str, steps: list[str]) -> str:
        """Save a new phrase after checking every step and reading it back."""
        if name in STOP or quick_command(name) or re.fullmatch(rf"({'|'.join(LINES)}) mode|my day|roast me", name):
            return f"'{name}' already means something. Pick another phrase."
        unknown = [s for s in steps if not (parse_reminder(s) or quick_command(s))]
        if unknown:
            return f"I can't learn that. I don't understand the step '{unknown[0]}'."
        self.speak(f"When you say {name}, I will: {'; '.join(steps)}. Say confirm to save.")
        if self.listen().strip().lower().rstrip(".!") not in ("confirm", "yes confirm", "yes"):
            return "Okay, I did not save it."
        save_routine(self.data_dir, name, steps)
        return f"Learned. Say '{name}' any time."

    def helper(self, text: str) -> str | None:
        """Reminders, routines, the day summary and personality. None if it is something else."""
        said = phrase(text)
        forget_memory = FORGET.fullmatch(text.strip().rstrip(".!?"))
        if forget_memory and not self.confirm("forget", {"memory": forget_memory.group(1)}):
            return "Okay, I kept it."                  # a confirmed one goes on to the runtime
        if study_command(text):                        # before quick commands: "search my notes" is not a web search
            return self.rt.chat(text)
        question = screen.screen_question(said)
        if question:
            return self.look(question)
        teaching = parse_teaching(text)
        if teaching:
            return self.teach(*teaching)
        forget = re.fullmatch(r"forget (?:the )?(?:routine |command )?(.+)", said)
        if forget and save_routine(self.data_dir, forget.group(1), None):
            return f"Forgot '{forget.group(1)}'."
        if said in ("my routines", "list my routines", "what have i taught you"):
            return "\n".join(f"{k}: {'; '.join(v)}" for k, v in load_routines(self.data_dir).items()) or "No routines yet."
        mode = re.fullmatch(rf"({'|'.join(LINES)}) mode", said)
        if mode:
            return self.personality.set(mode.group(1))
        reminder = parse_reminder(text)
        if reminder:
            return self.reminders.add(*reminder)
        if said in ("my reminders", "list my reminders", "what are my reminders"):
            return "\n".join(f"{r['due'].replace('T', ' ')[:16]}  {r['text']}" for r in self.reminders.pending()) or "No reminders."
        if said in ("my day", "what's on today", "what is on today", "what's my day", "brief me"):
            today = [r["text"] for r in self.reminders.pending() if r["due"][:10] <= dt.date.today().isoformat()]
            return (f"Tasks:\n{self._call('list_tasks')}\nCalendar:\n{self._call('list_events', dt.date.today().isoformat())}\n"
                    f"Reminders today: {', '.join(today) or 'none'}")
        if said == "roast me":
            return self.rt.chat("Make one short, friendly joke about my open tasks. Do not change anything. "
                                f"My tasks:\n{self._call('list_tasks')}")
        routines = load_routines(self.data_dir)
        if said in routines:
            results = []
            for step in routines[said]:
                # Steps may only be reminders or quick commands, checked like anything you say.
                if parse_reminder(step) or quick_command(step):
                    results.append(self.handle(step))
                else:
                    results.append(f"I skipped '{step}', it is not a quick command.")
            return f"{said.title()}:\n" + "\n".join(results)
        return None

    def look(self, question: str) -> str:
        """Answer a question about what is on the screen right now."""
        if not self.rt.policy.allows("take_screenshot"):
            return f"I'm not allowed to do that in the {self.rt.policy.role} role."
        if self.look_delay:
            self.speak(f"Show me the window. I will look in {self.look_delay} seconds.")
            time.sleep(self.look_delay)
        try:
            image = screen.capture()
        except Exception as e:
            return f"I could not capture the screen ({type(e).__name__})."
        try:
            answer = self.rt.llm.see(screen.PROMPT + question, image)
        except OllamaError as e:
            return str(e)
        self.rt.agent.log.record("voice_command", skill="look_at_screen", args={}, result="answered")
        return answer or "The model did not give an answer. Try asking again."

    def handle(self, text: str) -> str:
        helped = self.helper(text)
        if helped is not None:
            return helped
        match = quick_command(text)
        skill = match and self.rt.registry.get(match[0])
        if not skill:
            return self.rt.chat(text)
        name, args = match
        if not self.rt.policy.allows(name):
            return f"I'm not allowed to do that in the {self.rt.policy.role} role."
        if skill.risky and not self.confirm(name, args):
            return "Okay, I did not do it."
        try:
            result = str(skill.func(**normalize_args(skill, args)))
        except Exception as e:
            result = f"error: {type(e).__name__}: {e}"
        self.rt.agent.log.record("voice_command", skill=name, args=args, result=result[:2000])
        self.rt.agent.history += [{"role": "user", "content": text}, {"role": "assistant", "content": result}]
        self.rt.agent.save_state()
        if result.startswith("error: "):
            return result.removeprefix("error: ")
        return self.personality.flavour(result) if "\n" not in result else result

    def answer(self, text: str) -> None:
        """Handle a request, speaking a model's answer sentence by sentence while it is written."""
        live = Sentences(self.speak)
        self.rt.agent.on_token = live.feed
        try:
            reply = self.handle(text)
        finally:
            self.rt.agent.on_token = None
            live.finish()
        said = live.text.strip()
        if said and reply.startswith(said):
            reply = reply[len(said):].strip()          # only what was not heard yet, such as the source
        elif said.endswith(reply.strip()):
            reply = ""                                 # heard already, after some words before a tool ran
        if reply:
            self.speak(reply)

    def _announce(self, stop: threading.Event) -> None:
        while not stop.is_set():
            for text in self.reminders.pop_due():
                self.speak(f"Reminder: {text}")
            stop.wait(1)

    def run(self, wake_word: bool = False) -> None:
        self.speak("Ragnarok is listening.")
        self.look_delay = 0 if wake_word else 4        # without the wake word, our own window is in front
        if warm := getattr(getattr(self.rt, "llm", None), "warm_up", None):
            threading.Thread(target=warm, daemon=True).start()
        stop = threading.Event()
        threading.Thread(target=self._announce, args=(stop,), daemon=True).start()
        try:
            self._converse(wake_word)
        finally:
            stop.set()

    def _converse(self, wake_word: bool) -> None:
        while True:
            try:
                text = self.listen().strip()
                if wake_word:
                    found = WAKE.match(text)
                    if not found:
                        continue                        # not addressed to us
                    text = text[found.end():]
                    if not text:
                        self.speak("Yes?")
                        text = self.listen().strip()
                if not text:
                    continue
                print(f"you> {text}")
                if text.lower().rstrip(".!") in STOP:
                    self.speak("Goodbye.")
                    return
                try:
                    self.answer(text)
                except Exception as e:                  # a model or tool failure must not end the session
                    self.speak(f"Something went wrong: {e}")
            except (KeyboardInterrupt, EOFError):
                return


def make_speaker():
    """One thread owns the speech engine, so replies and reminders can't collide."""
    jobs: queue.Queue = queue.Queue()

    def worker() -> None:
        try:
            import pyttsx3
            engine = pyttsx3.init()
        except Exception:
            engine = None
        while True:
            text, done = jobs.get()
            try:
                print(f"ragnarok> {text}")
                if engine:
                    engine.say(text[:600])              # long results stay on screen
                    engine.runAndWait()
            except Exception as e:
                print(f"(speech failed: {e})")
            finally:
                done.set()

    threading.Thread(target=worker, daemon=True).start()

    def speak(text: str) -> None:
        done = threading.Event()
        jobs.put((text, done))
        done.wait()

    return speak


def make_listener(model_size: str = "base", push_to_talk: bool = True, language: str | None = "en"):
    """Record until the speaker pauses, then transcribe with faster-whisper."""
    try:
        import numpy as np
        import sounddevice as sd
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise SystemExit(f'Voice needs extra packages ({e.name} is missing): pip install -e ".[voice]"')

    rate, block = 16000, 1600                            # 0.1 s blocks
    print(f"Loading Whisper '{model_size}' (downloads once)...")
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    with sd.InputStream(samplerate=rate, channels=1, dtype="float32") as mic:
        noise = [float(np.sqrt(np.mean(mic.read(block)[0] ** 2))) for _ in range(10)]
    threshold = max(0.01, 3 * float(np.median(noise)))

    def listen() -> str:
        if push_to_talk:
            input("\nPress Enter, then speak...")
        frames, quiet, speaking = [], 0, False
        with sd.InputStream(samplerate=rate, channels=1, dtype="float32") as mic:
            while True:
                data = mic.read(block)[0].copy()
                loud = float(np.sqrt(np.mean(data ** 2))) > threshold
                speaking = speaking or loud
                quiet = 0 if loud else quiet + 1
                frames.append(data)
                if not speaking:
                    frames = frames[-5:]                 # keep a little lead-in
                    if push_to_talk and quiet > 60:
                        return ""
                elif quiet >= 12 or len(frames) >= 300:  # 1.2 s pause, or 30 s
                    break
        segments, _ = model.transcribe(np.concatenate(frames).flatten(), language=language, vad_filter=True)
        return " ".join(s.text.strip() for s in segments)

    return listen
