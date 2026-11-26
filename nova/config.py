"""Settings storage for NOVA. Saved as JSON next to the app."""
import json
import os
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
MODELS_DIR = os.path.join(ROOT, "models")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(MODELS_DIR, exist_ok=True)

DEFAULTS = {
    "assistant_name": "NOVA",
    "user_name": "",
    "location": "",
    "engine": "auto",
    "model": "qwen3:1.7b",
    "reasoning": "auto",
    "initiative": "normal",
    "ui_sounds": True,
    "ollama_url": "http://127.0.0.1:11434",
    "wake_word": "nova",
    "hearing": "accurate",  # accurate = Whisper base, fast = Whisper tiny, basic = Vosk only
    "remote_enabled": False,  # phone remote over home Wi-Fi (PIN protected)
    "remote_port": 8765,
    "remote_pin": "",
    "remote_tokens": [],
    "wake_word_enabled": True,
    "voice_reply": True,
    "tts_rate": 185,
    "tts_voice": "",
    "confirm_risky": True,
    "accent": "#00e5ff",
    "camera_index": 0,
    "gesture_sensitivity": 1.0,
    "history_turns": 8,
}


class Settings:
    def __init__(self):
        self._lock = threading.Lock()
        self.data = dict(DEFAULTS)
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    self.data.update(json.load(f))
            except Exception:
                pass

    def get(self, key):
        return self.data.get(key, DEFAULTS.get(key))

    def update(self, changes: dict):
        with self._lock:
            for k, v in changes.items():
                if k in DEFAULTS:
                    self.data[k] = v
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
        return self.data


settings = Settings()
