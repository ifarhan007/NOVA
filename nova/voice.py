"""Offline voice.
  * Speaking: a natural neural voice (Piper, runs on the CPU) with Windows' SAPI voices as a fallback.
  * Hearing:  Vosk listens all the time for the wake word and to notice when you stop talking;
              then Whisper re-reads that recording, which is far more accurate."""
import glob
import json
import os
import queue
import re
import threading
import time

from .config import MODELS_DIR, settings


SVSF_ASYNC, SVSF_PURGE = 1, 2
PIPER_DIR = os.path.join(MODELS_DIR, "piper")
WHISPER_DIR = os.path.join(MODELS_DIR, "whisper")
# friendly names for the neural voices we ship; any other Piper voice dropped in the folder also works
VOICE_NAMES = {"en_GB-alan-medium": "Alan - British, natural (neural)",
               "en_US-amy-medium": "Amy - American, natural (neural)"}


def neural_voices():
    out = []
    for p in sorted(glob.glob(os.path.join(PIPER_DIR, "**", "*.onnx"), recursive=True)):
        if os.path.exists(p + ".json"):
            name = os.path.basename(p)[:-5]
            out.append({"id": "piper:" + name, "name": VOICE_NAMES.get(name, name + " (neural)"), "path": p})
    return out


def say_clean(text):
    """Text as it should be spoken: no markdown symbols, units read out."""
    t = re.sub(r"[*_#`>|]+", " ", text)
    t = re.sub(r"\bhttps?://\S+", "a link", t)
    t = t.replace("°C", " degrees").replace("%", " percent")
    return re.sub(r"\s+", " ", t).strip()


class Speaker:
    """Speaks on background threads. With the neural voice, the next sentence is generated
    while the current one plays, so there are no gaps; stop() cuts off instantly either way.

    (pyttsx3 was dropped long ago: only its first utterance ever made sound.)"""

    def __init__(self, on_state):
        self.q = queue.Queue()          # text waiting to be spoken
        self.audio_q = queue.Queue()    # generated neural audio waiting to play
        self.on_state = on_state
        self.speaking = False
        self.voices = neural_voices()
        self._gen = 0                   # bumped by stop(); stale audio is thrown away
        self._stop = threading.Event()
        self._piper = {}                # voice id -> loaded PiperVoice
        self._busy = 0                  # sentences queued, generating or playing
        self._lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True, name="tts").start()
        threading.Thread(target=self._player, daemon=True, name="tts-play").start()
        self._last_voice_use = 0.0
        threading.Thread(target=self._unload_idle, daemon=True, name="tts-unload").start()

    # -------------------------------------------------------------- state
    def _begin(self):
        with self._lock:
            self._busy += 1
            if not self.speaking:
                self.speaking = True
                self.on_state(True)

    def _end(self):
        with self._lock:
            self._busy = max(0, self._busy - 1)
            if self._busy == 0 and self.speaking:
                self.speaking = False
                self.on_state(False)

    def _choice(self):
        """The neural voice to use, or None for a Windows voice."""
        vid = settings.get("tts_voice") or ""
        neural = [v for v in self.voices if v["id"].startswith("piper:")]
        if vid.startswith("piper:"):
            return next((v for v in neural if v["id"] == vid), neural[0] if neural else None)
        if not vid:  # automatic: the natural voice when it's installed
            return neural[0] if neural else None
        return None

    @staticmethod
    def _sapi_rate(wpm):
        # SAPI rate is -10..10 with 0 ≈ 180-200 words per minute; ~ +/-10% per step
        return max(-10, min(10, round((int(wpm) - 185) / 12)))

    # -------------------------------------------------------------- generation
    def _neural(self, v, text, gen):
        import numpy as np
        from piper import PiperVoice, SynthesisConfig
        if v["id"] not in self._piper:
            self._piper.clear()  # keep only one voice in memory
            self._piper[v["id"]] = self._load_voice(v["path"])
        self._last_voice_use = time.time()
        pv = self._piper[v["id"]]
        cfg = SynthesisConfig(length_scale=max(0.6, min(1.6, 175 / max(80, int(settings.get("tts_rate"))))))
        for chunk in pv.synthesize(text, syn_config=cfg):
            if gen != self._gen:
                return
            self._begin()
            self.audio_q.put((gen, np.asarray(chunk.audio_int16_array, dtype=np.int16), chunk.sample_rate))

    @staticmethod
    def _load_voice(path):
        """Like PiperVoice.load, but without onnxruntime's memory arena (which keeps the largest
        buffer ever used reserved forever) and with 2 threads, leaving cores for the brain."""
        import onnxruntime
        from pathlib import Path
        from piper import PiperVoice
        from piper.config import PiperConfig
        from piper.voice import ESPEAK_DATA_DIR
        opts = onnxruntime.SessionOptions()
        opts.enable_cpu_mem_arena = False
        opts.enable_mem_pattern = False
        opts.intra_op_num_threads = 2
        with open(path + ".json", "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return PiperVoice(config=PiperConfig.from_dict(cfg),
                          session=onnxruntime.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"]),
                          espeak_data_dir=Path(ESPEAK_DATA_DIR), download_dir=Path(PIPER_DIR))

    def _unload_idle(self):
        """Free the neural voice (~150 MB) after a few quiet minutes; it reloads in about a second."""
        while True:
            time.sleep(30)
            if self._piper and not self.speaking and time.time() - self._last_voice_use > 180:
                self._piper.clear()
                import gc
                gc.collect()

    def _loop(self):
        tokens = voice = None
        try:
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()  # SAPI lives in this thread's COM apartment
            voice = comtypes.client.CreateObject("SAPI.SpVoice")
            tokens = voice.GetVoices()
            self.voices += [{"id": tokens.Item(i).Id, "name": tokens.Item(i).GetDescription() + " (Windows)"}
                            for i in range(tokens.Count)]
        except Exception as e:
            print("Windows voices unavailable:", e)
        current_voice = None
        while True:
            text = say_clean(self.q.get() or "")
            if not text:
                continue
            gen = self._gen
            v = self._choice()
            if v:
                self._begin()  # count as speaking while generating, so the mic stays muted between sentences
                try:
                    self._neural(v, text, gen)
                    continue
                except Exception as e:
                    print("Neural voice failed, using the Windows voice:", e)
                finally:
                    self._end()
            if not voice:
                continue
            self._stop.clear()
            self._wait_audio_done(gen)  # don't talk over neural audio still playing
            if gen != self._gen:
                continue
            self._begin()
            try:
                vid = settings.get("tts_voice") or ""
                if vid != current_voice:
                    for i in range(tokens.Count):
                        if tokens.Item(i).Id == vid:
                            voice.Voice = tokens.Item(i)
                    current_voice = vid
                voice.Rate = self._sapi_rate(settings.get("tts_rate"))
                voice.Volume = 100
                voice.Speak(text, SVSF_ASYNC)
                # wait until finished, checking for stop requests every 50 ms
                while not voice.WaitUntilDone(50):
                    if self._stop.is_set():
                        voice.Speak("", SVSF_ASYNC | SVSF_PURGE)  # cut off immediately
                        break
            except Exception as e:
                print("TTS error:", e)
            finally:
                self._end()

    def _wait_audio_done(self, gen):
        while self.audio_q.qsize() and gen == self._gen:
            time.sleep(0.05)

    # -------------------------------------------------------------- playback
    def _player(self):
        try:
            import sounddevice as sd
        except Exception as e:
            print("Audio output unavailable:", e)
            return
        while True:
            gen, audio, rate = self.audio_q.get()
            try:
                if gen != self._gen:
                    continue
                pad = (rate // 8)  # a short pause after each sentence sounds natural
                import numpy as np
                audio = np.concatenate([audio, np.zeros(pad, dtype=np.int16)])
                sd.play(audio, rate)
                end = time.time() + len(audio) / rate + 0.5
                while time.time() < end:
                    if gen != self._gen:
                        sd.stop()
                        break
                    st = sd.get_stream()
                    if not st.active:
                        break
                    time.sleep(0.03)
            except Exception as e:
                print("Playback error:", e)
            finally:
                self._end()

    # -------------------------------------------------------------- api
    def say(self, text):
        if text and settings.get("voice_reply"):
            self.q.put(text)

    def stop(self):
        """Drop anything queued and cut off the current sentence."""
        self._gen += 1
        for q in (self.q, self.audio_q):
            try:
                while True:
                    item = q.get_nowait()
                    if q is self.audio_q:
                        self._end()
            except queue.Empty:
                pass
            except Exception:
                pass
        if self.speaking:
            self._stop.set()


class Transcriber:
    """Whisper (faster-whisper, int8 on the CPU) for accurate text once a sentence has ended."""

    # nudges Whisper toward the words people say to NOVA
    PROMPT = "Nova, open Chrome. Set volume to 40. What's the weather? Close Spotify. Take a screenshot."
    HALLUCINATIONS = {"thank you", "thanks for watching", "you", "bye", "thank you for watching", ""}

    def __init__(self, size=None):
        self.size = size
        self.model = None
        self.error = ""

    def path(self):
        dirs = {os.path.basename(d): d for d in glob.glob(os.path.join(WHISPER_DIR, "*")) if os.path.isdir(d)}
        for s in ([self.size] if self.size else []) + ["base.en", "tiny.en"]:
            if s in dirs:
                return dirs[s]
        return None

    def load(self):
        p = self.path()
        if not p:
            self.error = "Whisper model missing"
            return False
        try:
            from faster_whisper import WhisperModel
            self.model = WhisperModel(p, device="cpu", compute_type="int8", cpu_threads=4)
            return True
        except Exception as e:
            self.error = str(e)
            return False

    def transcribe(self, pcm16):
        """pcm16: 16 kHz mono int16 numpy array -> text ('' if nothing reliable)."""
        import numpy as np
        if self.model is None:
            return ""
        audio = pcm16.astype(np.float32) / 32768.0
        prompt = self.PROMPT + (f" I live in {settings.get('location')}." if settings.get("location") else "")
        segs, _ = self.model.transcribe(audio, language="en", beam_size=1, without_timestamps=True,
                                        condition_on_previous_text=False, initial_prompt=prompt)
        text = " ".join(s.text for s in segs).strip()
        if re.sub(r"[^a-z ]", "", text.lower()).strip() in self.HALLUCINATIONS:
            return ""
        return text


def plain(text):
    """'Nova, set volume to 40%.' -> 'nova set volume to 40 percent' (what the parsers expect)."""
    t = text.lower().replace("%", " percent").replace("’", "'")
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)        # 2,460 -> 2460
    t = re.sub(r"[^\w\s'.:-]", " ", t)
    t = re.sub(r"(?<!\d)[.:](?!\d)|-(?!\w)", " ", t)  # keep 2.5 and 10:30, drop sentence dots
    return re.sub(r"\s+", " ", t).strip()


class Listener:
    """Always-on offline recogniser.

    * Says the wake word ("nova ...")  -> the rest of the sentence is a command.
    * Wake word alone                   -> listens for the next sentence.
    * activate() (mic button / gesture) -> next sentence is a command.
    """

    WAKE_ALIASES = {"nova": ["nova", "noah", "nover", "know va", "no va", "novak"]}

    def __init__(self, on_command, on_partial, on_level, on_state, is_speaking):
        self.on_command = on_command
        self.on_partial = on_partial
        self.on_level = on_level
        self.on_state = on_state
        self.is_speaking = is_speaking
        self.active_until = 0.0
        self.enabled = True
        self.ok = False
        self.error = ""
        threading.Thread(target=self._loop, daemon=True, name="stt").start()

    def activate(self, seconds=8):
        self.active_until = time.time() + seconds
        self.on_state("listening")

    def _wake_words(self):
        w = settings.get("wake_word").lower().strip()
        return self.WAKE_ALIASES.get(w, [w])

    LEAD_INS = {"hey", "hi", "okay", "ok", "yo", "hello", "so", "um", "uh", "the", "a"}

    def _strip_wake(self, text):
        """Wake word must open the sentence (optionally after 'hey'/'okay'), so mentioning
        'nova' mid-sentence in normal conversation doesn't trigger a command."""
        t = " " + text.lower() + " "
        for w in sorted(self._wake_words(), key=len, reverse=True):
            key = " " + w + " "
            if key in t:
                before, after = t.split(key, 1)
                lead = before.split()
                if len(lead) <= 2 and all(x in self.LEAD_INS for x in lead):
                    return True, after.strip()
        return False, text

    def _accurate(self, clip, woke):
        """Whisper's text for a finished sentence, with the wake word removed when it was used."""
        import numpy as np
        try:
            self.on_partial("…")
            heard = plain(self.whisper.transcribe(np.frombuffer(clip, dtype=np.int16)))
        except Exception as e:
            print("Whisper error:", e)
            return ""
        if not heard or not woke:
            return heard
        ok, rest = self._strip_wake(heard)
        if ok:
            return rest
        # Whisper spelled the name differently ("Noah, ..."): Vosk already confirmed the sentence
        # opened with the wake word, so drop the greeting words and that one name
        words = heard.split()
        while words and words[0] in self.LEAD_INS:
            words.pop(0)
        return " ".join(words[1:])

    def _loop(self):
        try:
            import numpy as np
            import sounddevice as sd
            from vosk import KaldiRecognizer, Model, SetLogLevel
            SetLogLevel(-1)
            dirs = [d for d in glob.glob(os.path.join(MODELS_DIR, "vosk-model*")) if os.path.isdir(d)]
            if not dirs:
                self.error = "Speech model missing"
                self.on_state("off")
                return
            model = Model(dirs[0])
            rec = KaldiRecognizer(model, 16000)
        except Exception as e:
            self.error = f"Voice unavailable: {e}"
            self.on_state("off")
            return

        audio_q = queue.Queue()

        def cb(indata, frames, t, status):
            audio_q.put(bytes(indata))

        try:
            stream = sd.RawInputStream(samplerate=16000, blocksize=4000, dtype="int16", channels=1, callback=cb)
            stream.start()
        except Exception as e:
            self.error = f"Microphone error: {e}"
            self.on_state("off")
            return
        self.ok = True
        self.on_state("idle")
        # accurate hearing: Whisper loads in the background; until then (or if it fails) Vosk's text is used
        self.whisper = None
        mode = settings.get("hearing")
        if mode in ("accurate", "fast"):
            t = Transcriber("base.en" if mode == "accurate" else "tiny.en")

            def _load():
                if t.load():
                    self.whisper = t
                else:
                    print("Whisper unavailable:", t.error)
            threading.Thread(target=_load, daemon=True, name="whisper-load").start()
        last_partial = ""
        level_shown = False
        utter = bytearray()  # audio of the sentence being spoken, for Whisper
        while True:
            data = audio_q.get()
            if not self.enabled or self.is_speaking():
                rec.Reset()
                utter.clear()
                continue
            utter += data
            if len(utter) > 16000 * 2 * 30:  # never keep more than 30 s
                del utter[:len(utter) - 16000 * 2 * 30]
            # only stream the mic level to the UI while actively listening (saves CPU when idle)
            if time.time() < self.active_until:
                a = np.frombuffer(data, dtype=np.int16)
                self.on_level(min(1.0, float(np.abs(a).mean()) / 3000.0))
                level_shown = True
            elif level_shown:
                self.on_level(0.0)
                level_shown = False
            if rec.AcceptWaveform(data):
                text = json.loads(rec.Result()).get("text", "").strip()
                if last_partial:
                    self.on_partial("")
                last_partial = ""
                if not text or text in ("the", "huh", "a", "uh"):
                    continue
                listening = time.time() < self.active_until
                woke, rest = self._strip_wake(text) if settings.get("wake_word_enabled") else (False, text)
                clip, utter = bytes(utter), bytearray()
                if (listening or (woke and rest)) and self.whisper:
                    # Vosk heard a command; let Whisper re-read the same audio for the exact words
                    better = self._accurate(clip, woke)
                    if better:
                        if woke:
                            rest = better
                        else:
                            text = better
                if woke and rest:
                    self.active_until = 0
                    self.on_command(rest)
                elif woke:
                    self.activate()
                elif listening:
                    self.active_until = 0
                    self.on_command(text)
                if listening and time.time() >= self.active_until:
                    self.on_state("idle")
            else:
                p = json.loads(rec.PartialResult()).get("partial", "")
                if p != last_partial:
                    last_partial = p
                    listening = time.time() < self.active_until
                    if listening or any(w in p for w in self._wake_words()):
                        self.on_partial(p)
                if self.active_until and time.time() > self.active_until and not p:
                    self.active_until = 0
                    self.on_state("idle")
