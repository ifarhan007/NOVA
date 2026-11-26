"""Instant command parser.

Common commands are recognised here with patterns so they run immediately,
without waiting for the language model. Anything not recognised goes to the
brain. Returns a list of (tool_name, args) or None.
"""
import re

NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
    "a": 1, "an": 1, "half": 0.5,
}


NUM_WORDS.update({"eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "sixteen": 16,
                  "seventeen": 17, "eighteen": 18, "nineteen": 19, "to": None, "too": None, "for": None})


def _num(s):
    """'forty five' -> 45, 'one hundred' -> 100, '2.5' -> 2.5. Speech mishearings like
    'two forty' (= 'to forty') -> 40."""
    if s is None:
        return None
    s = s.strip().lower().rstrip("%")
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        pass
    words = [w for w in re.split(r"[\s-]+", s) if w and w != "and"]
    if len(words) > 1:
        words = [w for w in words if w not in ("a", "an")] or words
    if not words or any(w not in NUM_WORDS for w in words):
        return None
    vals = [NUM_WORDS[w] for w in words if NUM_WORDS[w] is not None]
    if not vals:
        return None
    # "two forty" / "to forty": a leading small number before a tens word is a misheard "to"
    if len(vals) >= 2 and vals[0] < 10 and vals[1] >= 20 and words[0] in ("two", "to", "too"):
        vals = vals[1:]
    total, cur = 0, 0
    for v in vals:
        if v == 100:
            cur = (cur or 1) * 100
        elif v == 0.5 and cur:
            cur += 0.5
        else:
            cur += v
    return total + cur


# Common speech-recognition slips, fixed before parsing voice commands.
VOICE_FIXES = [
    (r"^(?:said|sat|sent|sit)\s+(?=(?:the\s+)?(?:volume|brightness|timer|a timer))", "set "),
    (r"\b(volume|brightness)\s+(?:two|too)\s+(?=\w)", r"\1 to "),
    (r"^(?:open|launch)\s+(?:the\s+)?note\s*pad\b", "open notepad"),
    (r"\bper\s*cent\b", "percent"),
]


def fix_voice(text):
    t = text.lower().strip()
    for rx, rep in VOICE_FIXES:
        t = re.sub(rx, rep, t)
    return t


FILLER = r"(?:please\s+|can you\s+|could you\s+|would you\s+|will you\s+|hey\s+|just\s+|now\s+|for me\s*)*"
NUM = r"(\d+(?:\.\d+)?|[a-z\- ]+?)"

RULES = []


def rule(pattern):
    def wrap(fn):
        # polite/trailing words never change the command: "launch spotify for me", "is it cold outside right now"
        RULES.append((re.compile(r"^" + FILLER + pattern + r"(?:\s+(?:please|for me|right now|now|thanks|thank you))*[.!?]*$",
                                 re.I), fn))
        return fn
    return wrap


@rule(r"(?:set\s+)?(?:the\s+)?volume\s+(?:to\s+|at\s+)?" + NUM + r"\s*(?:%|percent)?")
def _vol(m):
    n = _num(m.group(1))
    return [("set_volume", {"level": n})] if n is not None else None


@rule(r"(?:turn|crank)\s+(?:the\s+)?(?:volume|sound|it)\s+(up|down)(?:\s+(?:a\s+lot|more))?|(?:volume|sound)\s+(up|down)|(louder|quieter|softer)")
def _volstep(m):
    word = (m.group(1) or m.group(2) or m.group(3) or "").lower()
    up = word in ("up", "louder")
    return [("change_volume", {"delta": 10 if up else -10})]


@rule(r"(?:i need it|make it|can you make it|let's make it|it should be|turn it)\s+(?:a\s+(?:bit|little|lot)\s+|much\s+)?"
      r"(louder|quieter|softer)(?:\s+in here)?")
def _volstep2(m):
    return [("change_volume", {"delta": 10 if m.group(1).lower() == "louder" else -10})]


@rule(r"(?:it's|it is|that's|that is|this is)\s+(?:way\s+|much\s+|a bit\s+)?too\s+(loud|quiet)(?:\s+in here)?")
def _toolevel(m):
    return [("change_volume", {"delta": -10 if m.group(1).lower() == "loud" else 10})]


@rule(r"(un)?mute(?:\s+(?:the\s+)?(?:sound|volume|audio|pc|computer))?")
def _mute(m):
    return [("mute", {"on": not m.group(1)})]


@rule(r"(?:set\s+)?(?:the\s+)?(?:screen\s+)?brightness\s+(?:to\s+)?" + NUM + r"\s*(?:%|percent)?")
def _bright(m):
    n = _num(m.group(1))
    return [("set_brightness", {"level": n})] if n is not None else None


@rule(r"(?:play|pause|resume)(?:\s+(?:the\s+)?(?:music|song|video|media))?")
def _pp(m):
    return [("media", {"action": "play_pause"})]


@rule(r"(?:next|skip)(?:\s+(?:the\s+)?(?:song|track|video))?")
def _next(m):
    return [("media", {"action": "next"})]


@rule(r"(?:previous|last|go back a)\s*(?:song|track|video)?")
def _prev(m):
    return [("media", {"action": "previous"})]


@rule(r"(?:open|launch|start|run)\s+(?:the\s+)?(?:settings\s+(?:for\s+)?|)(display|sound|wi-?fi|bluetooth|battery|network|update|windows update|wallpaper|background|privacy|night light|notifications|storage|mouse|keyboard|themes|taskbar|startup)\s+settings")
def _settings(m):
    return [("open_settings", {"page": m.group(1)})]


@rule(r"(?:open|show)\s+(?:my\s+|the\s+)?(desktop|downloads|documents|pictures|music|videos)(?:\s+folder)?")
def _folder(m):
    return [("open_path", {"path": m.group(1)})]


@rule(r"(?:open|go to|visit)\s+(?:the\s+)?(?:website\s+)?((?:https?://)?[\w\-]+(?:\.[\w\-]+)+(?:/\S*)?)")
def _url(m):
    return [("open_url", {"url": m.group(1)})]


@rule(r"(?:open|launch|start|run|fire up)\s+(?:the\s+|my\s+)?(.+?)(?:\s+app(?:lication)?)?")
def _open(m):
    name = m.group(1).strip()
    if len(name) > 40 or " and " in name:
        return None
    # only take the fast path when the app really exists; "open a new tab" goes to the AI
    from . import actions
    import shutil
    if actions._find_app(name) or shutil.which(name) or shutil.which(name + ".exe"):
        return [("open_app", {"name": name})]
    return None


FILE_KINDS = {"photo": "image", "photos": "image", "picture": "image", "pictures": "image", "image": "image",
              "images": "image", "pic": "image", "pics": "image", "video": "video", "videos": "video",
              "song": "music", "songs": "music", "music": "music", "document": "document", "documents": "document",
              "doc": "document", "docs": "document", "pdf": "document", "pdfs": "document", "folder": "folder",
              "spreadsheet": "document", "presentation": "document", "file": "", "files": ""}
WHEN = [(r"\b(?:from |taken |made |changed )?today\b", 1), (r"\b(?:from |taken )?yesterday\b", 2),
        (r"\b(?:from |taken )?this week\b", 7), (r"\b(?:from |taken )?last week\b", 14),
        (r"\b(?:from |taken )?this month\b", 31)]


def _file_query(words):
    """'the project report pdf I made this week' -> ('project report pdf', 'document', 7)"""
    t, days = " " + words.lower() + " ", 0
    for rx, d in WHEN:
        if re.search(rx, t):
            t, days = re.sub(rx, " ", t), d
    t = re.sub(r"\b(?:that |which )?i (?:took|made|saved|downloaded|wrote|got|had|created)\b", " ", t)
    toks = [w for w in t.split() if w]
    kind = ""
    for w in toks:
        if FILE_KINDS.get(w):
            kind = FILE_KINDS[w]
    keep = [w for w in toks if w not in FILE_KINDS or w in ("pdf", "pdfs")]  # "pdf" is also part of the file name
    return " ".join(w.rstrip("s") if w == "pdfs" else w for w in keep), kind, days


@rule(r"(?:find|locate|where(?:'s| is| are| did i (?:put|save))|search (?:for|my pc for))\s+(?:my|the|all my|all the)\s+(.+?)")
def _find_file(m):
    name, kind, days = _file_query(m.group(1))
    if not name and not (kind or days):
        return None
    return [("search_files", {"name": name, "kind": kind or "any", "days": days})]


@rule(r"(?:open|show me)\s+(?:my|the)\s+(.+?)")
def _open_file(m):
    """'open my resume' / 'open the project report pdf' - only when such a file is in the index."""
    from . import filesearch
    name, kind, _ = _file_query(m.group(1))
    if not name or not filesearch.state["ready"] or not filesearch.search(name, kind, 0, 1):
        return None
    return [("open_found_file", {"name": name, "kind": kind or "any"})]


@rule(r"(?:close|quit|exit|kill|shut)\s+(?:down\s+)?(?:the\s+|my\s+)?(.+?)(?:\s+app(?:lication)?)?")
def _close(m):
    name = m.group(1).strip().lower()
    if name in ("window", "this window", "this", "it", "current window"):
        return [("window", {"action": "close", "title": "current"})]
    if name in ("computer", "pc", "the computer", "the pc", "down"):
        return [("power", {"action": "shutdown"})]
    if len(name) > 40:
        return None
    return [("close_app", {"name": name})]


@rule(r"(minimi[sz]e|maximi[sz]e|restore)\s+(?:the\s+|this\s+)?(?:window|it|everything)?")
def _win(m):
    a = m.group(1).lower().replace("s", "z")
    if "everything" in m.group(0).lower():
        return [("show_desktop", {})]
    return [("window", {"action": "minimize" if a.startswith("mini") else "maximize" if a.startswith("maxi") else "restore",
                        "title": "current"})]


@rule(r"(?:show|go to)\s+(?:the\s+)?desktop|minimi[sz]e\s+all(?:\s+windows)?")
def _desk(m):
    return [("show_desktop", {})]


@rule(r"(?:switch|change)\s+(?:the\s+)?windows?|alt\s*tab")
def _switch(m):
    return [("switch_window", {})]


@rule(r"(?:switch|go)\s+to\s+(?:the\s+)?(.+?)(?:\s+window)?")
def _focus(m):
    title = m.group(1).strip()
    if title.lower() in ("sleep", "bed"):
        return [("power", {"action": "sleep"})]
    # only a fast-path if such a window really exists ("switch to dark mode" goes to the AI)
    from . import actions
    if actions.gw and actions._find_window(title):
        return [("window", {"action": "focus", "title": title})]
    return None


@rule(r"(?:take\s+(?:a\s+)?)?screen\s*shot|capture\s+(?:the\s+)?screen")
def _shot(m):
    return [("screenshot", {})]


@rule(r"(?:search|google|look up)\s+(?:for\s+|the web for\s+|google for\s+)?(.+?)(?:\s+on google)?")
def _search(m):
    q = m.group(1)
    if q.lower().endswith(" on youtube"):
        return [("youtube", {"query": q[:-11]})]
    return [("web_search", {"query": q})]


@rule(r"(?:play|search|find|watch)\s+(.+?)\s+on\s+youtube|youtube\s+(.+)")
def _yt(m):
    return [("youtube", {"query": m.group(1) or m.group(2)})]


@rule(r"type\s+(.+)")
def _type(m):
    return [("type_text", {"text": m.group(1)})]


@rule(r"press\s+(.+)")
def _press(m):
    return [("press_keys", {"keys": m.group(1).replace(" plus ", "+").replace(" and ", "+")})]


@rule(r"(?:scroll)\s+(up|down)")
def _scroll(m):
    return [("mouse", {"action": "scroll_" + m.group(1).lower()})]


@rule(r"(?:what(?:'s| is)\s+the\s+)?(?:time|date)(?:\s+is it)?(?:\s+now)?|what\s+time\s+is\s+it|what(?:'s| is)\s+(?:today|the date today)")
def _time(m):
    return [("get_time", {})]


@rule(r"(?:system|pc|computer)\s+(?:info|information|status|stats|health)|how(?:'s| is)\s+(?:my\s+)?(?:pc|computer|system)(?:\s+doing)?|(?:cpu|ram|memory|battery)\s+(?:usage|status|level)?")
def _info(m):
    return [("system_info", {})]


@rule(r"(?:what(?:'s| is)\s+the\s+|how(?:'s| is)\s+the\s+|check\s+the\s+)?weather(?:\s+(?:like\s+)?(?:today|now|outside))?(?:\s+in\s+([a-z .'-]+?))?")
def _weather(m):
    return [("weather", {"place": m.group(1).strip()} if m.group(1) else {})]


@rule(r"(?:is it|will it|is it going to|gonna)\s+(?:be\s+)?(?:cold|hot|warm|raining|rain|snow|snowing|sunny|windy|cloudy)"
      r"(?:\s+(?:outside|out|today|tonight|tomorrow|later))*")
def _weather2(m):
    return [("weather", {})]


@rule(r"(?:what(?:'s| is)|who(?:'s| is)|which apps? (?:is|are))\s+(?:eating|using|hogging|taking)\s+(?:up\s+)?(?:all\s+)?(?:my\s+|the\s+)?"
      r"(?:ram|memory|cpu|processor|resources)|why is my (?:pc|computer|laptop) (?:so\s+)?slow")
def _hog(m):
    return [("free_up_memory", {})]


@rule(r"(?:(?:check|scan)\s+[a-z ]{2,20}?\s+and\s+)?(?:free|clear|clean|release)\s*(?:up)?\s+(?:some\s+|the\s+|my\s+)?"
      r"(?:ram|memory)(?:\s+(?:up|please))?|(?:my\s+)?(?:ram|memory) is (?:full|high|low)|low on (?:ram|memory)")
def _freeram(m):
    return [("free_up_memory", {})]


@rule(r"(?:i live in|i'm living in|i am living in|(?:set|change|update) my (?:location|city|home)(?: to| is)?|"
      r"my (?:location|city|home town|hometown) is|my home is in)\s+([a-z][a-z .,'-]{1,60})")
def _location(m):
    return [("set_location", {"place": m.group(1)})]


@rule(r"remember\s+(?:that\s+)?(.{4,})")
def _remember(m):
    fact = m.group(1).strip().rstrip(".")
    fact = re.sub(r"^my\b", "User's", fact, flags=re.I)
    fact = re.sub(r"^i\b", "User", fact, flags=re.I)
    return [("remember", {"fact": fact[0].upper() + fact[1:]})]


@rule(r"(?:are you (?:self[- ]?aware|conscious|alive|sentient)|who are you|what are you|tell me about yourself|"
      r"how do you feel|how are you feeling|what are you thinking(?: about)?|introduce yourself|status report)")
def _introspect(m):
    return [("introspect", {})]


@rule(r"what (?:have you been|were you) (?:thinking|noticing|up to)(?: about)?|(?:read|show) (?:me )?your (?:journal|thoughts)")
def _journal(m):
    return [("read_journal", {})]


@rule(r"what do you (?:remember|know) about me|show (?:me )?(?:your )?memor(?:y|ies)")
def _memories(m):
    return [("memories", {})]


@rule(r"(?:what(?:'s| is)\s+|calculate\s+|compute\s+)?([\d.,\s+\-*/x×÷^()%]+(?:\s*(?:percent of|% of)\s*[\d.,]+)?)\s*(?:=|equals)?\s*\??")
def _calc(m):
    expr = m.group(1).strip()
    if not re.search(r"\d\s*[+\-*/x×÷^%]\s*\d|% of|percent of", expr):
        return None
    return [("calculate", {"expression": expr.replace("x", "*")})]


@rule(r"lock(?:\s+(?:the\s+)?(?:pc|computer|screen))?")
def _lock(m):
    return [("power", {"action": "lock"})]


@rule(r"(shut\s*down|restart|reboot|sleep|log\s*off|sign\s*out)(?:\s+(?:the\s+)?(?:pc|computer|system))?")
def _power(m):
    w = m.group(1).lower().replace(" ", "")
    a = {"shutdown": "shutdown", "restart": "restart", "reboot": "restart", "sleep": "sleep",
         "logoff": "logoff", "signout": "logoff"}[w]
    return [("power", {"action": a})]


@rule(r"cancel\s+(?:the\s+)?(?:shutdown|restart)")
def _cancel(m):
    return [("power", {"action": "cancel"})]


@rule(r"(?:set\s+(?:a\s+)?)?(?:timer|reminder)\s+(?:for\s+)?" + NUM + r"\s*(second|minute|hour)s?(?:\s+(?:to|for|that)\s+(.+))?")
def _timer(m):
    n = _num(m.group(1))
    if n is None:
        return None
    unit = m.group(2).lower()
    mins = n / 60 if unit == "second" else n * 60 if unit == "hour" else n
    return [("set_timer", {"minutes": mins, "message": m.group(3) or "Your timer is done"})]


@rule(r"remind\s+me\s+(?:to\s+)?(.+?)\s+in\s+" + NUM + r"\s*(second|minute|hour)s?")
def _remind(m):
    n = _num(m.group(2))
    if n is None:
        return None
    unit = m.group(3).lower()
    mins = n / 60 if unit == "second" else n * 60 if unit == "hour" else n
    return [("set_timer", {"minutes": mins, "message": m.group(1)})]


@rule(r"remind\s+me\s+in\s+" + NUM + r"\s*(second|minute|hour)s?\s+(?:to|that|about)\s+(.+)")
def _remind_in(m):
    n = _num(m.group(1))
    if n is None:
        return None
    unit = m.group(2).lower()
    mins = n / 60 if unit == "second" else n * 60 if unit == "hour" else n
    return [("set_timer", {"minutes": mins, "message": m.group(3)})]


@rule(r"(?:delete|remove|trash)\s+(?:the\s+)?(?:file\s+|folder\s+)?\"([^\"]+)\"")
def _delete(m):
    return [("delete_path", {"path": m.group(1)})]


@rule(r"(?:end|kill|terminate)\s+process\s+(\d+)")
def _endpid(m):
    return [("kill_process", {"name": m.group(1)})]


@rule(r"empty\s+(?:the\s+)?recycle\s*bin")
def _bin(m):
    return [("empty_recycle_bin", {})]


@rule(r"(?:clean|clear)\s+(?:the\s+)?temp(?:orary)?(?:\s+files)?")
def _temp(m):
    return [("empty_temp", {})]


def parse(text):
    t = text.strip()
    if not t or len(t) > 160:
        return None
    # apostrophes are often missing in voice/quick typing: "whats" -> "what's"
    t = re.sub(r"\b(what|how|where|who|it|that)s\b", r"\1's", t, flags=re.I)
    t = re.sub(r"\b(what|how|where|who)re\b", r"\1 are", t, flags=re.I)
    # "X and Y" -> run both if both parse
    if " and then " in t or (" and " in t and not t.lower().startswith(("type", "search", "google"))):
        parts = re.split(r"\s+and(?:\s+then)?\s+", t)
        if len(parts) > 1:
            out = []
            for p in parts:
                r = parse(p)
                if not r:
                    out = None
                    break
                out += r
            if out:
                return out
    for rx, fn in RULES:
        m = rx.match(t)
        if m:
            r = fn(m)
            if r:
                return r
    return None
