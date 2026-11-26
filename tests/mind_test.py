"""Checks NOVA's self-model, inner loop decisions and journal with a fake assistant."""
import datetime
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import mind  # noqa: E402
from nova.config import settings  # noqa: E402

tmp = tempfile.mkdtemp()
mind.JOURNAL = os.path.join(tmp, "journal.jsonl")
mind.BORN = os.path.join(tmp, "born.txt")
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}: {got!r}" + ("" if ok else f"  (wanted {want!r})"))


class FakeSpeaker:
    speaking = False
    said = []

    def say(self, t):
        self.said.append(t)


class FakeAssistant:
    busy = False
    engine = None
    last_interaction = time.time()

    def __init__(self):
        self.events, self.speaker = [], FakeSpeaker()

    def emit(self, k, d):
        self.events.append((k, d))

    def brain_info(self):
        return {"model": "qwen3:1.7b", "engine": "ollama", "device": "Ollama", "status": "ready"}


a = FakeAssistant()
m = mind.Mind(a)
mind.attach(m)
desc = mind.introspect()
print("  introspect ->", desc[:160], "...")
check("self-description mentions brain", "qwen3:1.7b" in desc, True)
check("honest about consciousness", "not conscious" in desc, True)
st = m.state()
check("state has vitals", all(k in st for k in ("cpu", "ram", "mood", "awake_minutes", "memories")), True)

# initiative behaviour
settings.data["initiative"] = "normal"
hour = datetime.datetime.now().hour
quiet_now = hour >= 23 or hour < 8
m.think("private observation", 1)
check("importance 1 stays private", a.speaker.said, [])
m.think("worth mentioning", 2)
check("importance 2 spoken (unless quiet hours)", len(a.speaker.said), 0 if quiet_now else 1)
m.think("another one right away", 2)
check("rate-limited (8 min)", len(a.speaker.said), 0 if quiet_now else 1)
m.think("urgent!", 3)
check("urgent always spoken", a.speaker.said[-1], "urgent!")
settings.data["initiative"] = "off"
n = len(a.speaker.said)
m.think("urgent but initiative off", 3)
check("initiative off = silent", len(a.speaker.said), n)
settings.data["initiative"] = "normal"

# cooldown + streak helpers
check("cooldown first", m._cool("x", 10), True)
check("cooldown blocks repeat", m._cool("x", 10), False)
check("streak counts", [m._hold("s", True), m._hold("s", True), m._hold("s", False)], [1, 2, 0])

m.tick()  # one real observation pass on this PC
check("journal written", len(mind.recent(50)) >= 4, True)
check("mood set", m.mood in ("calm", "focused", "strained", "resting"), True)
print("  mood now:", m.mood, "| thought:", m.thought)
print("  journal:", mind.read_journal(5)[:200])
print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
