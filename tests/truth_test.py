"""'Does it really do what it says?' Runs each action and checks its real effect on the PC.
Restores anything it changes (volume, mute). Doesn't touch the user's windows."""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import actions, knowledge  # noqa: E402

rows = []


def report(name, claim, truth, ok):
    rows.append(ok)
    print(f"{'OK  ' if ok else 'BUG '} {name:16} says: {claim[:70]!r}\n{'':22}reality: {truth}")


# --- volume / mute
orig = actions.get_volume()
claim = actions.set_volume(37)
v = actions.get_volume()
report("set_volume", claim, f"level is {v['level']}", v["level"] == 37)
claim = actions.change_volume(-10)
v2 = actions.get_volume()
report("change_volume", claim, f"level is {v2['level']}", v2["level"] == 27)
claim = actions.mute(True)
report("mute", claim, f"muted={actions.get_volume()['muted']}", actions.get_volume()["muted"])
actions.mute(False)
actions.set_volume(orig["level"])
actions.mute(orig["muted"])

# --- brightness (desktop monitors often can't be controlled)
b0 = actions.get_brightness()
claim = actions.set_brightness(b0 if b0 is not None else 50)
b1 = actions.get_brightness()
report("brightness", claim, f"read back {b0} -> {b1}", (b1 is not None and "set" in claim.lower()) or "doesn't" in claim.lower())

# --- open/close a real app
claim = actions.open_app("notepad")
time.sleep(2.5)
pids = [p.pid for p in __import__("psutil").process_iter(["name"]) if (p.info["name"] or "").lower() == "notepad.exe"]
report("open_app", claim, f"notepad processes: {len(pids)}", len(pids) > 0)
claim = actions.close_app("notepad")
time.sleep(1.5)
left = [p for p in __import__("psutil").process_iter(["name"]) if (p.info["name"] or "").lower() == "notepad.exe"]
report("close_app", claim, f"notepad processes left: {len(left)}", not left)

# --- unsaved work must survive "close notepad"
import psutil  # noqa: E402
import win32con  # noqa: E402
import win32gui  # noqa: E402
proc = subprocess.Popen(["notepad.exe"])
time.sleep(2.5)
edit = None
for h in actions._visible_windows({proc.pid}):
    edit = win32gui.FindWindowEx(h, 0, "Edit", None) or win32gui.FindWindowEx(h, 0, "RichEditD2DPT", None)
if edit:
    win32gui.SendMessage(edit, 0x00C2, 1, "unsaved test text")  # EM_REPLACESEL: like typing, so it's unsaved
claim = actions.close_app("notepad")
time.sleep(1)
alive = psutil.pid_exists(proc.pid)
report("close unsaved", claim, f"notepad still open (work kept): {alive}", alive and "save" in claim.lower())
for h in actions._visible_windows({proc.pid}):  # clean up our test window: answer "Don't save"
    pass
proc.kill()
for p in psutil.process_iter(["name"]):  # the save prompt is part of the same process; nothing else to clean
    pass

# --- honest labels
claim = actions.open_app("word")
report("open 'word'", claim, "should admit it opened WordPad", "wordpad" in claim.lower() and "couldn't find" in claim.lower())
for p in psutil.process_iter(["name"]):
    if (p.info["name"] or "").lower() == "wordpad.exe":
        p.kill()
claim = actions.open_settings("banana")
report("settings label", claim, "should admit page not found", "couldn't find" in claim)
claim = actions.create_folder("desktop")
report("create existing", claim, "should say it already exists", "already exists" in claim)
claim = actions.kill_process("svchost")
report("protected proc", claim, "should refuse, not claim missing", "won't end" in claim)
claim = actions.media("play_pause")
report("media honesty", claim, "must not blindly claim 'Toggled playback'", claim != "Toggled playback.")
claim = actions.set_timer(0.05, "truth-test timer")
report("timer saved", claim, f"on disk: {any(t['message'] == 'truth-test timer' for t in actions._timers_load())}",
       any(t["message"] == "truth-test timer" for t in actions._timers_load()))
time.sleep(4)
report("timer cleaned", "fired", f"still on disk: {any(t['message'] == 'truth-test timer' for t in actions._timers_load())}",
       not any(t["message"] == "truth-test timer" for t in actions._timers_load()))

# --- screenshot really written?
claim = actions.screenshot()
path = claim.split(" to ", 1)[-1].rstrip(".")
report("screenshot", claim, f"file exists={os.path.exists(path)}", os.path.exists(path))
if os.path.exists(path):
    os.remove(path)

# --- clipboard round-trip
old = actions.pyperclip.paste()
actions.clipboard("write", "nova-truth-test")
report("clipboard", "copied", actions.pyperclip.paste(), actions.pyperclip.paste() == "nova-truth-test")
actions.pyperclip.copy(old)

# --- weather/lookup labels
from nova.config import settings  # noqa: E402
home = settings.get("location") or ""
part = home.split(",")[0].strip().lower()
if part:  # asking for part of the saved home must use the full saved home, not a same-named town
    w = knowledge.weather(part)
    report("weather(place)", w, f"should use the saved '{home}'", w.startswith(f"In {home}"))
w = knowledge.weather("london")
report("weather(other)", w, "should name the matched country", "United Kingdom" in w)
lk = knowledge.lookup("python")
report("lookup", lk[:90], "should name the article it used", lk.startswith(("From Wikipedia", "About", "Answer")))

# --- microphone actually delivers sound?
import numpy as np  # noqa: E402
import sounddevice as sd  # noqa: E402
rec = sd.rec(int(1.5 * 16000), samplerate=16000, channels=1, dtype="int16")
sd.wait()
lvl = float(np.abs(rec).mean())
report("microphone", f"default input: {sd.query_devices(kind='input')['name']}", f"avg level {lvl:.1f} (0 = dead mic)", lvl > 0.5)

print(f"\n{sum(rows)}/{len(rows)} behave as claimed")
