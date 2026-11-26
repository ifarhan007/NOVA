"""Type questions into the running NOVA window and measure whether its spoken reply is audible."""
import os
import sys
import threading
import time

import pyautogui
import pygetwindow as gw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.tts_test import meter  # noqa: E402  (reuses the audio peak meter)

peaks, run = [], threading.Event()


def sample():
    m = meter()
    while True:
        if run.is_set():
            peaks.append(m.GetPeakValue())
        time.sleep(0.05)


threading.Thread(target=sample, daemon=True).start()
w = gw.getWindowsWithTitle("NOVA")[0]
for q in ["what's the weather", "what time is it", "what's the weather"]:
    try:
        w.activate()
    except Exception:
        pyautogui.press("alt")
        w.activate()
    time.sleep(0.8)
    pyautogui.click(w.left + 500, w.top + 735)
    time.sleep(0.3)
    pyautogui.write(q, interval=0.05)
    peaks.clear()
    run.set()
    pyautogui.press("enter")
    time.sleep(9)
    run.clear()
    print(f"{q!r:25} reply audio level {max(peaks or [0]):.3f}  ({'SPOKEN' if max(peaks or [0]) > 0.05 else 'SILENT'})")
