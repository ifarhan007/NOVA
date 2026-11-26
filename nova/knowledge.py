"""Knowledge and memory tools that make NOVA smarter than its small model alone:
  * lookup      - Wikipedia / DuckDuckGo facts (so it doesn't have to guess)
  * weather     - current weather and forecast
  * calculate   - exact math (small models are bad at arithmetic)
  * remember / forget / memories - long-term memory about you, kept across restarts
  * screen_context - what app/window you're using, and text you've selected
"""
import ast
import datetime
import json
import math
import operator
import os
import re
import threading
import time
import urllib.parse
import urllib.request

from .actions import gw, pyautogui, pyperclip, tool
from .config import DATA_DIR

UA = {"User-Agent": "NOVA-LocalAssistant/1.0 (offline desktop assistant)"}
MEMORY_FILE = os.path.join(DATA_DIR, "memory.json")
_mem_lock = threading.Lock()


def _get_json(url, timeout=8):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


# ----------------------------------------------------------------------------- facts
@tool("lookup", "Look up facts about a person, place, thing, event or concept (Wikipedia + web answers). "
      "Use this instead of guessing for factual questions.",
      {"query": {"type": "string", "description": "What to look up, e.g. 'Eiffel Tower height'"}}, ["query"])
def lookup(query):
    """Wikipedia first (relevance-ranked, and we always say which article we used, so a wrong
    match is visible); DuckDuckGo only for direct answers or when Wikipedia finds nothing."""
    q = query.strip()
    net_error = None
    try:
        s = _get_json("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
            {"action": "query", "list": "search", "srsearch": q, "srlimit": 3, "format": "json"}))
        hits = s.get("query", {}).get("search", [])
        for h in hits:
            title = h["title"]
            p = _get_json("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_")))
            if p.get("type") == "disambiguation":
                continue  # "Python may refer to..." is useless; try the next result
            extract = p.get("extract", "")
            if extract:
                others = [x["title"] for x in hits if x["title"] != title][:2]
                tail = f" (Other matches: {', '.join(others)}.)" if others else ""
                return f"From Wikipedia, \"{title}\": {extract[:900]}{tail}"
    except Exception as e:
        net_error = e
    try:
        d = _get_json("https://api.duckduckgo.com/?" + urllib.parse.urlencode(
            {"q": q, "format": "json", "no_html": 1, "skip_disambig": 1}))
        if d.get("Answer"):
            return f"Answer: {str(d['Answer'])[:500]}"
        if d.get("AbstractText"):
            return f"About \"{d.get('Heading') or q}\": {d['AbstractText'][:700]}"
        if d.get("Definition"):
            return f"Definition: {d['Definition'][:500]}"
    except Exception as e:
        net_error = net_error or e
    if net_error:
        return f"I couldn't reach the internet to look that up ({net_error.__class__.__name__})."
    return f"I couldn't find anything reliable about {q}."


@tool("weather", "Get the current weather and today's forecast. Leave place empty for the user's home location.",
      {"place": {"type": "string"}})
def weather(place=""):
    from .config import settings
    place = (place or "").strip(" .,?")
    home = (settings.get("location") or "").strip()
    # "weather in <my neighbourhood>" when home is "<Neighbourhood>, <City>" -> use the precise home string
    # (on its own, a neighbourhood name can match a different town with the same name)
    if place and home and (place.lower() in home.lower() or place.lower() in ("home", "here", "my area", "my city")):
        place = ""
    target = place or home
    try:
        # with no saved location the service guesses from the internet connection
        d = _get_json(f"https://wttr.in/{urllib.parse.quote(target)}?format=j1", timeout=10)
        c = d["current_condition"][0]
        today = d["weather"][0]
        area = d.get("nearest_area", [{}])[0]
        country = area.get("country", [{}])[0].get("value", "")
        if not target:
            name = f"your area ({country})" if country else "your area"
        elif target == home:
            name = home  # the user's own words for their home
        else:
            # a place the user named: always say the country the service matched, so a wrong
            # match ("Mirpur" -> Pakistan instead of Dhaka) is obvious instead of silent
            name = target.title() + (f", {country}" if country and country.lower() not in target.lower() else "")
        out = (f"In {name} it's {c['temp_C']} degrees C, feels like {c['FeelsLikeC']}, "
               f"{c['weatherDesc'][0]['value'].lower()}, humidity {c['humidity']}%. "
               f"Today: high {today['maxtempC']}, low {today['mintempC']}.")
        if not target:
            out += " Tell me \"I live in\" and your city so I can be precise."
        return out
    except Exception as e:
        return f"I couldn't get the weather right now ({e.__class__.__name__})."


@tool("set_location", "Save the user's home city/area, used for weather. Use when the user says where they live.",
      {"place": {"type": "string"}}, ["place"])
def set_location(place):
    from .config import settings
    place = place.strip(" .,!").title()
    if len(place) < 2:
        return "Which city or area do you live in?"
    settings.update({"location": place})
    return f"Got it, your location is {place}. I'll use it for weather."


# ----------------------------------------------------------------------------- math
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {k: getattr(math, k) for k in ("sqrt", "sin", "cos", "tan", "log", "log10", "log2", "exp", "floor",
                                        "ceil", "factorial", "radians", "degrees", "asin", "acos", "atan")}
_FUNCS.update(abs=abs, round=round, min=min, max=max)
_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(b) > 1000:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    raise ValueError("unsupported expression")


@tool("calculate", "Calculate a math expression exactly, e.g. '15% of 240' -> '0.15*240', '(3+4)**2', 'sqrt(2)'. "
      "Always use this for arithmetic instead of doing it in your head.",
      {"expression": {"type": "string"}}, ["expression"])
def calculate(expression):
    e = expression.lower().replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", "")
    e = e.replace("% of", "/100*").replace("percent of", "/100*")
    try:
        v = _eval(ast.parse(e, mode="eval"))
    except Exception:
        return f"I couldn't calculate {expression!r}."
    if isinstance(v, float):
        v = round(v, 10)
        if v.is_integer():
            v = int(v)
    return f"{expression} = {v}"


# ----------------------------------------------------------------------------- memory
def load_memories():
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _save(mem):
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(mem, f, indent=2, ensure_ascii=False)


def memory_text(limit=25):
    mem = load_memories()[-limit:]
    return "\n".join(f"- {m['fact']}" for m in mem)


@tool("remember", "Save a fact about the user to long-term memory (their name, preferences, important info). "
      "Use when the user says 'remember...' or shares a lasting personal detail.",
      {"fact": {"type": "string", "description": "Short fact, e.g. 'User's favourite game is Valorant'"}}, ["fact"])
def remember(fact):
    fact = fact.strip().rstrip(".")
    # keep memories in one consistent voice: about "the user", never "you"/"I"
    fact = re.sub(r"^(?:you mentioned (?:that )?|the user mentioned (?:that )?)", "", fact, flags=re.I)
    fact = re.sub(r"^your\b", "User's", fact, flags=re.I)
    fact = re.sub(r"^(?:you|i)\b", "User", fact, flags=re.I)
    if fact:
        fact = fact[0].upper() + fact[1:]
    with _mem_lock:
        mem = load_memories()
        if any(m["fact"].lower() == fact.lower() for m in mem):
            return "I already know that."
        mem.append({"fact": fact, "date": datetime.date.today().isoformat()})
        _save(mem[-200:])
    return f"Got it, I'll remember that {fact[0].lower() + fact[1:]}"


@tool("forget", "Delete memories that match some words.", {"about": {"type": "string"}}, ["about"])
def forget(about):
    with _mem_lock:
        mem = load_memories()
        keep = [m for m in mem if about.lower() not in m["fact"].lower()]
        _save(keep)
    n = len(mem) - len(keep)
    return f"Forgot {n} thing{'s' if n != 1 else ''} about {about}." if n else f"I had nothing saved about {about}."


@tool("memories", "List what NOVA remembers about the user.")
def memories():
    t = memory_text(50)
    return "I remember:\n" + t if t else "I don't have any memories saved yet."


# ----------------------------------------------------------------------------- screen context
def active_window_title():
    try:
        w = gw.getActiveWindow() if gw else None
        return (w.title or "").strip() if w else ""
    except Exception:
        return ""


_last_user_window = {"title": "", "hwnd": None}


def _track_windows():
    """Remember the last window the user used other than NOVA itself, so 'this' makes
    sense even when the request was typed into NOVA."""
    while True:
        try:
            w = gw.getActiveWindow() if gw else None
            t = (w.title or "").strip() if w else ""
            if t and t != "NOVA" and "Task Switching" not in t and t != "Program Manager":
                _last_user_window.update(title=t, hwnd=w._hWnd)
        except Exception:
            pass
        time.sleep(1.0)


threading.Thread(target=_track_windows, daemon=True, name="wintrack").start()


def user_window_title():
    t = active_window_title()
    return _last_user_window["title"] if (not t or t == "NOVA") else t


@tool("screen_context", "See what the user is working on: the active window and any text they have selected. "
      "Use for 'this', 'what I selected', 'explain this', 'summarise this', 'translate this'.")
def screen_context():
    if active_window_title() == "NOVA":
        return (f"The user was last using: {user_window_title() or 'unknown'}. Selected text can only be read "
                "when the request is made by voice while that window is in front.")
    title = active_window_title()
    selected = ""
    if pyperclip and pyautogui:
        try:
            old = pyperclip.paste()
            pyperclip.copy("")
            pyautogui.hotkey("ctrl", "c")
            time.sleep(0.25)
            selected = pyperclip.paste()
            pyperclip.copy(old)  # put the user's clipboard back
        except Exception:
            pass
    parts = [f"Active window: {title or 'unknown'}"]
    parts.append(f"Selected text: {selected[:3000]}" if selected.strip() else "No text is selected.")
    return "\n".join(parts)
