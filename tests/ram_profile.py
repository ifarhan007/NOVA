"""How much memory each part of NOVA's Python side costs. Run: .venv\\Scripts\\python.exe tests\\ram_profile.py"""
import os
import sys
import time

import psutil

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
P = psutil.Process()
last = [0]


def step(label):
    m = P.memory_info()
    pr = getattr(m, "private", m.rss)
    print(f"{label:34} private {pr / 2**20:6.0f} MB  (+{(pr - last[0]) / 2**20:5.0f})   working set {m.rss / 2**20:5.0f} MB")
    last[0] = pr


step("python start")
import numpy  # noqa: E402,F401
step("numpy")
import webview  # noqa: E402,F401
step("pywebview")
from nova import actions  # noqa: E402,F401
step("nova.actions (pyautogui, pycaw...)")
from nova import knowledge, skills, mind, intents  # noqa: E402,F401
step("knowledge/skills/mind/intents")
from nova import brain  # noqa: E402,F401
step("brain")
from nova import voice  # noqa: E402
step("voice module")
import sounddevice  # noqa: E402,F401
step("sounddevice")
import glob  # noqa: E402
from vosk import Model  # noqa: E402
vm = Model([d for d in glob.glob(os.path.join("models", "vosk-model*")) if os.path.isdir(d)][0])
step("vosk model")
t = voice.Transcriber("base.en")
t.load()
step("whisper base.en")
import numpy as np  # noqa: E402
t0 = time.time()
t.transcribe(np.zeros(16000 * 3, dtype=np.int16))
step(f"whisper first use ({time.time() - t0:.1f}s)")
from piper import PiperVoice  # noqa: E402
v = voice.neural_voices()[0]
t0 = time.time()
pv = voice.Speaker._load_voice(v["path"])
step(f"piper load ({time.time() - t0:.1f}s)")
list(pv.synthesize("Hello there, this is a test."))
step("piper first sentence")
from nova import icons  # noqa: E402,F401
step("icons")
