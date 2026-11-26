"""NOVA - local AI assistant that controls your PC by voice, gesture and text.

Run:  .venv\\Scripts\\pythonw.exe main.py   (or double-click NOVA.bat)
"""
import ctypes
import os
import sys
import time
import traceback

# Memory savers, set before any library loads:
#  * numpy's math library reserves ~100 MB of buffers per CPU thread; NOVA only does tiny array maths
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
#  * the UI window: no spare renderer, no background downloads/updates, GPU work in the main process
os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
                      "--in-process-gpu --renderer-process-limit=1 --disable-background-networking "
                      "--disable-component-update --disable-features=SpareRendererForSitePerProcess,"
                      "msSmartScreenProtection,msEdgeEnhanceTextContrast")

# pythonw has no console: send output to a log so start-up failures are visible.
_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "nova.log")
os.makedirs(os.path.dirname(_LOG), exist_ok=True)
try:  # keep the log small: start fresh when it passes 1 MB
    if os.path.getsize(_LOG) > 1_000_000:
        os.replace(_LOG, _LOG + ".old")
except OSError:
    pass
if sys.stdout is None or "pythonw" in sys.executable.lower():
    _f = open(_LOG, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = _f
print(f"\n=== NOVA start {time.strftime('%Y-%m-%d %H:%M:%S')} ===", flush=True)
sys.excepthook = lambda *e: print("".join(traceback.format_exception(*e)), flush=True)

# Single instance: if NOVA is already running, bring it to the front and exit.
_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "NOVA_LocalAI_SingleInstance")
if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
    hwnd = ctypes.windll.user32.FindWindowW(None, "NOVA")
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    sys.exit(0)

import webview  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nova import actions, icons, remote  # noqa: E402
from nova.config import ROOT, settings  # noqa: E402
from nova.core import Assistant  # noqa: E402

assistant = Assistant()
# warm the icon cache at startup so the Apps menu opens with icons already in place
icons.extract_async([a["path"] for a in actions.list_apps()])


class Api:
    """Functions the web UI can call (window.pywebview.api.*)."""

    # conversation / input
    def send(self, text):
        assistant.submit(text, "text")
        return True

    def mic(self):
        assistant.wake()
        return True

    def stop_speaking(self):
        assistant.speaker.stop()
        return True

    def confirm(self, yes):
        assistant.answer_confirm(bool(yes))
        return True

    def gestures(self, on):
        if on:
            assistant.gestures.start()
        else:
            assistant.gestures.stop()
        return True

    def voice_enabled(self, on):
        assistant.listener.enabled = bool(on)
        return True

    def status(self):
        from nova.brain import list_models
        return {"brain": assistant.brain_info(), "mic_ok": assistant.listener.ok,
                "mic_error": assistant.listener.error, "settings": settings.data,
                "voices": assistant.speaker.voices, "models": list_models()}

    def new_chat(self):
        if assistant.engine:
            assistant.engine.reset()
        return True

    # system panels
    def stats(self):
        s = actions.stats()
        s["volume"] = actions.get_volume()
        return s

    def brightness(self):
        return actions.get_brightness()

    def run(self, name, args=None):
        return actions.run_tool(name, args or {})

    def apps(self, refresh=False):
        if refresh:
            actions.scan_apps(force=True)
        apps = actions.list_apps()
        missing = []
        for a in apps:
            a["icon"] = icons.cached_icon(a["path"])
            if not a["icon"]:
                missing.append(a["path"])
        if missing:  # extract new ones in the background, then tell the UI to refresh
            icons.extract_async(missing, on_done=lambda: assistant.emit("icons_ready", {}))
        return apps

    def launch(self, path):
        os.startfile(path)
        return True

    def files(self, path=""):
        try:
            d = actions.list_dir(path or actions.HOME)
        except Exception as e:
            return {"error": str(e)}
        missing = []
        for it in d["items"]:
            it["icon"] = icons.cached_file_icon(it["path"], it["dir"])
            if not it["icon"]:
                missing.append((it["path"], it["dir"]))
        if missing:  # extract in the background (first 500 entries), then the UI refreshes this folder
            folder = d["path"]
            icons.extract_files_async(missing[:500],
                                      on_done=lambda: assistant.emit("file_icons_ready", {"path": folder}))
        return d

    def drives(self):
        return actions.drives()

    def open_path(self, path):
        os.startfile(path)
        return True

    def processes(self):
        return actions.list_processes()

    def windows(self):
        return actions.list_windows()

    def window_action(self, title, action):
        return actions.window(action, title)

    # learned commands & routines
    def skills_data(self):
        from nova import skills
        d = skills.load()
        for c in d["commands"]:
            c["summary"] = skills.describe_steps(c["steps"])
        for s in d["schedules"]:
            s["when"] = skills.schedule_label(s)
        return d

    def skill_action(self, kind, sid, action):
        from nova import skills
        if action == "delete":
            skills.delete(kind, sid)
        elif action in ("enable", "disable"):
            skills.set_enabled(kind, sid, action == "enable")
        elif action == "run":
            d = skills.load()
            for x in d["commands" if kind == "command" else "schedules"]:
                if x["id"] == sid:
                    assistant.submit(x["trigger"] if kind == "command" else x["actions"], "text")
        elif action == "undo":
            return skills.undo_skill_change()
        return True

    # mind
    def mind_state(self):
        return assistant.mind.state()

    def journal(self, n=40):
        from nova import mind
        return mind.recent(int(n))

    def save_settings(self, changes):
        old = (settings.get("model"), settings.get("engine"))
        old_remote = settings.get("remote_enabled")
        data = settings.update(changes)
        if (settings.get("model"), settings.get("engine")) != old:
            assistant.reload_engine()
        if settings.get("remote_enabled") != old_remote:
            remote.apply_settings()
        return data

    # phone remote
    def remote_info(self):
        return remote.info()

    def remote_new_pin(self):
        remote.new_pin()
        return remote.info()

    # window chrome
    def minimize(self):
        window.minimize()

    def toggle_max(self):
        global maximized
        if maximized:
            window.restore()
        else:
            window.maximize()
        maximized = not maximized

    def close(self):
        window.destroy()


maximized = False
window = webview.create_window(
    "NOVA", os.path.join(ROOT, "ui", "index.html"), js_api=Api(),
    width=1360, height=820, min_size=(1000, 640), frameless=True, easy_drag=False,
    background_color="#05080f",
)
assistant.window = window


# ---- memory saver: while NOVA's window is minimized, the UI gives its memory back to Windows
def _webview_pids():
    import psutil
    try:
        return [p.pid for p in psutil.Process().children(recursive=True) if p.name().lower().startswith("msedgewebview2")]
    except Exception:
        return []


def _trim(pids):
    """Hand unused pages back to Windows (they come back on their own if needed)."""
    k32 = ctypes.windll.kernel32
    for pid in pids:
        h = k32.OpenProcess(0x0100 | 0x0400, False, pid)  # SET_QUOTA | QUERY_INFORMATION
        if h:
            k32.SetProcessWorkingSetSize(h, ctypes.c_size_t(-1), ctypes.c_size_t(-1))
            k32.CloseHandle(h)


def _memory_saver():
    """Watches NOVA's window from a background thread (never touches the UI thread, so it can't
    freeze the window). 5 s after it's minimized, the UI processes' memory is handed back once."""
    u = ctypes.windll.user32
    trimmed, since = False, 0.0
    while True:
        time.sleep(2)
        hwnd = u.FindWindowW(None, "NOVA")
        if hwnd and u.IsIconic(hwnd):
            since = since or time.time()
            if not trimmed and time.time() - since > 5:
                pids = _webview_pids()
                _trim(pids)
                trimmed = True
        else:
            trimmed, since = False, 0.0


import threading  # noqa: E402
threading.Thread(target=_memory_saver, daemon=True, name="memsaver").start()

if __name__ == "__main__":
    webview.start(gui="edgechromium", debug="--debug" in sys.argv)
    os._exit(0)
