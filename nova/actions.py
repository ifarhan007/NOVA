"""PC control toolkit. Every capability NOVA has over the computer lives here.

Each tool is registered with a name, description, JSON parameter schema and a
`risky` flag. Risky tools require the user's confirmation before they run
(when the "confirm_risky" setting is on).
"""
import datetime
import difflib
import glob
import os
import platform
import re
import shutil
import socket
import subprocess
import threading
import time
import webbrowser
from urllib.parse import quote_plus

import psutil

try:
    # pyautogui's image-search helper pulls in OpenCV (~80 MB) that NOVA never uses for it;
    # hide OpenCV during the import (the gesture camera still imports it normally later)
    import sys as _sys
    _hide_cv2 = "cv2" not in _sys.modules
    if _hide_cv2:
        _sys.modules["cv2"] = None
    try:
        import pyautogui
    finally:
        if _hide_cv2:
            _sys.modules.pop("cv2", None)
    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.02
except Exception:  # pragma: no cover
    pyautogui = None

try:
    import pygetwindow as gw
except Exception:  # pragma: no cover
    gw = None

try:
    import pyperclip
except Exception:  # pragma: no cover
    pyperclip = None

try:
    from send2trash import send2trash
except Exception:  # pragma: no cover
    send2trash = None

HOME = os.path.expanduser("~")
CREATE_NO_WINDOW = 0x08000000

TOOLS = {}
_hooks = {"notify": lambda kind, text: None, "speak": lambda text: None}


def set_hooks(**fns):
    _hooks.update(fns)


def tool(name, description, params=None, required=None, risky=False):
    def wrap(fn):
        TOOLS[name] = {
            "name": name, "description": description, "params": params or {},
            "required": required or [], "risky": risky, "fn": fn,
        }
        return fn
    return wrap


def ollama_tool_specs():
    return [{
        "type": "function",
        "function": {
            "name": t["name"],
            "description": t["description"],
            "parameters": {"type": "object", "properties": t["params"], "required": t["required"]},
        },
    } for t in TOOLS.values()]


def run_tool(name, args):
    t = TOOLS.get(name)
    if not t:
        return f"I don't have a tool called {name}."
    args = dict(args or {})
    params = t["params"]
    # small models often use the wrong argument names (e.g. open_app(chrome='notepad.exe')):
    # fill each missing required argument from the unrecognised ones, in order
    unknown = [k for k in args if k not in params]
    for k in [k for k in t["required"] if k not in args]:
        if not unknown:
            break
        args[k] = args.pop(unknown.pop(0))
    if name in ("open_app", "close_app") and isinstance(args.get("name"), str):
        args["name"] = re.sub(r"\.exe$", "", args["name"].strip(), flags=re.I)
    clean = {}
    for k, v in args.items():
        if k not in params:
            continue
        typ = params[k].get("type")
        try:
            if typ == "boolean" and isinstance(v, str):
                v = v.strip().lower() in ("true", "yes", "1", "on")
            elif typ == "integer" and not isinstance(v, bool):
                v = int(float(str(v).strip().rstrip("%")))
            elif typ == "number" and not isinstance(v, bool):
                v = float(str(v).strip())
            elif typ == "string" and not isinstance(v, str):
                v = str(v)
        except (TypeError, ValueError):
            return f"I couldn't understand the value {v!r} for {k}."
        clean[k] = v
    try:
        result = t["fn"](**clean)
        return str(result) if result is not None else "Done."
    except TypeError as e:
        return f"That command was missing something: {e}"
    except Exception as e:
        return f"That failed: {e}"


def describe_call(name, args):
    args = args or {}
    nice = {
        "delete_path": "Move to Recycle Bin: {path}",
        "run_command": "Run PowerShell command: {command}",
        "kill_process": "Force-end process: {name}",
        "power": "Power action: {action}",
        "empty_recycle_bin": "Permanently empty the Recycle Bin",
        "move_path": "Move {source} -> {destination}",
    }
    if name in nice:
        try:
            vals = {k: args.get(k, "") for k in ("path", "command", "name", "action", "source", "destination")}
            if name == "kill_process":
                vals["name"] = _proc_label(vals["name"])
            return nice[name].format(**vals)
        except Exception:
            pass
    pretty = ", ".join(f"{k}={v!r}" for k, v in args.items())
    return f"{name}({pretty})"


def _expand(path):
    if not path:
        return HOME
    p = os.path.expandvars(os.path.expanduser(str(path).strip().strip('"')))
    # models invent placeholder user folders: C:\Users\YourUsername\Desktop -> the real home folder
    p = re.sub(r"^[a-z]:[\\/]+users[\\/]+(?:your_?user_?name|username|user|<[^>]+>|\{[^}]+\}|%username%)(?=[\\/]|$)",
               lambda _m: HOME, p, flags=re.I)
    named = {
        "desktop": os.path.join(HOME, "Desktop"), "documents": os.path.join(HOME, "Documents"),
        "downloads": os.path.join(HOME, "Downloads"), "pictures": os.path.join(HOME, "Pictures"),
        "music": os.path.join(HOME, "Music"), "videos": os.path.join(HOME, "Videos"), "home": HOME,
    }
    if p.lower() in named:
        return named[p.lower()]
    first, _, rest = p.replace("\\", "/").partition("/")
    if first.lower() in named and rest:
        return os.path.join(named[first.lower()], rest)
    if not os.path.isabs(p):
        return os.path.join(HOME, p)
    return p


def _run(cmd, timeout=20):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                       capture_output=True, text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
    return (r.stdout or "") + (r.stderr or "")


# --------------------------------------------------------------------------
# Applications
# --------------------------------------------------------------------------
BUILTIN_APPS = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "paint": "mspaint.exe",
    "command prompt": "cmd.exe", "cmd": "cmd.exe", "powershell": "powershell.exe", "terminal": "wt.exe",
    "file explorer": "explorer.exe", "explorer": "explorer.exe", "files": "explorer.exe",
    "this pc": "explorer.exe", "my computer": "explorer.exe",
    "task manager": "taskmgr.exe", "control panel": "control.exe", "settings": "ms-settings:",
    "snipping tool": "snippingtool.exe", "registry editor": "regedit.exe",
    "camera": "microsoft.windows.camera:", "store": "ms-windows-store:", "microsoft store": "ms-windows-store:",
    "mail": "outlookmail:", "calendar": "outlookcal:", "clock": "ms-clock:", "alarms": "ms-clock:",
    "photos": "ms-photos:", "edge": "microsoft-edge:", "microsoft edge": "microsoft-edge:",
    "wordpad": "write.exe", "magnifier": "magnify.exe", "on screen keyboard": "osk.exe",
    "device manager": "devmgmt.msc", "disk management": "diskmgmt.msc", "services": "services.msc",
    "recycle bin": "shell:RecycleBinFolder",
}

SETTINGS_PAGES = {
    "display": "display", "screen": "display", "sound": "sound", "audio": "sound",
    "wifi": "network-wifi", "wi-fi": "network-wifi", "network": "network", "internet": "network",
    "bluetooth": "bluetooth", "devices": "bluetooth", "battery": "batterysaver", "power": "powersleep",
    "sleep": "powersleep", "update": "windowsupdate", "windows update": "windowsupdate",
    "apps": "appsfeatures", "storage": "storagesense", "personalization": "personalization",
    "wallpaper": "personalization-background", "background": "personalization-background",
    "themes": "themes", "colors": "colors", "dark mode": "colors", "lock screen": "lockscreen",
    "notifications": "notifications", "privacy": "privacy", "mouse": "mousetouchpad",
    "touchpad": "devices-touchpad", "keyboard": "typing", "date": "dateandtime", "time": "dateandtime",
    "language": "regionlanguage", "accounts": "yourinfo", "default apps": "defaultapps",
    "about": "about", "night light": "nightlight", "vpn": "network-vpn", "printers": "printers",
    "microphone": "privacy-microphone", "camera": "privacy-webcam", "focus": "quiethours",
    "multitasking": "multitasking", "taskbar": "taskbar", "startup": "startupapps",
    "gaming": "gaming-gamebar", "hotspot": "network-mobilehotspot", "airplane mode": "network-airplanemode",
    "proxy": "network-proxy", "fonts": "fonts", "backup": "backup", "recovery": "recovery",
    "activation": "activation", "security": "windowsdefender",
}

_app_cache = {"time": 0, "apps": {}}


def scan_apps(force=False):
    """Find installed apps from the Start Menu and Desktop (fast, no admin needed)."""
    if not force and _app_cache["apps"] and time.time() - _app_cache["time"] < 300:
        return _app_cache["apps"]
    roots = [
        os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
        os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
        os.path.join(HOME, "Desktop"),
        os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop"),
    ]
    skip = ("uninstall", "readme", "help", "documentation", "release notes", "website", "license", "manual")
    apps = {}
    for r in roots:
        for ext in ("*.lnk", "*.url"):
            for path in glob.glob(os.path.join(r, "**", ext), recursive=True):
                name = os.path.splitext(os.path.basename(path))[0]
                if any(s in name.lower() for s in skip):
                    continue
                apps.setdefault(name, path)
    _app_cache.update(time=time.time(), apps=apps)
    return apps


def list_apps():
    return sorted(({"name": n, "path": p} for n, p in scan_apps().items()), key=lambda a: a["name"].lower())


def _find_app(name):
    q = name.lower().strip()
    if q in BUILTIN_APPS:
        return BUILTIN_APPS[q]
    lower = {n.lower(): p for n, p in scan_apps().items()}
    if q in lower:
        return lower[q]
    starts = [n for n in lower if n.startswith(q)]
    if starts:
        return lower[min(starts, key=len)]
    contains = [n for n in lower if q in n]
    if contains:
        return lower[min(contains, key=len)]
    close = difflib.get_close_matches(q, list(lower) + list(BUILTIN_APPS), n=1, cutoff=0.6)
    if close:
        return lower.get(close[0]) or BUILTIN_APPS.get(close[0])
    return None


@tool("open_app", "Open/launch an application, program or game by name (e.g. chrome, spotify, notepad, vs code).",
      {"name": {"type": "string", "description": "Application name"}}, ["name"])
def open_app(name):
    target = _find_app(name)
    if target:
        os.startfile(target)
        # say what was really opened ("word" may resolve to WordPad if Office isn't installed)
        real = os.path.splitext(os.path.basename(target))[0] if os.path.isabs(target) else name
        real = {"calc": "Calculator", "mspaint": "Paint", "explorer": "File Explorer", "notepad": "Notepad",
                "taskmgr": "Task Manager", "control": "Control Panel", "cmd": "Command Prompt"}.get(real.lower(), real)
        # whole-word match: "chrome" fits "Google Chrome", but "word" does NOT fit "Wordpad"
        real_words = set(re.findall(r"[a-z0-9]+", real.lower()))
        asked = re.findall(r"[a-z0-9]+", name.lower())
        if real.lower().replace(" ", "") != name.lower().replace(" ", "") and not all(w in real_words for w in asked):
            return f"I couldn't find {name}, so I opened {real}, the closest match."
        return f"Opening {real}."
    exe = shutil.which(name) or shutil.which(name + ".exe")
    if exe:
        subprocess.Popen([exe], creationflags=CREATE_NO_WINDOW)
        return f"Opening {name}."
    return f"I couldn't find an app called {name}."


PROC_ALIASES = {
    "chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "microsoft edge": "msedge",
    "word": "winword", "excel": "excel", "powerpoint": "powerpnt", "vs code": "code",
    "visual studio code": "code", "calculator": "calculator", "calc": "calculator", "spotify": "spotify",
    "discord": "discord", "firefox": "firefox", "brave": "brave", "steam": "steam",
    "task manager": "taskmgr", "paint": "mspaint", "settings": "systemsettings",
}

# Never terminate these: Windows itself, NOVA, and its AI engine.
PROTECTED = {
    "system", "system idle process", "registry", "smss", "csrss", "wininit", "winlogon", "services",
    "lsass", "lsaiso", "svchost", "dwm", "fontdrvhost", "sihost", "ctfmon", "conhost", "runtimebroker",
    "explorer", "searchui", "searchapp", "startmenuexperiencehost", "shellexperiencehost", "audiodg",
    "spoolsv", "memory compression", "securityhealthservice", "msmpeng", "wudfhost", "taskhostw",
    "python", "pythonw", "ollama", "ollama app", "msedgewebview2",
}


def _is_protected(pname):
    return pname.lower().replace(".exe", "") in PROTECTED | {"llama-server"}


BRAIN_PROCS = {"llama-server", "ollama", "ollama app"}


def nova_processes():
    """NOVA's own processes, so it never blames (or offers to close) itself:
    its Python process and launcher, its window (WebView2 children) and its brain (Ollama)."""
    mine = {}
    try:
        me = psutil.Process(os.getpid())
        for p in [me] + me.children(recursive=True) + me.parents():
            n = (p.name() or "").lower()
            if n.startswith(("python", "msedgewebview2")):
                mine[p.pid] = "NOVA"
    except Exception:
        pass
    for p in psutil.process_iter(["name"]):
        n = (p.info["name"] or "").lower().replace(".exe", "")
        if n in BRAIN_PROCS:
            mine[p.pid] = "brain"
    return mine


def memory_hogs(limit=4):
    """Biggest memory users grouped by app, excluding NOVA itself and Windows internals.
    Returns ([(app, bytes)], nova_bytes, brain_bytes)."""
    mine = nova_processes()
    by_app, nova_b, brain_b = {}, 0, 0
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            rss = p.info["memory_info"].rss
        except Exception:
            continue
        if p.pid in mine:
            if mine[p.pid] == "brain":
                brain_b += rss
            else:
                nova_b += rss
            continue
        n = (p.info["name"] or "?").replace(".exe", "")
        if _is_protected(n) or n.lower() in ("memory compression", "memcompression", "registry", "system idle process"):
            continue
        by_app[n] = by_app.get(n, 0) + rss
    top = sorted(by_app.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    return top, nova_b, brain_b


def _gb(b):
    return f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{b / 1e6:.0f} MB"


@tool("free_up_memory", "Check what is using RAM and how to free it: biggest apps, and NOVA's own usage. "
      "Use for 'free up ram/memory', 'my pc is slow', 'what's using memory', 'check yourself'.")
def free_up_memory():
    vm = psutil.virtual_memory()
    top, nova_b, brain_b = memory_hogs(4)
    apps = ", ".join(f"{n} {_gb(b)}" for n, b in top) or "nothing big"
    out = (f"Memory is {vm.percent:.0f}% used, {_gb(vm.available)} free. Biggest apps: {apps}. "
           f"I'm using {_gb(nova_b + brain_b)} myself ({_gb(brain_b)} of that is my AI brain). ")
    if top:
        out += f"Closing {top[0][0]} would free about {_gb(top[0][1])}. Tell me which app to close and I'll close it safely."
    return out


@tool("close_app", "Close a running application by name (e.g. chrome, notepad, spotify).",
      {"name": {"type": "string"}}, ["name"])
def close_app(name):
    q = name.lower().replace(".exe", "").strip()
    q = PROC_ALIASES.get(q, q)
    if q in ("file explorer", "explorer", "files", "this pc"):
        return _close_explorer_windows()
    procs = []
    for p in psutil.process_iter(["name"]):
        pname = (p.info["name"] or "").lower().replace(".exe", "")
        if p.pid == os.getpid() or _is_protected(pname):
            continue
        if pname == q or (len(q) > 3 and (pname.startswith(q) or q in pname)):
            procs.append(p)
    if procs:
        return _close_gracefully(procs, name)
    if gw:
        for w in gw.getAllWindows():
            if w.title and q in w.title.lower():
                try:
                    w.close()
                    return f"Closed {w.title}."
                except Exception:
                    pass
    return f"{name} doesn't seem to be running."


def _visible_windows(pids):
    import win32gui
    import win32process
    found = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h):
            if win32process.GetWindowThreadProcessId(h)[1] in pids:
                found.append(h)
        return True
    win32gui.EnumWindows(cb, None)
    return found


def _close_gracefully(procs, name):
    """Ask windows to close like clicking X (apps can prompt to save); only force-end leftovers
    that have no window. Never force-close an app that's still showing a window."""
    import win32con
    import win32gui
    pids = {p.pid for p in procs}
    for h in _visible_windows(pids):
        try:
            win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
        except Exception:
            pass
    deadline = time.time() + 4
    while time.time() < deadline and any(p.is_running() for p in procs):
        time.sleep(0.25)
    alive = [p for p in procs if p.is_running()]
    if alive and _visible_windows({p.pid for p in alive}):
        return (f"{name} is still open. It's probably asking whether to save your work, "
                "so I left it for you to answer.")
    for p in alive:  # background/tray processes with no window
        try:
            p.terminate()
        except Exception:
            pass
    return f"Closed {name}."


def _close_explorer_windows():
    """Close File Explorer windows without killing explorer.exe (which is the taskbar)."""
    out = _run("$w=(New-Object -ComObject Shell.Application).Windows(); $n=0; "
               "foreach($x in @($w)){ if($x.FullName -like '*explorer.exe'){ $x.Quit(); $n++ } }; $n")
    n = out.strip().splitlines()[-1] if out.strip() else "0"
    return "Closed File Explorer." if n not in ("0", "") else "No File Explorer windows are open."


@tool("open_settings", "Open a Windows Settings page such as display, sound, wifi, bluetooth, battery, update, wallpaper, privacy.",
      {"page": {"type": "string"}}, ["page"])
def open_settings(page=""):
    key = page.lower().strip().replace(" settings", "")
    slug, label = SETTINGS_PAGES.get(key), key
    if not slug and key:
        close = difflib.get_close_matches(key, SETTINGS_PAGES, n=1, cutoff=0.6)
        if close:
            slug, label = SETTINGS_PAGES[close[0]], close[0]
    os.startfile(f"ms-settings:{slug or ''}")
    if key and not slug:
        return f"I couldn't find a \"{page}\" settings page, so I opened the main Settings."
    return f"Opening {label} settings." if key else "Opening Settings."


# --------------------------------------------------------------------------
# Web
# --------------------------------------------------------------------------
@tool("web_search", "Search the web (Google) for something in the default browser.",
      {"query": {"type": "string"}}, ["query"])
def web_search(query):
    webbrowser.open(f"https://www.google.com/search?q={quote_plus(query)}")
    return f"Searching the web for {query}."


@tool("youtube", "Search/play something on YouTube.", {"query": {"type": "string"}}, ["query"])
def youtube(query):
    webbrowser.open(f"https://www.youtube.com/results?search_query={quote_plus(query)}")
    return f"Opening YouTube results for {query}."


@tool("open_url", "Open a website/URL in the browser.", {"url": {"type": "string"}}, ["url"])
def open_url(url):
    u = url.strip()
    if " " in u and "." not in u:
        return web_search(u)
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    webbrowser.open(u)
    return f"Opening {url}."


# --------------------------------------------------------------------------
# Audio / display / media
# --------------------------------------------------------------------------
def _endpoint():
    import comtypes
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    comtypes.CoInitialize()
    dev = AudioUtilities.GetSpeakers()
    vol = getattr(dev, "EndpointVolume", None)
    if vol is None:
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        vol = cast(iface, POINTER(IAudioEndpointVolume))
    return vol


def get_volume():
    try:
        v = _endpoint()
        return {"level": round(v.GetMasterVolumeLevelScalar() * 100), "muted": bool(v.GetMute())}
    except Exception:
        return {"level": 50, "muted": False}


@tool("set_volume", "Set the system volume to a percentage 0-100.",
      {"level": {"type": "integer", "description": "0-100"}}, ["level"])
def set_volume(level):
    level = max(0, min(100, int(level)))
    v = _endpoint()
    v.SetMute(0, None)
    v.SetMasterVolumeLevelScalar(level / 100.0, None)
    return f"Volume set to {level} percent."


@tool("change_volume", "Raise or lower the volume by a step. Positive = louder, negative = quieter.",
      {"delta": {"type": "integer", "description": "e.g. 10 or -10"}}, ["delta"])
def change_volume(delta=10):
    cur = get_volume()["level"]
    return set_volume(cur + int(delta))


@tool("mute", "Mute or unmute the system audio.", {"on": {"type": "boolean", "description": "true = mute"}})
def mute(on=True):
    v = _endpoint()
    v.SetMute(1 if on else 0, None)
    return "Muted." if on else "Unmuted."


def get_brightness():
    try:
        import screen_brightness_control as sbc
        return int(sbc.get_brightness(display=0)[0])
    except Exception:
        return None


@tool("set_brightness", "Set screen brightness 0-100 (works on laptops and DDC monitors).",
      {"level": {"type": "integer"}}, ["level"])
def set_brightness(level):
    import screen_brightness_control as sbc
    level = max(0, min(100, int(level)))
    try:
        sbc.set_brightness(level)
        return f"Brightness set to {level} percent."
    except Exception:
        return "Your monitor doesn't allow software brightness control. Use its buttons instead."


@tool("media", "Control media playback: play_pause, next, previous, stop.",
      {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]}}, ["action"])
def media(action="play_pause"):
    keys = {"play_pause": "playpause", "next": "nexttrack", "previous": "prevtrack", "stop": "stop"}
    # listen to the speakers before and after, so the reply says what really happened
    time.sleep(0.25)  # let NOVA's own "send" blip finish so it isn't mistaken for music
    before = _audio_peak(0.4)
    pyautogui.press(keys.get(action, "playpause"))
    time.sleep(0.8)
    after = _audio_peak(0.5)
    if before is None or after is None:
        return "Sent the media key."
    playing_before, playing_after = before > 0.01, after > 0.01
    if action == "play_pause":
        if playing_before and not playing_after:
            return "Paused."
        if not playing_before and playing_after:
            return "Playing."
        if not playing_before and not playing_after:
            return "I pressed play, but nothing started. Is a music or video app open?"
        return "I pressed play/pause, but sound is still playing, so it may be coming from another app."
    if action == "stop":
        return "Stopped." if not playing_after else "I pressed stop, but sound is still playing."
    word = "next" if action == "next" else "previous"
    return f"Skipped to the {word} track." if playing_after else f"Sent {word}-track, but nothing seems to be playing."


def _audio_peak(seconds):
    """Loudest output level over `seconds` (0 = silence), from the Windows audio meter."""
    try:
        import comtypes
        from comtypes import CLSCTX_ALL
        from ctypes import POINTER, cast
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
        comtypes.CoInitialize()
        dev = AudioUtilities.GetSpeakers()
        raw = getattr(dev, "_dev", dev)
        m = cast(raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None), POINTER(IAudioMeterInformation))
        peak, end = 0.0, time.time() + seconds
        while time.time() < end:
            peak = max(peak, m.GetPeakValue())
            time.sleep(0.04)
        del m, raw, dev  # release COM objects now, while COM is still initialised on this thread
        return peak
    except Exception:
        return None


# --------------------------------------------------------------------------
# Windows, keyboard, mouse
# --------------------------------------------------------------------------
def list_windows():
    if not gw:
        return []
    out = []
    for w in gw.getAllWindows():
        t = (w.title or "").strip()
        if t and t not in ("Program Manager", "Windows Input Experience", "Settings") and w.width > 50:
            out.append({"title": t, "minimized": w.isMinimized, "id": w._hWnd})
    return out


def _find_window(title):
    q = title.lower()
    for w in gw.getAllWindows():
        if w.title and q in w.title.lower():
            return w
    return None


@tool("window", "Manage windows. action: minimize, maximize, restore, focus, close. Use title='current' for the active window.",
      {"action": {"type": "string", "enum": ["minimize", "maximize", "restore", "focus", "close"]},
       "title": {"type": "string", "description": "Part of the window title, or 'current'"}}, ["action"])
def window(action, title="current"):
    if not title or title in ("current", "this", "it"):
        w, _ = _target_window()  # "this window" = the user's app, never NOVA itself
    else:
        w = _find_window(title)
    if not w:
        return f"I couldn't find a window matching {title}." if title not in ("current", "this", "it", "") \
            else "I'm not sure which window you mean. Click it first, then ask me again."
    if action == "minimize":
        w.minimize()
    elif action == "maximize":
        w.maximize()
    elif action == "restore":
        w.restore()
    elif action == "focus":
        if w.isMinimized:
            w.restore()
        try:
            w.activate()
        except Exception:
            # Windows blocks focus-stealing unless a key was just pressed; pygetwindow also
            # raises a bogus "operation completed successfully" error. Retry once, then ignore.
            pyautogui.press("alt")
            try:
                w.activate()
            except Exception:
                pass
    elif action == "close":
        w.close()
    done = {"minimize": "Minimized", "maximize": "Maximized", "restore": "Restored",
            "focus": "Switched to", "close": "Closed"}.get(action, "Done:")
    return f"{done} {w.title or 'the window'}."


def _target_window():
    """The window the user means by 'this'. When the request was typed into NOVA, NOVA is in
    front, so bring back the app the user was using before. Returns (window or None, title)."""
    if not gw:
        return None, ""
    try:
        w = gw.getActiveWindow()
    except Exception:
        w = None
    if w and (w.title or "").strip() != "NOVA":
        return w, w.title
    from . import knowledge
    hwnd = knowledge._last_user_window.get("hwnd")
    if hwnd:
        try:
            import win32gui
            if win32gui.IsWindow(hwnd):
                target = gw.Win32Window(hwnd)
                if target.isMinimized:
                    target.restore()
                try:
                    target.activate()
                except Exception:
                    pyautogui.press("alt")
                    try:
                        target.activate()
                    except Exception:
                        pass
                time.sleep(0.35)
                return target, target.title
        except Exception:
            pass
    return None, ""


def _focus_user_app():
    """Before typing/pressing keys: make sure keystrokes go to the user's app, not into NOVA."""
    w, title = _target_window()
    if w is None:
        return "There's no other app window to send that to. Click the app you want first, then ask me again."
    return None


@tool("show_desktop", "Minimize everything and show the desktop.")
def show_desktop():
    pyautogui.hotkey("win", "d")
    return "Showing the desktop."


@tool("switch_window", "Switch to the next window (like Alt+Tab).")
def switch_window():
    pyautogui.hotkey("alt", "tab")
    return "Switched window."


@tool("type_text", "Type text with the keyboard into the focused window.",
      {"text": {"type": "string"}}, ["text"])
def type_text(text):
    err = _focus_user_app()
    if err:
        return err
    target = gw.getActiveWindow().title if gw and gw.getActiveWindow() else "the active window"
    if pyperclip and any(ord(c) > 127 for c in text):
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
    else:
        pyautogui.write(text, interval=0.01)
    return f"Typed it into {target}."


@tool("press_keys", "Press a key or keyboard shortcut, e.g. 'enter', 'ctrl+c', 'alt+f4', 'win+e'.",
      {"keys": {"type": "string"}}, ["keys"])
def press_keys(keys):
    err = _focus_user_app()
    if err:
        return err
    k = keys.lower()
    for multi, single in (("page down", "pagedown"), ("page up", "pageup"), ("print screen", "printscreen"),
                          ("caps lock", "capslock"), ("num lock", "numlock"), ("scroll lock", "scrolllock"),
                          ("up arrow", "up"), ("down arrow", "down"), ("left arrow", "left"),
                          ("right arrow", "right"), ("space bar", "space"), ("spacebar", "space")):
        k = k.replace(multi, single)
    parts = [p.strip() for p in k.replace(" ", "+").split("+") if p.strip()]
    mapping = {"windows": "win", "control": "ctrl", "escape": "esc", "return": "enter", "del": "delete",
               "window": "win", "cmd": "win", "option": "alt"}
    parts = [mapping.get(p, p) for p in parts]
    if len(parts) == 1:
        pyautogui.press(parts[0])
    else:
        pyautogui.hotkey(*parts)
    return f"Pressed {keys}."


@tool("mouse", "Control the mouse. action: click, double_click, right_click, move, scroll_up, scroll_down. x/y optional screen coordinates.",
      {"action": {"type": "string", "enum": ["click", "double_click", "right_click", "move", "scroll_up", "scroll_down"]},
       "x": {"type": "integer"}, "y": {"type": "integer"}}, ["action"])
def mouse(action, x=None, y=None):
    pos = (x, y) if x is not None and y is not None else None
    if action == "move" and pos:
        pyautogui.moveTo(*pos, duration=0.15)
    elif action == "click":
        pyautogui.click(*(pos or ()))
    elif action == "double_click":
        pyautogui.doubleClick(*(pos or ()))
    elif action == "right_click":
        pyautogui.rightClick(*(pos or ()))
    elif action == "scroll_up":
        pyautogui.scroll(500)
    elif action == "scroll_down":
        pyautogui.scroll(-500)
    return "Done."


@tool("screenshot", "Take a screenshot and save it to Pictures\\NOVA.")
def screenshot():
    folder = os.path.join(HOME, "Pictures", "NOVA")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, datetime.datetime.now().strftime("shot_%Y%m%d_%H%M%S.png"))
    pyautogui.screenshot(path)
    return f"Screenshot saved to {path}."


@tool("clipboard", "Read or set the clipboard. action: read or write.",
      {"action": {"type": "string", "enum": ["read", "write"]}, "text": {"type": "string"}}, ["action"])
def clipboard(action="read", text=""):
    if action == "write":
        pyperclip.copy(text)
        return "Copied to clipboard."
    content = pyperclip.paste()
    return f"The clipboard contains: {content[:500]}" if content else "The clipboard is empty."


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------
def list_dir(path):
    p = _expand(path)
    items = []
    with os.scandir(p) as it:
        for e in it:
            if e.name.startswith(("$", "desktop.ini", "ntuser", "NTUSER")):
                continue
            try:
                st = e.stat()
                items.append({"name": e.name, "path": e.path, "dir": e.is_dir(),
                              "size": 0 if e.is_dir() else st.st_size, "mtime": st.st_mtime})
            except Exception:
                continue
    items.sort(key=lambda i: (not i["dir"], i["name"].lower()))
    return {"path": p, "parent": os.path.dirname(p) if os.path.dirname(p) != p else None, "items": items}


def drives():
    out = []
    for part in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(part.mountpoint)
            out.append({"path": part.mountpoint, "total": u.total, "free": u.free, "percent": u.percent})
        except Exception:
            pass
    return out


@tool("open_path", "Open a file or folder (desktop, downloads, documents, or a full path) with its default app.",
      {"path": {"type": "string"}}, ["path"])
def open_path(path):
    p = _expand(path)
    if not os.path.exists(p):
        found = _search(os.path.basename(path), limit=1)
        if not found:
            return f"I couldn't find {path}."
        p = found[0]
    os.startfile(p)
    return f"Opening {os.path.basename(p) or p}."


@tool("list_folder", "List what is inside a folder.", {"path": {"type": "string"}}, ["path"])
def list_folder(path):
    d = list_dir(path)
    names = [("[DIR] " if i["dir"] else "") + i["name"] for i in d["items"][:40]]
    more = len(d["items"]) - len(names)
    return f"{d['path']} contains {len(d['items'])} items: " + ", ".join(names) + (f" and {more} more." if more > 0 else "")


@tool("create_folder", "Create a new folder.", {"path": {"type": "string"}}, ["path"])
def create_folder(path):
    p = _expand(path)
    if os.path.isdir(p):
        return f"The folder {p} already exists."
    os.makedirs(p)
    return f"Created folder {p}."


@tool("create_file", "Create a text file with optional content.",
      {"path": {"type": "string"}, "content": {"type": "string"}}, ["path"])
def create_file(path, content=""):
    p = _expand(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if os.path.exists(p):
        return f"{p} already exists; I won't overwrite it."
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    return f"Created {p}."


@tool("read_file", "Read the text content of a small file.", {"path": {"type": "string"}}, ["path"])
def read_file(path):
    p = _expand(path)
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        data = f.read(4000)
    return data or "(empty file)"


def _is_sensitive(path):
    """Paths NOVA must never delete or move: drive roots, the user folder itself and its
    top-level folders, Windows and program folders, and NOVA's own folder."""
    p = os.path.normcase(os.path.abspath(path)).rstrip("\\")
    if len(p) <= 3:
        return True
    win = os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows"))
    blocked = [win, os.path.normcase(os.environ.get("ProgramFiles", r"C:\Program Files")),
               os.path.normcase(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
               os.path.normcase(os.environ.get("ProgramData", r"C:\ProgramData")),
               os.path.normcase(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))]
    home = os.path.normcase(HOME)
    if p == home or os.path.dirname(p) == home and os.path.basename(p) in (
            "desktop", "documents", "downloads", "pictures", "music", "videos", "appdata"):
        return True
    if p == os.path.dirname(home):  # C:\Users
        return True
    return any(p == b or p.startswith(b + "\\") for b in blocked)


@tool("delete_path","Delete a file or folder (moves it to the Recycle Bin).", {"path": {"type": "string"}}, ["path"], risky=True)
def delete_path(path):
    p = _expand(path)
    if not os.path.exists(p):
        return f"{p} doesn't exist."
    if _is_sensitive(p):
        return "I won't delete a drive, your home folder, or Windows/program folders."
    send2trash(p)
    return f"Moved {os.path.basename(p)} to the Recycle Bin."


@tool("move_path", "Move or rename a file/folder.",
      {"source": {"type": "string"}, "destination": {"type": "string"}}, ["source", "destination"], risky=True)
def move_path(source, destination):
    s, d = _expand(source), _expand(destination)
    if _is_sensitive(s):
        return "I won't move system, program or top-level user folders."
    if not os.path.exists(s):
        return f"{s} doesn't exist."
    shutil.move(s, d)
    return f"Moved to {d}."


@tool("copy_path", "Copy a file or folder.",
      {"source": {"type": "string"}, "destination": {"type": "string"}}, ["source", "destination"])
def copy_path(source, destination):
    s, d = _expand(source), _expand(destination)
    if os.path.isdir(s):
        shutil.copytree(s, d if not os.path.isdir(d) else os.path.join(d, os.path.basename(s)))
    else:
        shutil.copy2(s, d)
    return f"Copied to {d}."


def _search(name, limit=15, timeout=6.0):
    q = name.lower()
    roots = [os.path.join(HOME, x) for x in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")]
    found, start = [], time.time()
    for r in roots:
        for dirpath, dirnames, filenames in os.walk(r):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "__pycache__")]
            for n in dirnames + filenames:
                if q in n.lower():
                    found.append(os.path.join(dirpath, n))
                    if len(found) >= limit:
                        return found
            if time.time() - start > timeout:
                return found
    return found


@tool("search_files", "Search your Desktop/Documents/Downloads/Pictures/Music/Videos for files by name.",
      {"name": {"type": "string"}}, ["name"])
def search_files(name):
    found = _search(name)
    if not found:
        return f"No files matching {name}."
    return f"Found {len(found)}: " + "; ".join(found)


@tool("empty_recycle_bin", "Permanently empty the Recycle Bin.", risky=True)
def empty_recycle_bin():
    _run("Clear-RecycleBin -Force -ErrorAction SilentlyContinue")
    return "Recycle Bin emptied."


# --------------------------------------------------------------------------
# System
# --------------------------------------------------------------------------
_boot = psutil.boot_time()
_cpu = {"v": 0.0}


def _cpu_sampler():
    while True:
        _cpu["v"] = psutil.cpu_percent(interval=1.0)


threading.Thread(target=_cpu_sampler, daemon=True, name="cpu").start()


def stats():
    vm = psutil.virtual_memory()
    try:
        du = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        disk = du.percent
    except Exception:
        disk = 0
    bat = psutil.sensors_battery()
    net = psutil.net_io_counters()
    return {
        "cpu": _cpu["v"], "ram": vm.percent, "ram_used": vm.used, "ram_total": vm.total,
        "disk": disk, "battery": bat.percent if bat else None, "plugged": bat.power_plugged if bat else True,
        "net_sent": net.bytes_sent, "net_recv": net.bytes_recv, "uptime": time.time() - _boot,
    }


@tool("system_info", "Report CPU, memory, disk, battery usage, uptime and IP address.")
def system_info():
    s = stats()
    up = int(s["uptime"] // 3600), int(s["uptime"] % 3600 // 60)
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        ip = "unknown"
    bat = f"battery {s['battery']}%{' charging' if s['plugged'] else ''}, " if s["battery"] is not None else ""
    # group processes by app (all Chrome tabs count as Chrome), never counting NOVA itself as a hog
    top, nova_b, brain_b = memory_hogs(4)
    hogs = ", ".join(f"{n} {_gb(m)}" for n, m in top)
    return (f"CPU at {s['cpu']:.0f}%, memory {s['ram']:.0f}% used of {s['ram_total'] / 1e9:.1f} GB. "
            f"Biggest memory users: {hogs}. I'm using {_gb(nova_b + brain_b)} myself. "
            f"System drive {s['disk']:.0f}% full, {bat}up {up[0]}h {up[1]}m.")


@tool("get_time", "Get the current time and date.")
def get_time():
    now = datetime.datetime.now()
    return now.strftime("It's %I:%M %p on %A, %B %d, %Y.").replace(" 0", " ")


def list_processes(limit=80):
    procs = []
    for p in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"]):
        try:
            mem = p.info["memory_info"].rss if p.info["memory_info"] else 0
            procs.append({"pid": p.info["pid"], "name": p.info["name"], "mem": mem, "cpu": p.info["cpu_percent"] or 0})
        except Exception:
            pass
    procs.sort(key=lambda x: x["mem"], reverse=True)
    return procs[:limit]


@tool("kill_process", "Force-end a process by name or PID.", {"name": {"type": "string"}}, ["name"], risky=True)
def kill_process(name):
    n = str(name).lower().replace(".exe", "").strip()
    killed, refused, failed = [], [], []
    for p in psutil.process_iter(["name", "pid"]):
        pname = p.info["name"] or "?"
        if not (str(p.pid) == n or pname.lower().replace(".exe", "") == n):
            continue
        if p.pid == os.getpid() or _is_protected(pname):
            refused.append(pname)
            continue
        try:
            p.kill()
            killed.append(f"{pname} (PID {p.pid})")
        except psutil.AccessDenied:
            failed.append(pname)
        except Exception:
            pass
    if killed:
        return "Ended " + ", ".join(killed[:5]) + (f" and {len(killed) - 5} more" if len(killed) > 5 else "") + "."
    if refused:
        return f"I won't end {refused[0]}: Windows or NOVA needs it to keep running."
    if failed:
        return f"Windows wouldn't let me end {failed[0]}. It needs administrator rights."
    return f"There's no running process called {name}."


def _proc_label(name):
    """'8824' -> 'claude.exe (PID 8824)' for confirmations."""
    if str(name).isdigit():
        try:
            return f"{psutil.Process(int(name)).name()} (PID {name})"
        except Exception:
            return f"PID {name}"
    return name


@tool("power", "Power actions: lock, sleep, shutdown, restart, logoff, cancel (cancel a pending shutdown).",
      {"action": {"type": "string", "enum": ["lock", "sleep", "shutdown", "restart", "logoff", "cancel"]}}, ["action"], risky=True)
def power(action):
    a = action.lower()
    if a == "lock":
        subprocess.Popen("rundll32.exe user32.dll,LockWorkStation")
        return "Locking the PC."
    if a == "sleep":
        subprocess.Popen("rundll32.exe powrprof.dll,SetSuspendState 0,1,0")
        return "Going to sleep."
    if a == "shutdown":
        subprocess.Popen("shutdown /s /t 10", creationflags=CREATE_NO_WINDOW)
        return "Shutting down in 10 seconds. Say cancel shutdown to stop it."
    if a == "restart":
        subprocess.Popen("shutdown /r /t 10", creationflags=CREATE_NO_WINDOW)
        return "Restarting in 10 seconds."
    if a == "logoff":
        subprocess.Popen("shutdown /l", creationflags=CREATE_NO_WINDOW)
        return "Signing out."
    if a == "cancel":
        subprocess.Popen("shutdown /a", creationflags=CREATE_NO_WINDOW)
        return "Cancelled the shutdown."
    return "Unknown power action."


@tool("run_command", "Run a PowerShell command and return its output. Use only when no other tool fits.",
      {"command": {"type": "string"}}, ["command"], risky=True)
def run_command(command):
    out = _run(command, timeout=60).strip()
    return (out[:1500] or "Command finished with no output.")


@tool("set_timer", "Set a timer or reminder. minutes can be fractional; message is what to remind about.",
      {"minutes": {"type": "number"}, "message": {"type": "string"}}, ["minutes"])
def set_timer(minutes, message="Time's up"):
    secs = max(1, float(minutes) * 60)
    due = time.time() + secs
    _timers_save(_timers_load() + [{"due": due, "message": message}])
    _arm_timer(due, message)
    m = float(minutes)
    if m >= 60:
        h = m / 60
        when = f"{h:g} hour{'s' if h != 1 else ''}"
    elif m >= 1:
        when = f"{m:g} minute{'s' if m != 1 else ''}"
    else:
        when = f"{int(secs)} seconds"
    at = datetime.datetime.fromtimestamp(due).strftime("%I:%M %p").lstrip("0")
    return f"Timer set for {when}, at {at}."


# timers survive restarts: kept in data/timers.json until they fire
_TIMERS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "timers.json")
_timers_lock = threading.Lock()


def _timers_load():
    try:
        import json
        with open(_TIMERS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _timers_save(items):
    import json
    with _timers_lock:
        os.makedirs(os.path.dirname(_TIMERS_FILE), exist_ok=True)
        with open(_TIMERS_FILE, "w", encoding="utf-8") as f:
            json.dump(items, f)


def _arm_timer(due, message, missed=False):
    def fire():
        _timers_save([t for t in _timers_load() if not (abs(t["due"] - due) < 0.01 and t["message"] == message)])
        text = f"Missed while I was off: {message}" if missed else message
        _hooks["notify"]("reminder", text)
        _hooks["speak"](f"Reminder: {text}")
    t = threading.Timer(max(0.5, due - time.time()), fire)
    t.daemon = True
    t.start()


def restore_timers():
    """Called at startup: re-arm pending timers; announce ones that came due while NOVA was closed."""
    now = time.time()
    for t in _timers_load():
        late = t["due"] < now
        if late and now - t["due"] > 12 * 3600:
            continue  # too old to matter
        _arm_timer(max(t["due"], now + 8), t["message"], missed=late)
    _timers_save([t for t in _timers_load() if now - t["due"] <= 12 * 3600])


@tool("empty_temp", "Clean temporary files from the user's Temp folder.")
def empty_temp():
    tmp = os.environ.get("TEMP", "")
    removed = 0
    for e in os.scandir(tmp):
        try:
            if e.is_dir():
                shutil.rmtree(e.path)
            else:
                os.remove(e.path)
            removed += 1
        except Exception:
            pass
    return f"Cleaned {removed} temporary items."
