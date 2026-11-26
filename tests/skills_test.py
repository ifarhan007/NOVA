"""Checks for learned commands and routines (uses a temporary skills file)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import knowledge  # noqa: E402,F401  (registers the weather/lookup tools)
from nova import skills  # noqa: E402

tmp = tempfile.mkdtemp()
skills.SKILLS_FILE = os.path.join(tmp, "skills.json")
skills.BACKUP_DIR = os.path.join(tmp, "backups")
os.makedirs(skills.BACKUP_DIR)
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}: {got!r}" + ("" if ok else f"  (wanted {want!r})"))


t = skills.parse_teach("when I say gaming mode, close chrome and discord, set volume to 60 and open steam")
check("teach parsed", t[0][0], "learn_command")
print("  ", skills.learn_command(**t[0][1]))
steps = skills.load()["commands"][0]["steps"]
check("steps", [c[0] for s in steps for c in (s["calls"] or [["AI", {}]])],
      ["close_app", "close_app", "set_volume", "open_app"])
check("trigger match", skills.match("gaming mode")["trigger"], "gaming mode")
check("match with filler", bool(skills.match("activate gaming mode please")), True)
check("voice slip match", bool(skills.match("gameing mode")), True)
check("no false match", skills.match("open chrome"), None)

s = skills.parse_teach("every morning at 9 tell me the weather")
check("schedule parsed", s[0], ("schedule_task", {"time": "09:00", "days": "daily", "actions": "tell me the weather"}))
print("  ", skills.schedule_task(**s[0][1]))
check("schedule step = weather", skills.load()["schedules"][0]["steps"][0]["calls"][0][0], "weather")
s2 = skills.parse_teach("every weekday at 6 pm remind me to stretch and drink water")
check("weekday 6pm", (s2[0][1]["time"], s2[0][1]["days"]), ("18:00", "weekdays"))
skills.schedule_task(**s2[0][1])
check("reminder kept whole", skills.load()["schedules"][1]["steps"][0]["calls"][0],
      ["say_text", {"text": "Reminder: stretch and drink water"}])
check("evening default 7pm", skills.parse_teach("every evening, say good evening")[0][1]["time"], "19:00")
check("risky schedule refused", skills.schedule_task("23:00", "shut down the pc").startswith("I won't"), True)
check("ai step for unknown", skills.parse_steps("write a haiku about rain")[0]["calls"], None)

skills.forget_command("gaming mode")
check("forgotten", skills.match("gaming mode"), None)
print("  ", skills.undo_skill_change())
check("undo restores", bool(skills.match("gaming mode")), True)
check("list", skills.list_skills().startswith("I know"), True)
print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
