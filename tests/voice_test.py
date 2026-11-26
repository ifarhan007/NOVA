"""Voice pipeline test without a human: Windows TTS -> wav -> Vosk -> wake-word parsing.
Also checks that text-to-speech works from a background thread (as NOVA uses it)."""
import glob
import json
import os
import sys
import tempfile
import threading
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova.config import MODELS_DIR  # noqa: E402

PHRASES = ["nova open notepad", "nova what time is it", "nova set volume to forty", "nova", "turn the volume up"]


def synth(text, path):
    import comtypes.client
    comtypes.CoInitialize()
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    stream = comtypes.client.CreateObject("SAPI.SpFileStream")
    fmt = comtypes.client.CreateObject("SAPI.SpAudioFormat")
    fmt.Type = 18  # SAFT16kHz16BitMono
    stream.Format = fmt
    stream.Open(path, 3)
    voice.AudioOutputStream = stream
    voice.Speak(text)
    stream.Close()


def recognise(path, model):
    from vosk import KaldiRecognizer
    wf = wave.open(path, "rb")
    rec = KaldiRecognizer(model, wf.getframerate())
    while True:
        data = wf.readframes(4000)
        if not data:
            break
        rec.AcceptWaveform(data)
    return json.loads(rec.FinalResult()).get("text", "")


from vosk import Model, SetLogLevel  # noqa: E402
SetLogLevel(-1)
model = Model(glob.glob(os.path.join(MODELS_DIR, "vosk-model*"))[0])

from nova.voice import Listener  # noqa: E402
strip = Listener._strip_wake
dummy = type("L", (), {"_wake_words": lambda self: Listener.WAKE_ALIASES["nova"]})()

for p in PHRASES:
    f = os.path.join(tempfile.gettempdir(), "nova_test.wav")
    synth(p, f)
    heard = recognise(f, model)
    print(f"said {p!r:28} heard {heard!r:28} wake/cmd -> {strip(dummy, heard)}")

# TTS from a background thread, like NOVA's Speaker
from nova.voice import Speaker  # noqa: E402
from nova.config import settings  # noqa: E402
settings.data["voice_reply"] = True
states = []
s = Speaker(lambda on: states.append(on))
time.sleep(2)
s.say("Voice test.")
time.sleep(4)
print("voices:", [v["name"] for v in s.voices])
print("speaker state changes:", states, "(expect [True, False])")
