"""Feeds spoken audio (made with the Piper voice) through NOVA's real Listener loop, in place of
the microphone, and checks the commands it hands to NOVA. Run: .venv\\Scripts\\python.exe tests\\listener_test.py"""
import os
import sys
import time
import types

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import voice  # noqa: E402
from nova.config import settings  # noqa: E402

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}: {got!r}" + ("" if ok else f"  (wanted {want!r})"))


from piper import PiperVoice  # noqa: E402
pv = PiperVoice.load(voice.neural_voices()[-1]["path"])


def speak(text):
    ch = list(pv.synthesize(text))
    a = np.concatenate([c.audio_int16_array for c in ch]).astype(np.float32)
    a = np.interp(np.arange(0, len(a), ch[0].sample_rate / 16000), np.arange(len(a)), a).astype(np.int16)
    rng = np.random.default_rng(1)  # a little room noise
    sil = (rng.normal(0, 60, 16000)).astype(np.int16)
    return np.concatenate([sil, a + rng.normal(0, 60, len(a)).astype(np.int16), sil, sil])


# fake microphone: sounddevice.RawInputStream that plays our clips into the callback
clips = []


class FakeStream:
    def __init__(self, callback=None, **kw):
        self.cb = callback

    def start(self):
        def run():
            time.sleep(8)  # let Whisper load first
            for c in clips:
                for i in range(0, len(c), 4000):
                    self.cb(c[i:i + 4000].tobytes(), 4000, None, None)
                    time.sleep(0.01)
                time.sleep(4)
        import threading
        threading.Thread(target=run, daemon=True).start()


sys.modules["sounddevice"] = types.SimpleNamespace(RawInputStream=FakeStream)
settings.data.update(hearing="accurate", wake_word_enabled=True, wake_word="nova")

SAID = ["Nova, open Spotify.", "Nova, remind me in ten minutes to check the oven.",
        "I watched a show about a supernova yesterday.", "Hey Nova, what's the weather in Dhaka?"]
for s in SAID:
    clips.append(speak(s))

got = []
lst = voice.Listener(on_command=got.append, on_partial=lambda p: None, on_level=lambda l: None,
                     on_state=lambda s: None, is_speaking=lambda: False)
time.sleep(8 + len(clips) * 9)
print("Whisper loaded:", bool(lst.whisper))
check("commands NOVA received", got, ["open spotify", "remind me in 10 minutes to check the oven",
                                      "what's the weather in dhaka"])
print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
