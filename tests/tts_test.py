"""Does NOVA's speaker actually produce sound? Measures the real output level via the
Windows audio peak meter while speaking. Works under pythonw (writes results to a file)."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def meter():
    import comtypes
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
    from ctypes import POINTER, cast
    comtypes.CoInitialize()
    dev = AudioUtilities.GetSpeakers()
    raw = getattr(dev, "_dev", dev)
    iface = raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
    return cast(iface, POINTER(IAudioMeterInformation))


if __name__ == "__main__":
    OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tts_result.txt")
    sys.stdout = sys.stderr = open(OUT, "w", encoding="utf-8", buffering=1)
    peaks = []
    stop = threading.Event()


    def sample():
        m = meter()
        while not stop.is_set():
            peaks.append(m.GetPeakValue())
            time.sleep(0.05)


    from nova.config import settings  # noqa: E402
    from nova.voice import Speaker  # noqa: E402

    settings.data["voice_reply"] = True
    states = []
    spk = Speaker(lambda on: states.append((round(time.time() % 100, 1), on)))
    time.sleep(2)
    threading.Thread(target=sample, daemon=True).start()

    for i, label in enumerate(["first", "after stop()", "third"]):
        if i == 1:
            spk.stop()           # NOVA calls this at the start of every request
        peaks.clear()
        spk.say(f"Testing speech, {label} sentence.")
        time.sleep(6)
        print(f"{label:14} max output level {max(peaks or [0]):.3f}  (0 = silence)")
    # interrupting a long sentence must cut the audio off quickly
    spk.say("This is a deliberately long sentence that keeps going and going so that we can test whether "
            "stopping it in the middle really silences the speakers straight away.")
    time.sleep(5)
    spk.stop()
    time.sleep(0.4)
    peaks.clear()
    time.sleep(1.5)
    print(f"{'after interrupt':14} max output level {max(peaks or [0]):.3f}  (should be ~0)")
    stop.set()
    print("speaking states:", states)
    print("python:", sys.executable)
