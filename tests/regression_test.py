"""Checks for the bugs fixed in the review. Run: .venv\\Scripts\\python.exe tests\\regression_test.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import actions, intents  # noqa: E402
from nova.voice import Listener  # noqa: E402

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}: {got!r}" + ("" if ok else f"  (wanted {want!r})"))


# number parsing
for s, want in [("forty", 40), ("forty five", 45), ("one hundred", 100), ("a hundred", 100), ("two forty", 40),
                ("seventy-five", 75), ("50", 50), ("two", 2), ("fifteen", 15), ("banana", None), ("2.5", 2.5)]:
    check(f"_num({s!r})", intents._num(s), want)

# voice mishearings -> commands
for heard, want in [("said volume two forty", [("set_volume", {"level": 40})]),
                    ("set volume to one hundred", [("set_volume", {"level": 100})]),
                    ("sat brightness to fifty", [("set_brightness", {"level": 50})])]:
    check(f"voice {heard!r}", intents.parse(intents.fix_voice(heard)), want)

# wake word only at the start of a sentence
L = type("L", (), {"_wake_words": lambda self: Listener.WAKE_ALIASES["nova"], "LEAD_INS": Listener.LEAD_INS})()
for heard, want in [("nova open notepad", (True, "open notepad")), ("hey nova what time is it", (True, "what time is it")),
                    ("i watched a show about nova yesterday", (False, "i watched a show about nova yesterday"))]:
    check(f"wake {heard!r}", Listener._strip_wake(L, heard), want)

# fast-path should not grab things that aren't apps/windows
check("'open a new tab' -> AI", intents.parse("open a new tab"), None)
check("'switch to dark mode' -> AI", intents.parse("switch to dark mode"), None)
check("'go to sleep' -> sleep", intents.parse("go to sleep"), [("power", {"action": "sleep"})])
check("'open notepad' still fast", intents.parse("open notepad"), [("open_app", {"name": "notepad"})])

# protected paths and processes
home = os.path.expanduser("~")
for p, want in [(r"C:\Windows\System32", True), (r"C:\Program Files\Foo", True), ("C:\\", True), (home, True),
                (os.path.join(home, "Desktop"), True), (r"D:\NOVA\nova", True),
                (os.path.join(home, "Desktop", "old.txt"), False), (r"D:\Games\junk", False)]:
    check(f"sensitive {p}", actions._is_sensitive(p), want)
check("delete C:\\Windows refused", actions.delete_path(r"C:\Windows").startswith("I won't"), True)
for n, want in [("svchost.exe", True), ("System", True), ("ollama", True), ("chrome.exe", False)]:
    check(f"protected {n}", actions._is_protected(n), want)

# argument coercion from sloppy model output
seen = {}
actions.TOOLS["_probe"] = {"name": "_probe", "description": "", "risky": False, "required": ["level"],
                           "params": {"level": {"type": "integer"}, "on": {"type": "boolean"}},
                           "fn": lambda level, on=None: seen.update(level=level, on=on) or "ok"}
actions.run_tool("_probe", {"level": "40%", "on": "false"})
check("coerce '40%'/'false'", seen, {"level": 40, "on": False})
actions.run_tool("_probe", {"value": 7})
check("remap wrong arg name", seen["level"], 7)
del actions.TOOLS["_probe"]
got = {}
real = actions.TOOLS["open_app"]["fn"]
actions.TOOLS["open_app"]["fn"] = lambda name: got.update(name=name) or "ok"
actions.run_tool("open_app", {"chrome": "notepad.exe", "text": "hello from nova"})
actions.TOOLS["open_app"]["fn"] = real
check("open_app(chrome='notepad.exe', text=...)", got, {"name": "notepad"})

# --- smarter-brain features ---
from nova import brain, knowledge  # noqa: E402
from nova.core import PROMISE_RX  # noqa: E402
check("written call parsed", brain.parse_tool_calls('Call calculate(expression="0.185*2460"), then say it'),
      [("calculate", {"expression": "0.185*2460"})])
check("written call, no args", brain.parse_tool_calls("call weather() to check"), [("weather", {})])
check("plain text is not a call", brain.parse_tool_calls("I will open it for you"), [])
check("placeholder path fixed", actions._expand(r"C:\Users\YourUsername\Desktop\Projects"),
      os.path.join(home, "Desktop", "Projects"))
check("calculate % of", knowledge.calculate("18.5% of 2460"), "18.5% of 2460 = 455.1")
check("calculate rejects code", knowledge.calculate("__import__('os')").startswith("I couldn't"), True)
for t, want in [("is it cold outside", "weather"), ("whats eating my ram", "free_up_memory"),
                ("why is my pc so slow", "free_up_memory"), ("whats the weather", "weather"),
                ("what is 25 * 4", "calculate"), ("remember that my birthday is may 5", "remember")]:
    r = intents.parse(t)
    check(f"fast path {t!r}", r[0][0] if r else None, want)
check("promise detected", bool(PROMISE_RX.search("Let me check the weather for you.")), True)
check("no false promise", bool(PROMISE_RX.search("I'm doing great, thanks for asking!")), False)
check("deep thought for 'why'", brain.wants_deep_thought("explain why the sky is blue"), True)
check("no deep thought for commands", brain.wants_deep_thought("open chrome"), False)

# --- truthfulness fixes ---
check("End button targets one PID", intents.parse("end process 1234"), [("kill_process", {"name": "1234"})])
check("'I'm from the future' is not a location", intents.parse("i'm from the future"), None)
check("'I live in X' sets location", intents.parse("I live in Gulshan, Dhaka"),
      [("set_location", {"place": "Gulshan, Dhaka"})])
check("PID label in confirmation", actions._proc_label(os.getpid()).endswith(f"(PID {os.getpid()})"), True)

check("window message wording", "Focusd" in "Switched to X.", False)

# --- new abilities: instant routing (the 1.7B model alone gets these wrong; see tests/brain_bench.py)
from nova import vision  # noqa: E402
for t, want in [("Could you launch spotify for me", ("open_app", {"name": "spotify"})),
                ("I need it a bit quieter in here", ("change_volume", {"delta": -10})),
                ("it's too loud", ("change_volume", {"delta": -10})),
                ("is it cold outside right now?", ("weather", {})),
                ("where is my resume file?", ("search_files", {"name": "resume", "kind": "any", "days": 0})),
                ("find the photos I took this week", ("search_files", {"name": "", "kind": "image", "days": 7}))]:
    r = intents.parse(t)
    check(f"instant {t!r}", r[0] if r else None, want)
check("percent with comma", knowledge.calculate("18.5 percent of 2,460"), "18.5 percent of 2,460 = 455.1")
for t, want in [("what does the error on my screen say?", True), ("read this", True), ("summarize this page", True),
                ("take a screenshot", False), ("set screen brightness to 50", False)]:
    check(f"screen-first {t!r}", bool(vision.SCREEN_RX.search(t.lower())), want)
print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
