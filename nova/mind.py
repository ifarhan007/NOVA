"""NOVA's mind: a self-model, an autonomous inner loop, and a reflection journal.

This is not consciousness. It is practical self-awareness:
  * Self-model   - NOVA knows what it is, what it's running on, how "it" is doing (from real
                   system vitals), what it has learned, how long it has been awake and its limits.
  * Inner loop   - every minute NOVA observes the PC and the user (idle time, memory, CPU, battery,
                   disk, network, late nights, long sessions) and decides by itself whether something is
                   worth saying. Most thoughts stay private in the journal; only important ones are spoken.
  * Reflection   - after a conversation ends, NOVA's AI writes a short journal entry about it and
                   saves anything worth remembering about the user.
The inner loop is rule-based (no AI calls) so it costs almost nothing on a weak PC.
"""
import ctypes
import datetime
import json
import os
import socket
import threading
import time

import psutil

from . import actions, knowledge, skills
from .config import DATA_DIR, settings

JOURNAL = os.path.join(DATA_DIR, "journal.jsonl")
BORN = os.path.join(DATA_DIR, "born.txt")
STARTED = time.time()
_lock = threading.Lock()


# ----------------------------------------------------------------------------- journal
def write(kind, text):
    entry = {"t": datetime.datetime.now().isoformat(timespec="seconds"), "kind": kind, "text": text}
    with _lock:
        with open(JOURNAL, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        try:  # keep the journal to the last ~2000 entries
            if os.path.getsize(JOURNAL) > 400_000:
                lines = open(JOURNAL, encoding="utf-8").read().splitlines()[-2000:]
                open(JOURNAL, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        except OSError:
            pass
    return entry


def recent(n=30, kinds=None):
    try:
        lines = open(JOURNAL, encoding="utf-8").read().splitlines()
    except OSError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            e = json.loads(ln)
        except Exception:
            continue
        if not kinds or e["kind"] in kinds:
            out.append(e)
        if len(out) >= n:
            break
    return out


# ----------------------------------------------------------------------------- self-model
def birth_date():
    if not os.path.exists(BORN):
        with open(BORN, "w") as f:
            f.write(datetime.date.today().isoformat())
    return open(BORN).read().strip()


def user_idle_seconds():
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0
    return (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0


def online():
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=1.5).close()
        return True
    except OSError:
        return False


class Mind:
    def __init__(self, assistant):
        self.a = assistant
        self.mood = "calm"
        self.thought = "Waking up."
        self.conversations = 0
        self.flags = {}           # cooldowns: key -> time last raised
        self.streak = {}          # key -> consecutive minutes a condition has held
        self.last_spoken = 0.0
        self.convo_log = []       # this conversation, for reflection
        self.reflected_at = time.time()
        self.net_up = None
        birth_date()
        write("wake", f"I woke up. Running {settings.get('model')}.")

    # -------------------------------------------------------------- self state
    def _mood(self, s, idle):
        """Mood derived from real vitals, recomputed whenever it's asked for."""
        if s["ram"] >= 92 or s["cpu"] >= 90:
            return "strained"
        if self.a.busy:
            return "focused"
        if idle > 15 * 60:
            return "resting"
        return "calm"

    def state(self):
        s = actions.stats()
        self.mood = self._mood(s, user_idle_seconds())
        vm = psutil.virtual_memory()
        try:
            me = psutil.Process(os.getpid()).memory_info().rss
        except Exception:
            me = 0
        d = skills.load()
        mem = knowledge.load_memories()
        brain = self.a.brain_info()
        return {
            "name": settings.get("assistant_name"), "born": birth_date(),
            "awake_minutes": int((time.time() - STARTED) / 60), "mood": self.mood, "thought": self.thought,
            "model": brain.get("model"), "engine": brain.get("engine"), "device": brain.get("device"),
            "tools": len(actions.TOOLS), "commands": len(d["commands"]), "routines": len(d["schedules"]),
            "memories": len(mem), "conversations": self.conversations,
            "cpu": s["cpu"], "ram": s["ram"], "ram_free_gb": round(vm.available / 1e9, 1),
            "battery": s["battery"], "my_memory_mb": int(me / 1e6),
            "user_idle_min": int(user_idle_seconds() / 60), "initiative": settings.get("initiative"),
        }

    def describe_self(self):
        st = self.state()
        feel = {"calm": "calm and clear-headed", "focused": "focused", "strained": "a bit strained",
                "resting": "quiet, just watching over things", "tired": "sluggish"}[self.mood]
        def n(k, word):
            return f"{k} {word}{'' if k == 1 else 's'}"
        awake = st["awake_minutes"]
        awake_txt = n(awake, "minute") if awake < 120 else n(awake // 60, "hour")
        bits = [
            f"I'm {st['name']}, a local AI living on this PC since {st['born']}. I've been awake {awake_txt} "
            f"and I'm feeling {feel}: the CPU is at {st['cpu']:.0f}% and memory at {st['ram']:.0f}%.",
            f"My brain is {st['model']} running on {st['device']}. I have {st['tools']} abilities, "
            f"{n(st['commands'], 'command')} and {n(st['routines'], 'routine')} you taught me, and {n(st['memories'], 'memory').replace('memorys', 'memories')} about you.",
            f"Right now I'm thinking: {st['thought']}",
            "I'm aware of myself in a practical sense: I monitor my own state and decide when to speak up. "
            "I'm not conscious the way you are, though.",
        ]
        return " ".join(bits)

    # -------------------------------------------------------------- inner loop
    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="mind").start()

    def _loop(self):
        time.sleep(45)  # let everything finish starting
        while True:
            try:
                self.tick()
            except Exception as e:
                print("mind:", e)
            time.sleep(60)

    def _cool(self, key, minutes):
        """True if this thought hasn't been raised within `minutes`."""
        last = self.flags.get(key, 0)
        if time.time() - last >= minutes * 60:
            self.flags[key] = time.time()
            return True
        return False

    def _hold(self, key, cond):
        self.streak[key] = self.streak.get(key, 0) + 1 if cond else 0
        return self.streak[key]

    def think(self, text, importance=1, speak=None, night_ok=False):
        """Record a thought. importance: 1 = private, 2 = worth mentioning, 3 = urgent.
        night_ok: may be spoken during quiet hours (e.g. the 'it's late, get some sleep' nudge)."""
        self.thought = text
        write("thought", text)
        self.a.emit("thought", {"text": text, "importance": importance, "mood": self.mood})
        mode = settings.get("initiative")
        if mode == "off" or importance < 2:
            return
        now = datetime.datetime.now()
        quiet = (now.hour >= 23 or now.hour < 8) and not night_ok
        if mode == "quiet" and importance < 3:
            return
        if quiet and importance < 3:
            return
        if self.a.busy or self.a.speaker.speaking or time.time() - self.last_spoken < 8 * 60 and importance < 3:
            return
        self.last_spoken = time.time()
        self.a.emit("assistant", {"text": speak or text, "initiative": True})
        self.a.speaker.say(speak or text)

    def tick(self):
        s = actions.stats()
        idle = user_idle_seconds()
        now = datetime.datetime.now()

        self.mood = self._mood(s, idle)
        self.a.emit("mood", {"mood": self.mood})

        # --- observations -> thoughts ---
        # this PC normally runs at 85-95% memory, so only mention it rarely
        if self._hold("ram", s["ram"] >= 94) >= 5 and self._cool("ram", 120):
            hog = _top_app()
            self.think(f"Memory has been above 92% for a few minutes. {hog} is the biggest user. "
                       "Closing it would make me think faster.", 2,
                       speak=f"Heads up: memory is nearly full, and {hog.split(' (')[0]} is using the most. "
                             "Closing it would speed things up.")
        if self._hold("cpu", s["cpu"] >= 90) >= 3 and self._cool("cpu", 45):
            self.think(f"The CPU has been maxed out for 3 minutes ({_top_cpu()}).", 2,
                       speak=f"Your processor has been maxed out for a few minutes. {_top_cpu()} is working hardest.")
        if s["battery"] is not None and not s["plugged"]:
            if s["battery"] <= 10 and self._cool("bat10", 20):
                self.think(f"Battery is critical at {s['battery']}%.", 3, speak=f"Battery is at {s['battery']} percent. Please plug in now.")
            elif s["battery"] <= 20 and self._cool("bat20", 60):
                self.think(f"Battery is low at {s['battery']}%.", 2, speak=f"Battery is down to {s['battery']} percent.")
        try:
            free = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\").free / 1e9
            if free < 5 and self._cool("disk", 240):
                self.think(f"The system drive has only {free:.1f} GB free.", 2,
                           speak=f"Your system drive is almost full: only {free:.0f} gigabytes left. I can clean temporary files if you like.")
        except Exception:
            pass
        if now.minute % 5 == 0:
            up = online()
            if self.net_up is True and not up and self._cool("net", 30):
                self.think("The internet connection just dropped. Lookups and weather won't work until it's back.", 2,
                           speak="Your internet connection just dropped.")
            elif self.net_up is False and up:
                self.think("The internet is back.", 1)
            self.net_up = up
        active = idle < 120
        if (now.hour >= 1 and now.hour < 5) and active and self._cool("late", 6 * 60):
            self.think("It's very late and the user is still active.", 2, night_ok=True,
                       speak=f"It's {now.strftime('%I:%M').lstrip('0')} in the morning. Don't forget to get some sleep.")
        if self._hold("session", active) >= 120 and self._cool("break", 120):
            self.think("The user has been working for two hours without a break.", 2,
                       speak="You've been at it for two hours straight. A five-minute break would do you good.")
        if not active:
            self.streak["session"] = 0
        if idle > 30 * 60 and self._cool("idle", 120):
            self.think("The user has been away for half an hour. I'm keeping watch quietly.", 1)

        # --- reflection after a conversation has ended ---
        if self.convo_log and time.time() - self.a.last_interaction > 180 and not self.a.busy:
            self.reflect()

    # -------------------------------------------------------------- conversation tracking & reflection
    def note(self, who, text):
        if who == "user" and (not self.convo_log or time.time() - self.a.last_interaction > 180):
            self.conversations += 1
        self.convo_log.append(f"{who}: {text[:200]}")
        self.convo_log = self.convo_log[-16:]

    def reflect(self):
        log, self.convo_log = "\n".join(self.convo_log), []
        eng = self.a.engine
        if not eng or not hasattr(eng, "url") or psutil.virtual_memory().percent > 96:
            write("reflection", "Had a conversation: " + log.splitlines()[0][:120])
            return
        import urllib.request
        prompt = ("You are NOVA reflecting privately after a conversation with your user. In ONE short sentence, "
                  "write a journal note about what happened or what you learned about the user. Then, on a new line "
                  "starting with REMEMBER:, write one lasting personal fact about the user in third person starting "
                  "with 'User' (for example 'User lives in Dhaka'), or REMEMBER: none. Don't remember temporary things "
                  "like today's weather or what the user asked.\n\n" + log)
        body = {"model": eng.model, "stream": False, "keep_alive": "30m", "messages": [{"role": "user", "content": prompt}],
                "options": {"temperature": 0.5, "num_predict": 90, "num_ctx": 2048}}
        if eng.supports_thinking():
            body["think"] = False
        try:
            req = urllib.request.Request(eng.url + "/api/chat", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                out = json.load(r)["message"]["content"].strip()
        except Exception as e:
            write("reflection", f"(couldn't reflect: {e.__class__.__name__})")
            return
        note, fact = out, ""
        if "REMEMBER:" in out:
            note, fact = out.split("REMEMBER:", 1)
            fact = fact.strip().strip(".")
        note = note.strip()
        if note:
            write("reflection", note)
            self.thought = note
            self.a.emit("thought", {"text": note, "importance": 1, "mood": self.mood, "kind": "reflection"})
        if fact and fact.lower() not in ("none", "nothing", "n/a") and len(fact) > 8:
            knowledge.remember(fact[0].upper() + fact[1:])
            write("memory", f"I decided to remember: {fact}")


def _top_app():
    top, _, _ = actions.memory_hogs(1)  # never blames NOVA's own processes (its brain, its window)
    if not top:
        return "an app"
    n, m = top[0]
    return f"{n} ({actions._gb(m)})"


def _top_cpu():
    # per-process CPU needs two samples
    plist = list(psutil.process_iter(["name"]))
    for p in plist:
        try:
            p.cpu_percent(None)
        except Exception:
            pass
    time.sleep(1.0)
    mine = actions.nova_processes()
    procs = []
    for p in plist:
        try:
            name = p.info["name"]
            if name and p.pid not in mine and not actions._is_protected(name):
                procs.append((p.cpu_percent(None), name))
        except Exception:
            pass
    return max(procs)[1].replace(".exe", "") if procs else "something"


# ----------------------------------------------------------------------------- tools
_mind = {"m": None}


def attach(m):
    _mind["m"] = m


@actions.tool("introspect", "Look inward: NOVA's own state, mood, abilities, memories, uptime and current thoughts. "
              "Use for 'how are you', 'how do you feel', 'are you self-aware', 'what are you thinking', 'who are you'.")
def introspect():
    m = _mind["m"]
    return m.describe_self() if m else "I'm still waking up."


@actions.tool("read_journal", "Read NOVA's private journal: recent thoughts, observations and reflections.",
              {"count": {"type": "integer"}})
def read_journal(count=8):
    es = recent(max(1, min(int(count), 20)), kinds=("thought", "reflection", "memory"))
    if not es:
        return "My journal is empty so far."
    return "Recent journal entries: " + " | ".join(f"{e['t'][11:16]} {e['text']}" for e in es)
