"""Learned commands and scheduled routines: how NOVA adapts without editing its code.

  "when I say gaming mode, close chrome and discord, set volume to 60 and open steam"
  "every morning at 9 tell me the weather"
  "every weekday at 6 pm remind me to stretch"

Everything is stored as data in data/skills.json. Every change is backed up first,
so any change can be undone. Core code is never touched.
"""
import datetime
import difflib
import glob
import json
import os
import re
import shutil
import threading
import time
import uuid

from . import intents
from .actions import TOOLS, tool
from .config import DATA_DIR

SKILLS_FILE = os.path.join(DATA_DIR, "skills.json")
BACKUP_DIR = os.path.join(DATA_DIR, "skills_backups")
os.makedirs(BACKUP_DIR, exist_ok=True)
_lock = threading.RLock()
_listeners = []  # called after any change (UI refresh)

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_WORDS = {
    "day": DAYS, "morning": DAYS, "evening": DAYS, "night": DAYS, "afternoon": DAYS,
    "weekday": DAYS[:5], "weekend": DAYS[5:],
    **{d: [d[:3]] for d in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")},
}
DEFAULT_HOUR = {"morning": 9, "afternoon": 14, "evening": 19, "night": 22}


def on_change(fn):
    _listeners.append(fn)


# ----------------------------------------------------------------------------- storage
def load():
    try:
        with open(SKILLS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    d.setdefault("commands", [])
    d.setdefault("schedules", [])
    return d


def _save(d):
    """Back up the current file, then write the new version."""
    with _lock:
        if os.path.exists(SKILLS_FILE):
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            shutil.copy2(SKILLS_FILE, os.path.join(BACKUP_DIR, f"skills_{stamp}.json"))
            for old in sorted(glob.glob(os.path.join(BACKUP_DIR, "skills_*.json")))[:-30]:
                os.remove(old)
        tmp = SKILLS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2, ensure_ascii=False)
        os.replace(tmp, SKILLS_FILE)
    for fn in _listeners:
        try:
            fn()
        except Exception:
            pass


# ----------------------------------------------------------------------------- step parsing
STEP_SPLIT = re.compile(r"\s*(?:,\s*(?:and\s+|then\s+)?|\s+and\s+then\s+|\s+then\s+|\s+and\s+|;\s*)", re.I)
PREFIXES = re.compile(r"^(?:please\s+|also\s+|then\s+|tell me\s+|give me\s+|show me\s+|let me know\s+|check\s+)", re.I)


def _norm(t):
    return re.sub(r"[^\w\s%:.'-]", " ", t.lower()).strip()


def parse_steps(text):
    """Turn 'close chrome and discord, set volume to 60 and open steam' into steps.
    Each step is {"text", "calls"}; calls is None when the AI must handle it at run time."""
    if re.match(r"^\s*(?:remind me|say)\b", text, re.I):  # a reminder is one step: "remind me to eat and stretch"
        return [{"text": text.strip(" ."), "calls": _parse_one(text.strip(" ."))}]
    parts = [p.strip(" .") for p in STEP_SPLIT.split(text.strip()) if p and p.strip(" .")]
    steps, prev_verb = [], None
    for p in parts:
        calls = _parse_one(p)
        if calls is None and prev_verb and len(p.split()) <= 3:
            calls = _parse_one(f"{prev_verb} {p}")  # "close chrome and discord" -> "close discord"
            if calls:
                p = f"{prev_verb} {p}"
        m = re.match(r"(open|close|launch|start|quit|kill)\b", p, re.I)
        if m:
            prev_verb = m.group(1)
        steps.append({"text": p, "calls": calls})
    return steps


def _parse_one(p):
    m = re.match(r"^(?:remind me (?:to|that)|say)\s+(.+)$", p, re.I)
    if m:
        return [["say_text", {"text": ("Reminder: " if p.lower().startswith("remind") else "") + m.group(1)}]]
    for variant in (p, PREFIXES.sub("", p), "what's " + PREFIXES.sub("", p)):
        r = intents.parse(variant)
        if r:
            return [[n, a] for n, a in r]
    return None


def describe_steps(steps):
    out = []
    for s in steps:
        out.append(s["text"] if s["calls"] else f"{s['text']} (AI)")
    return " → ".join(out)


def is_risky(steps):
    return any(TOOLS.get(n, {}).get("risky") and not (n == "power" and a.get("action") in ("lock", "cancel"))
               for s in steps for n, a in (s["calls"] or []))


# ----------------------------------------------------------------------------- matching
FILLERS = {"please", "run", "activate", "start", "do", "enable", "engage", "initiate", "execute", "now", "nova", "the", "go"}


def _key(t):
    words = [w for w in _norm(t).split() if w not in FILLERS]
    return " ".join(words)


def match(text):
    """Return the learned command this text triggers, if any (tolerates small voice slips)."""
    k = _key(text)
    if not k:
        return None
    cmds = [c for c in load()["commands"] if c.get("enabled", True)]
    for c in cmds:
        if _key(c["trigger"]) == k:
            return c
    keys = {_key(c["trigger"]): c for c in cmds}
    close = difflib.get_close_matches(k, list(keys), n=1, cutoff=0.88)
    return keys[close[0]] if close else None


# ----------------------------------------------------------------------------- tools
@tool("say_text", "Say something out loud (used by routines and reminders).", {"text": {"type": "string"}}, ["text"])
def say_text(text):
    return text


@tool("learn_command", "Teach NOVA a new custom voice/text command. trigger = the phrase the user will say; "
      "actions = what to do, in plain words, e.g. 'close chrome and discord, set volume to 60 and open steam'.",
      {"trigger": {"type": "string"}, "actions": {"type": "string"}}, ["trigger", "actions"])
def learn_command(trigger, actions):
    trigger = trigger.strip(" \"'.,")
    if len(_key(trigger)) < 2:
        return "That trigger phrase is too short."
    steps = parse_steps(actions)
    if not steps:
        return "I couldn't work out any actions from that."
    with _lock:
        d = load()
        existing = [c for c in d["commands"] if _key(c["trigger"]) == _key(trigger)]
        d["commands"] = [c for c in d["commands"] if _key(c["trigger"]) != _key(trigger)]
        d["commands"].append({"id": uuid.uuid4().hex[:8], "trigger": trigger, "actions": actions, "steps": steps,
                              "enabled": True, "created": datetime.date.today().isoformat(), "runs": 0})
        _save(d)
    verb = "Updated" if existing else "Learned"
    return f"{verb} \"{trigger}\": {describe_steps(steps)}."


@tool("forget_command", "Delete a learned custom command or scheduled routine by its trigger/name.",
      {"name": {"type": "string"}}, ["name"])
def forget_command(name):
    k = _key(name)
    with _lock:
        d = load()
        nc = [c for c in d["commands"] if _key(c["trigger"]) != k]
        ns = [s for s in d["schedules"] if _key(s["actions"]) != k and s["id"] != name and _key(s.get("label", "")) != k]
        removed = (len(d["commands"]) - len(nc)) + (len(d["schedules"]) - len(ns))
        if not removed:
            return f"I don't have a command or routine called {name}."
        d["commands"], d["schedules"] = nc, ns
        _save(d)
    return f"Forgot {name}."


@tool("list_skills", "List the custom commands and scheduled routines NOVA has learned.")
def list_skills():
    d = load()
    if not d["commands"] and not d["schedules"]:
        return "I haven't learned any custom commands or routines yet."
    out = []
    for c in d["commands"]:
        out.append(f"\"{c['trigger']}\": {describe_steps(c['steps'])}")
    for s in d["schedules"]:
        out.append(f"{schedule_label(s)}: {s['actions']}")
    return "I know: " + "; ".join(out) + "."


def parse_time(hour, minute, ampm, word):
    h, mnt = int(hour), int(minute or 0)
    ap = (ampm or "").replace(".", "").lower()
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    elif not ap and word in ("evening", "night") and h < 12:
        h += 12
    elif not ap and word == "afternoon" and h < 12:
        h += 12
    if not (0 <= h < 24 and 0 <= mnt < 60):
        raise ValueError("bad time")
    return f"{h:02d}:{mnt:02d}"


@tool("schedule_task", "Schedule a recurring routine. time = 'HH:MM' 24-hour; days = 'daily', 'weekdays', "
      "'weekends' or day names; actions = what to do in plain words.",
      {"time": {"type": "string"}, "days": {"type": "string"}, "actions": {"type": "string"}}, ["time", "actions"])
def schedule_task(time, actions, days="daily"):
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?\s*$", str(time), re.I)
    if not m:
        return "Please give a time like 09:00 or 6 pm."
    hhmm = parse_time(m.group(1), m.group(2), m.group(3), "")
    dl = str(days or "daily").lower()
    dayset = DAYS[:5] if "weekday" in dl else DAYS[5:] if "weekend" in dl else \
        [d[:3] for d in DAY_WORDS if d in dl and len(DAY_WORDS[d]) == 1] or DAYS
    steps = parse_steps(actions)
    if is_risky(steps):
        return ("I won't schedule risky actions like shutting down or deleting, because nobody would be "
                "here to confirm them.")
    with _lock:
        d = load()
        d["schedules"].append({"id": uuid.uuid4().hex[:8], "time": hhmm, "days": dayset, "actions": actions,
                               "steps": steps, "enabled": True, "last_run": "", "label": actions[:40]})
        _save(d)
    return f"Scheduled: {schedule_label(d['schedules'][-1])}, I'll {_you(actions)}."


def _you(text):
    """'tell me the weather' -> 'tell you the weather' (for confirmations)."""
    swaps = {"me": "you", "my": "your", "i": "you", "mine": "yours", "i'm": "you're"}
    return " ".join(swaps.get(w.lower(), w) for w in text.split())


def schedule_label(s):
    days = s["days"]
    dtxt = "every day" if len(days) == 7 else "weekdays" if days == DAYS[:5] else "weekends" if days == DAYS[5:] \
        else ", ".join(d.capitalize() for d in days)
    h, m = map(int, s["time"].split(":"))
    return f"{dtxt} at {datetime.time(h, m).strftime('%I:%M %p').lstrip('0')}"


@tool("undo_skill_change", "Undo the last change to learned commands or routines.")
def undo_skill_change():
    backups = sorted(glob.glob(os.path.join(BACKUP_DIR, "skills_*.json")))
    if not backups:
        return "There's nothing to undo."
    last = backups[-1]
    with _lock:
        shutil.copy2(last, SKILLS_FILE)
        os.remove(last)
    for fn in _listeners:
        fn()
    return "Undone. I've restored the previous version of my learned commands."


def set_enabled(kind, sid, on):
    with _lock:
        d = load()
        for x in d["commands" if kind == "command" else "schedules"]:
            if x["id"] == sid:
                x["enabled"] = bool(on)
        _save(d)


def delete(kind, sid):
    with _lock:
        d = load()
        key = "commands" if kind == "command" else "schedules"
        d[key] = [x for x in d[key] if x["id"] != sid]
        _save(d)


def mark_run(kind, sid, **fields):
    """Bookkeeping without creating an undo backup."""
    with _lock:
        d = load()
        for x in d["commands" if kind == "command" else "schedules"]:
            if x["id"] == sid:
                x.update(fields)
                if kind == "command":
                    x["runs"] = x.get("runs", 0) + 1
        tmp = SKILLS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2, ensure_ascii=False)
        os.replace(tmp, SKILLS_FILE)


# ----------------------------------------------------------------------------- natural-language teaching
TEACH_RX = [
    re.compile(r"^(?:nova,?\s+)?(?:when(?:ever)?|if)\s+i\s+say\s+[\"']?(?P<trigger>.+?)[\"']?\s*,\s*(?:you should\s+|please\s+|then\s+)?(?P<actions>.+)$", re.I),
    re.compile(r"^(?:nova,?\s+)?(?:when(?:ever)?|if)\s+i\s+say\s+[\"'](?P<trigger>.+?)[\"']\s+(?:you should\s+|please\s+|then\s+)?(?P<actions>.+)$", re.I),
    re.compile(r"^(?:nova,?\s+)?(?:create|make|add|teach (?:you|yourself)|learn)\s+(?:a\s+)?(?:new\s+)?(?:custom\s+)?(?:command|routine|shortcut|macro|mode)?\s*(?:called|named)\s+[\"']?(?P<trigger>.+?)[\"']?\s*(?:that|which|to|:|,)\s+(?P<actions>.+)$", re.I),
]
SCHED_RX = re.compile(
    r"^(?:nova,?\s+)?(?:remind me\s+)?(?:every|each)\s+(?P<word>day|morning|afternoon|evening|night|weekday|weekend|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?(?:\s+(?:morning|evening|night))?"
    r"(?:\s+at\s+(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm|a\.m\.|p\.m\.)?)?\s*,?\s+(?P<actions>.+)$", re.I)


def parse_teach(text):
    """Recognise teaching/scheduling sentences. Returns [(tool, args)] or None."""
    t = text.strip().rstrip(".!")
    for rx in TEACH_RX:
        m = rx.match(t)
        if m:
            return [("learn_command", {"trigger": m.group("trigger"), "actions": m.group("actions")})]
    m = SCHED_RX.match(t)
    if m:
        word = m.group("word").lower()
        if m.group("h"):
            hhmm = parse_time(m.group("h"), m.group("m"), m.group("ap"), word)
        elif word in DEFAULT_HOUR:
            hhmm = f"{DEFAULT_HOUR[word]:02d}:00"
        else:
            return None
        days = "weekdays" if word == "weekday" else "weekends" if word == "weekend" else \
            word if word in DAY_WORDS and len(DAY_WORDS[word]) == 1 else "daily"
        actions = m.group("actions")
        if t.lower().startswith("remind me") and not actions.lower().startswith(("remind", "say")):
            actions = "remind me " + actions
        return [("schedule_task", {"time": hhmm, "days": days, "actions": actions})]
    m = re.match(r"^(?:undo|revert)\s+(?:that|the last)\s*(?:change|command|routine|skill)?$", t, re.I)
    if m:
        return [("undo_skill_change", {})]
    if re.match(r"^(?:what|which)\s+(?:custom\s+)?(?:commands|routines|skills)\s+(?:do you (?:know|have)|have you learned)|^list\s+(?:your\s+)?(?:commands|routines|skills)", t, re.I):
        return [("list_skills", {})]
    m = re.match(r"^(?:forget|delete|remove)\s+(?:the\s+)?(?:command|routine|skill)\s+[\"']?(.+?)[\"']?$", t, re.I)
    if m:
        return [("forget_command", {"name": m.group(1)})]
    return None


# ----------------------------------------------------------------------------- scheduler
def due_schedules(now=None):
    now = now or datetime.datetime.now()
    today, hhmm, dow = now.date().isoformat(), now.strftime("%H:%M"), DAYS[now.weekday()]
    out = []
    for s in load()["schedules"]:
        if s.get("enabled", True) and dow in s["days"] and s["time"] <= hhmm and s.get("last_run") != today:
            # only fire within 30 minutes of the time (don't replay old ones after a reboot)
            h, m = map(int, s["time"].split(":"))
            if (now - now.replace(hour=h, minute=m, second=0)).total_seconds() <= 1800:
                out.append(s)
    return out


def start_scheduler(run):
    def loop():
        while True:
            try:
                for s in due_schedules():
                    mark_run("schedule", s["id"], last_run=datetime.date.today().isoformat())
                    run(s)
            except Exception as e:
                print("scheduler:", e)
            time.sleep(20)
    threading.Thread(target=loop, daemon=True, name="scheduler").start()
