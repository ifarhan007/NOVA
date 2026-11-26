"""NOVA core: connects the brain, tools, voice, gestures and the UI."""
import json
import os
import queue
import re
import threading
import time
import traceback

from . import actions, filesearch, intents, mind, remote, skills, vision
from .brain import MAX_STEPS, create_engine, parse_written_calls, wants_deep_thought

# a complete sentence: ends in . ! or ? followed by whitespace (so "2.5" isn't split)
SENTENCE_RX = re.compile(r"^(.*?[.!?])\s+", re.S)
from .config import settings
from .gestures import GestureController
from .voice import Listener, Speaker

YES = re.compile(r"^(?:yes|yeah|yep|yup|sure|do it|go ahead|confirm(?:ed)?|ok(?:ay)?|affirmative|please do)\b", re.I)
NO = re.compile(r"^(?:no|nope|nah|cancel|stop|don't|do not|never ?mind|abort)\b", re.I)
PROMISE_RX = re.compile(
    r"\b(let me|let's|i'll|i will|i'm going to|i am going to|i can)\s+(?:quickly\s+|now\s+|just\s+)?"
    r"(check|look|see|find|search|open|launch|close|lower|raise|turn|adjust|set|make|create|calculate|compute|"
    r"get|fetch|pull|take|run|start|play|remember|note|save|delete|move|copy)\b", re.I)
SMALLTALK = {
    "hello": "Hello! What can I do for you?", "hi": "Hi there! How can I help?",
    "hey": "Hey! I'm listening.", "thanks": "You're welcome!", "thank you": "Anytime!",
    "stop": "", "shut up": "", "be quiet": "", "never mind": "Okay.", "nevermind": "Okay.",
}


class Assistant:
    def __init__(self):
        self.window = None
        self.engine = None
        self.engine_status = "loading"
        self.engine_error = ""
        self.pending = None
        self.busy = False
        self.jobs = queue.Queue()
        self._ui_q = queue.Queue()
        self._last_gesture_state = None
        self.speaker = Speaker(self._on_speaking)
        actions.set_hooks(notify=lambda k, t: self.emit("notify", {"kind": k, "text": t}),
                          speak=self.speaker.say)
        self.listener = Listener(
            on_command=lambda t: self.submit(t, "voice"),
            on_partial=lambda p: self.emit("partial", {"text": p}),
            on_level=lambda l: self.emit("level", {"v": round(l, 3)}),
            on_state=lambda s: self.emit("mic", {"state": s}),
            is_speaking=lambda: self.speaker.speaking,
        )
        self.gestures = GestureController(
            on_gesture=lambda g: self.emit("gesture", {"name": g}),
            on_state=self._on_gesture_state,
            on_wake=self.wake,
        )
        threading.Thread(target=self._load_engine, daemon=True, name="engine").start()
        threading.Thread(target=self._worker, daemon=True, name="worker").start()
        threading.Thread(target=self._ui_pump, daemon=True, name="ui").start()
        # learned commands / routines
        skills.on_change(lambda: self.emit("skills_changed", {}))
        skills.start_scheduler(lambda s: self.jobs.put((s, "schedule")))
        self.last_interaction = time.time()
        actions.restore_timers()
        # self-model + autonomous inner loop + reflection
        self.mind = mind.Mind(self)
        mind.attach(self.mind)
        self.mind.start()
        filesearch.start()   # instant file search index (idle priority, refreshed every 2 h)
        remote.start(self)   # phone remote, only if turned on in Config

    # ------------------------------------------------------------ UI bridge
    def emit(self, kind, data=None):
        self._ui_q.put((kind, data or {}))
        remote.push(kind, data or {})  # mirror the conversation to a connected phone (no-op when off)

    def _ui_pump(self):
        """Batches events to the web UI so frequent updates never stutter it."""
        while True:
            items = [self._ui_q.get()]
            time.sleep(0.03)
            while not self._ui_q.empty() and len(items) < 200:
                items.append(self._ui_q.get_nowait())
            # keep only the latest of the high-frequency events
            latest, ordered = {}, []
            for k, d in items:
                if k in ("level", "partial", "gesture_state"):
                    latest[k] = d
                else:
                    ordered.append({"t": k, "d": d})
            ordered += [{"t": k, "d": d} for k, d in latest.items()]
            if self.window is not None:
                try:
                    self.window.evaluate_js(f"window.NOVA && NOVA.events({json.dumps(ordered)})")
                except Exception:
                    pass

    def _on_speaking(self, on):
        self.emit("speaking", {"on": on})

    def _on_gesture_state(self, state, detail):
        key = (state, detail)
        if key != self._last_gesture_state:
            self._last_gesture_state = key
            self.emit("gesture_state", {"state": state, "detail": detail})

    # ------------------------------------------------------------ engine
    def _load_engine(self):
        self.engine_status = "loading"
        self.emit("brain", self.brain_info())
        try:
            self.engine = create_engine()
            self.engine.warmup()
            self.engine_status = "ready"
        except Exception as e:
            self.engine_status = "error"
            self.engine_error = str(e)
            traceback.print_exc()
        self.emit("brain", self.brain_info())

    def brain_info(self):
        e = self.engine
        return {"status": self.engine_status, "error": self.engine_error,
                "engine": getattr(e, "name", ""), "model": getattr(e, "label", ""),
                "device": getattr(e, "device", "")}

    def reload_engine(self):
        self.engine = None
        threading.Thread(target=self._load_engine, daemon=True).start()

    # ------------------------------------------------------------ input
    def wake(self):
        self.speaker.stop()
        self.listener.activate()

    def submit(self, text, source="text"):
        text = (text or "").strip()
        if text:
            self.jobs.put((text, source))

    def _worker(self):
        while True:
            text, source = self.jobs.get()
            self.busy = True
            try:
                self._handle(text, source)
            except Exception as e:
                traceback.print_exc()
                self._reply(f"Something went wrong: {e}")
            finally:
                self.busy = False
                self.emit("state", {"state": "idle"})

    def _reply(self, text, speak=True):
        self.mind.note("nova", text)
        self.emit("assistant", {"text": text})
        if speak:
            self.speaker.say(text)

    def _exec(self, name, args):
        self.emit("action", {"name": name, "desc": actions.describe_call(name, args), "status": "running"})
        result = actions.run_tool(name, args)
        self.emit("action", {"name": name, "desc": actions.describe_call(name, args), "status": "done", "result": result})
        return result

    def _run_steps(self, steps, label, unattended=False):
        """Run a learned command / routine. Parsed steps run directly; free-text steps go to the AI."""
        parsed = [(n, a) for s in steps if s.get("calls") for n, a in s["calls"]]
        if not unattended and any(self._needs_confirm(n, a) for n, a in parsed):
            return self._ask_confirm(parsed, followup=False)
        results, segment = [], []
        for s in steps:
            if s.get("calls"):
                segment += [(n, a) for n, a in s["calls"]]
                continue
            if segment:
                results += self._exec_many(segment)
                segment = []
            if self.engine:
                if results:
                    self._reply(" ".join(results))
                    results = []
                self._think(s["text"])
        if segment:
            results += self._exec_many(segment)
        if results:
            self._reply(" ".join(results))

    def _run_routine(self, sched):
        self.emit("notify", {"kind": "routine", "text": f"Routine: {sched['actions']}"})
        self.emit("user", {"text": f"⏱ {skills.schedule_label(sched)}: {sched['actions']}", "source": "routine"})
        # routines can't contain risky steps (refused when scheduled), so no one needs to confirm
        self._run_steps(sched["steps"], sched["actions"], unattended=True)

    def _exec_many(self, calls):
        """Run several actions in order. After launching an app, wait for its window so that
        follow-ups like 'and type hello' go into the new app, not the previous window."""
        results = []
        for i, (n, a) in enumerate(calls):
            results.append(self._exec(n, a))
            if n in ("open_app", "open_url", "open_path", "youtube", "web_search") and i < len(calls) - 1:
                self._wait_new_window()
        return results

    @staticmethod
    def _wait_new_window(timeout=6.0):
        gw = actions.gw
        if not gw:
            time.sleep(1.5)
            return
        try:
            before = gw.getActiveWindow()
            before = before._hWnd if before else None
        except Exception:
            before = None
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(0.25)
            try:
                w = gw.getActiveWindow()
                if w and w._hWnd != before and w.title:
                    time.sleep(0.6)  # let it finish drawing / take keyboard focus
                    return
            except Exception:
                pass

    def _needs_confirm(self, name, args=None):
        if not settings.get("confirm_risky") or not actions.TOOLS.get(name, {}).get("risky"):
            return False
        # locking the PC or cancelling a shutdown is harmless
        if name == "power" and (args or {}).get("action") in ("lock", "cancel"):
            return False
        return True

    def _handle(self, text, source):
        if source == "schedule":  # a routine firing on its own: text is the schedule entry
            return self._run_routine(text)
        self.mind.note("user", text)
        self.last_interaction = time.time()
        self.speaker.stop()
        self.emit("user", {"text": text, "source": source})
        if source == "voice":
            text = intents.fix_voice(text)
        low = text.lower().strip(" .!?")

        # pending confirmation
        if self.pending:
            p, self.pending = self.pending, None
            self.emit("confirm_done", {})
            if YES.match(low):
                results = [self._exec(n, a) for n, a in p["calls"]]
                if p.get("followup") and self.engine:
                    return self._think("\n".join(results), role="tool")
                return self._reply(" ".join(results))
            # declined (or moved on): tell the AI so its conversation stays consistent
            if p.get("followup") and self.engine and hasattr(self.engine, "note_tool_result"):
                self.engine.note_tool_result("The user declined; the action was NOT performed.")
            if NO.match(low):
                return self._reply("Okay, cancelled.")
            # anything else: treat as a new request

        if low in SMALLTALK:
            return self._reply(SMALLTALK[low]) if SMALLTALK[low] else None

        # teaching: "when I say X, do Y" / "every morning at 9 ..." / "undo that change"
        try:
            teach = skills.parse_teach(text)
        except ValueError:
            return self._reply("That time doesn't look right. Try something like 7:30 am or 18:00.")
        if teach:
            return self._reply(" ".join(self._exec_many(teach)))

        # a command the user taught me
        learned = skills.match(text)
        if learned:
            skills.mark_run("command", learned["id"], last_run=time.strftime("%Y-%m-%d %H:%M"))
            return self._run_steps(learned["steps"], learned["trigger"])

        # "what's on my screen" / "what does this error say": read the screen FIRST, then let the AI
        # answer from the real text (otherwise a small model may invent what the screen says)
        if vision.SCREEN_RX.search(low):
            self.emit("state", {"state": "acting"})
            seen = self._exec("read_screen", {"what": "screen" if "whole screen" in low or "everything" in low else "window"})
            if not self.engine:
                return self._reply(seen[:600])
            return self._think(f"{text}\n\n[read_screen result]\n{seen}\n\nAnswer from that text only. "
                               "If it doesn't contain what was asked, say so.")

        # instant path for common commands
        calls = intents.parse(text)
        if calls:
            if any(self._needs_confirm(n, a) for n, a in calls):
                return self._ask_confirm(calls, followup=False)
            results = self._exec_many(calls)
            return self._reply(" ".join(results))

        if not self.engine:
            if self.engine_status == "loading":
                return self._reply("My brain is still waking up. Give me a few seconds.")
            return self._reply("My AI model isn't available, but I can still run direct commands like open chrome or volume 50.")
        self._think(text)

    def _ask_confirm(self, calls, followup):
        self.pending = {"calls": calls, "followup": followup}
        descs = [actions.describe_call(n, a) for n, a in calls]
        self.emit("confirm", {"items": descs})
        spoken = []
        for n, a in calls:
            if n == "power":
                spoken.append({"shutdown": "shut down the PC", "restart": "restart the PC", "sleep": "put the PC to sleep",
                               "logoff": "sign you out"}.get(a.get("action"), a.get("action", "do that")))
            elif n == "delete_path":
                spoken.append(f"move {os.path.basename(str(a.get('path', '')).rstrip(chr(92))) or 'that'} to the Recycle Bin")
            elif n == "kill_process":
                spoken.append(f"force close {actions._proc_label(a.get('name'))}")
            elif n == "run_command":
                spoken.append("run that command")
            elif n == "move_path":
                spoken.append("move that")
            elif n == "empty_recycle_bin":
                spoken.append("permanently empty the Recycle Bin")
            else:
                spoken.append(descs[len(spoken)])
        self._reply("Just to be safe, should I " + " and ".join(spoken) + "?")

    def _say_chunk(self, s):
        s = (s or "").strip()
        # never read out tool-call text a small model wrote instead of calling the tool
        if s and not parse_written_calls(s) and "<tool_call>" not in s:
            self.speaker.say(s)

    def _think(self, content, role="user"):
        self.emit("state", {"state": "thinking"})
        # hard questions get the model's step-by-step reasoning mode (first step only, for speed)
        deep = role == "user" and wants_deep_thought(content)
        nudged = False
        for step in range(MAX_STEPS):
            started = {"v": False}

            # sentences are spoken as soon as they're written, except: once the model says
            # "let me check..." we hold speech back, because that attempt may be replaced by a nudge
            speech = {"buf": "", "held": [], "holding": False}
            can_hold = not nudged and role == "user"

            def on_delta(d):
                if not started["v"]:
                    started["v"] = True
                    self.emit("assistant_start", {})
                self.emit("delta", {"text": d})
                speech["buf"] += d
                while True:
                    m = SENTENCE_RX.match(speech["buf"])
                    if not m:
                        break
                    sentence = m.group(1)
                    speech["buf"] = speech["buf"][m.end():]
                    if can_hold and (speech["holding"] or PROMISE_RX.search(sentence)):
                        speech["holding"] = True
                        speech["held"].append(sentence)
                    else:
                        self._say_chunk(sentence)

            def on_think(t):
                self.emit("reasoning", {"text": t})

            engine = self.engine
            if engine is None:
                return self._reply("My brain is restarting. Try again in a few seconds.")
            if deep and step == 0:
                self.emit("state", {"state": "reasoning"})
            try:
                text, calls = engine.turn(content, role, on_delta, on_think=on_think, deep=deep and step == 0)
                self.emit("reasoning_end", {})
            except Exception as e:
                traceback.print_exc()
                if started["v"]:
                    self.emit("assistant_end", {"text": ""})
                # e.g. Ollama was closed or crashed: reconnect in the background
                self.reload_engine()
                return self._reply("I lost contact with my AI engine, so I'm reconnecting. "
                                   "Simple commands still work meanwhile.")
            will_nudge = not calls and can_hold and bool(PROMISE_RX.search(text or ""))
            if started["v"]:
                # drop the bubble if the reply was really tool calls, or if it was an empty promise
                # that is about to be redone; otherwise the user saw the same answer twice
                self.emit("assistant_end", {"text": "" if (calls or will_nudge) else text,
                                            "drop": bool(calls) or will_nudge})
            if will_nudge:
                # the model announced an action ("let me check the weather") but didn't do it:
                # nudge it once to actually call the tool. Its held-back speech is discarded.
                nudged = True
                self.emit("state", {"state": "acting"})
                content = ("[system] You said you would do that but did not call a tool. Call the right tool now. "
                           "If no tool is needed, give the final answer.")
                continue
            if not calls:
                if not text:
                    text = "Done."
                    self.emit("assistant", {"text": text})
                    self.speaker.say(text)
                else:
                    for s in speech["held"]:
                        self._say_chunk(s)
                    self._say_chunk(speech["buf"])  # the last, unfinished sentence
                    self.mind.note("nova", text)
                return
            # unknown tool names are not dropped: run_tool answers "I don't have a tool called X",
            # which goes back to the model so it can correct itself (and its history stays valid)
            if any(self._needs_confirm(n, a) for n, a in calls):
                return self._ask_confirm(calls, followup=True)
            self.emit("state", {"state": "acting"})
            results = [f"{n}: {r}" for (n, _), r in zip(calls, self._exec_many(calls))]
            content, role = "\n".join(results), "tool"
            self.emit("state", {"state": "thinking"})
        self._reply("I've done what I could.")

    # ------------------------------------------------------------ confirm via UI
    def answer_confirm(self, yes):
        self.submit("yes" if yes else "no", "button")
