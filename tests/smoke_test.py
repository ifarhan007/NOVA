"""Quick self-check: parser, tools, devices. Run: .venv\\Scripts\\python.exe tests\\smoke_test.py"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import actions, intents  # noqa: E402

tests = ["open chrome", "volume 40", "set volume to fifty percent", "turn the volume up", "mute",
         "open youtube.com", "search python tutorials", "play lofi on youtube", "what time is it",
         "take a screenshot", "shut down the computer", "close notepad", "open notepad and volume 30",
         "set a timer for 5 minutes", "remind me to drink water in 10 minutes", "open downloads",
         "open bluetooth settings", "system status", "lock the pc", 'delete "C:\\x\\y.txt"',
         "tell me a joke", "minimize this window", "switch to chrome", "how are you"]
for t in tests:
    print(f"{t!r:45} -> {intents.parse(t)}")
print(len(actions.TOOLS), "tools;", len(actions.scan_apps()), "apps found")
print(actions.get_volume(), actions.get_time())
print(actions.system_info())
print("brightness:", actions.get_brightness())
print("windows:", [w["title"][:30] for w in actions.list_windows()][:6])

if "--brain" in sys.argv:
    from nova.brain import create_engine
    t0 = time.time()
    e = create_engine()
    e.warmup()
    print(f"engine {e.name} {e.label} on {e.device} loaded in {time.time() - t0:.1f}s")
    for q in ["Who are you? One sentence.", "Please open the calculator app for me."]:
        t0 = time.time()
        text, calls = e.turn(q, "user", lambda d: None)
        print(f"Q: {q}\n  text={text!r}\n  calls={calls}\n  {time.time() - t0:.1f}s")
        if calls:
            text, calls = e.turn("open_app: (test mode, not actually run) Opening calculator.", "tool", lambda d: None)
            print(f"  after tool: {text!r} {calls}")
