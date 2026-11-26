"""Time each part of NOVA's startup (without opening the window)."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
t0 = time.time()


def mark(label):
    print(f"{time.time() - t0:6.2f}s  {label}", flush=True)


import webview  # noqa: E402,F401
mark("import webview")
from nova import actions  # noqa: E402
mark("import actions")
from nova import knowledge, intents  # noqa: E402,F401
mark("import knowledge/intents")
from nova import skills, mind  # noqa: E402,F401
mark("import skills/mind")
from nova.core import Assistant  # noqa: E402
mark("import core")
a = Assistant()
mark("Assistant() created")
actions.list_apps()
mark("list_apps")
