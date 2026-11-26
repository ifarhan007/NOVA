"""Compares Vosk and Whisper on spoken commands (spoken by the Piper voice, so it runs without a
person). Prints accuracy and speed. Run: .venv\\Scripts\\python.exe tests\\hearing_test.py"""
import glob
import json
import os
import re
import sys
import time

import numpy as np
import psutil

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova.config import MODELS_DIR  # noqa: E402
from nova.voice import Transcriber, neural_voices  # noqa: E402

PHRASES = ["set volume to forty", "open spotify", "what's the weather in Dhaka",
           "remind me in ten minutes to check the oven", "close chrome", "how tall is mount everest",
           "take a screenshot", "free up the ram"]


def norm(t):
    return re.sub(r"[^a-z0-9 ]", "", t.lower().replace("'", "")).split()


def to16k(a, rate):
    x = np.interp(np.arange(0, len(a), rate / 16000), np.arange(len(a)), a.astype(np.float32))
    return x.astype(np.int16)


from piper import PiperVoice  # noqa: E402
voices = neural_voices()
pv = PiperVoice.load(voices[-1]["path"])  # the American voice, different from NOVA's default
clips = []
for p in PHRASES:
    chunks = list(pv.synthesize(p))
    a = np.concatenate([c.audio_int16_array for c in chunks])
    clips.append(to16k(a, chunks[0].sample_rate))

from vosk import KaldiRecognizer, Model, SetLogLevel  # noqa: E402
SetLogLevel(-1)
vm = Model([d for d in glob.glob(os.path.join(MODELS_DIR, "vosk-model*")) if os.path.isdir(d)][0])


def vosk(a):
    r = KaldiRecognizer(vm, 16000)
    r.AcceptWaveform(a.tobytes())
    return json.loads(r.FinalResult()).get("text", "")


engines = {"vosk": vosk}
for size in ["tiny.en", "base.en"]:
    t = Transcriber(size)
    m0 = psutil.Process().memory_info().rss
    t.load()
    print(f"whisper {size} loaded, +{(psutil.Process().memory_info().rss - m0) // 2**20} MB")
    engines["whisper " + size] = t.transcribe

for name, fn in engines.items():
    right, times = 0, []
    for p, a in zip(PHRASES, clips):
        t0 = time.time()
        got = fn(a)
        times.append(time.time() - t0)
        ok = norm(got) == norm(p) or " ".join(norm(got)) == " ".join(norm(p)).replace("forty", "40").replace("ten", "10")
        right += ok
        if not ok:
            print(f"   {name}: {p!r} -> {got!r}")
    print(f"{name:16} {right}/{len(PHRASES)} exactly right, {sum(times) / len(times):.2f}s per command")
