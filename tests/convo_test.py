"""Replays the buggy conversation with a scripted brain and checks what the user sees and hears."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import actions, intents  # noqa: E402
from nova.core import Assistant  # noqa: E402

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}: {got!r}" + ("" if ok else f"  (wanted {want!r})"))


class ScriptedEngine:
    """First reply: an empty promise (no tool). After the nudge: a real tool call. Then a final answer."""
    def __init__(self, script):
        self.script, self.seen = list(script), []

    def turn(self, content, role, on_delta, on_think=None, deep=False):
        self.seen.append((role, content[:300]))
        text, calls = self.script.pop(0)
        for w in text.split(" "):
            on_delta(w + " ")
        return text, calls


class Spk:
    speaking = False

    def __init__(self):
        self.said = []

    def say(self, t):
        self.said.append(t)

    def stop(self):
        pass


class Mind:
    def note(self, *a):
        pass


def make(script):
    a = Assistant.__new__(Assistant)  # no mic/threads: just the conversation logic
    a.events, a.speaker, a.mind, a.engine = [], Spk(), Mind(), ScriptedEngine(script)
    a.emit = lambda k, d=None: a.events.append((k, d or {}))
    a.pending, a.busy, a.engine_status = None, False, "ready"
    return a


promise = "I'll check my own state and help free up some RAM. Could you tell me what apps are running?"
a = make([(promise, []), ("", [("free_up_memory", {})]), ("Claude is using the most memory. Want me to close it?", [])])
a._think("check yourself and free up the ram")
bubbles = [d for k, d in a.events if k == "assistant_end"]
shown = [d["text"] for d in bubbles if not d.get("drop") and d["text"]]
check("only one answer shown", shown, ["Claude is using the most memory. Want me to close it?"])
check("empty promise not spoken", any("check my own state" in s for s in a.speaker.said), False)
check("final answer spoken", " ".join(a.speaker.said), "Claude is using the most memory. Want me to close it?")
check("tool really ran", [d["name"] for k, d in a.events if k == "action" and d["status"] == "done"], ["free_up_memory"])

b = make([("The sky is blue because of Rayleigh scattering. Blue light scatters more.", [])])
b._think("why is the sky blue")
check("normal answers still stream-spoken", b.speaker.said,
      ["The sky is blue because of Rayleigh scattering.", "Blue light scatters more."])

# instant path for the exact phrases from the conversation (typo included)
for t in ["check youself and free up the ram", "free up the ram", "free up some memory", "my ram is full",
          "what's using my memory"]:
    r = intents.parse(t)
    check(f"fast path {t!r}", r[0][0] if r else None, "free_up_memory")

# screen questions: the screen is read first and the AI answers from the real text
real_read = actions.TOOLS["read_screen"]["fn"]
actions.TOOLS["read_screen"]["fn"] = lambda what="window": "Text visible in Setup: Error 0x80070005: Access is denied."
c = make([("It says access is denied, error 0x80070005.", [])])
c.pending = None
c.engine_status = "ready"
c._handle = Assistant._handle.__get__(c)
c.last_interaction = 0
c._handle("what does the error on my screen say?", "text")
actions.TOOLS["read_screen"]["fn"] = real_read
check("screen read before answering", [d["name"] for k, d in c.events if k == "action" and d["status"] == "done"], ["read_screen"])
check("AI got the real screen text", "0x80070005" in c.engine.seen[0][1] or "0x80070005" in str(c.engine.seen), True)

out = actions.free_up_memory()
print("  free_up_memory ->", out)
check("never blames its own brain", "llama-server" in out.split("Biggest apps:")[1].split(".")[0], False)
check("reports its own usage", "I'm using" in out, True)
print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
