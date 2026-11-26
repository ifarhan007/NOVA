"""Phone remote: control NOVA from your phone's browser over your home Wi-Fi.

* Off by default. Turn it on in Config -> Phone remote; open the address it shows on your phone.
* A 6-digit PIN is required once per phone (it then gets a token). 5 wrong PINs from one device
  lock it out for 10 minutes.
* Only devices on your local network are answered (private IP ranges), never the internet.
* Risky actions still ask for confirmation - on the phone as well as on the PC.
Uses only Python's built-in HTTP server: no extra memory when it's off, ~1 MB when on.
"""
import collections
import ipaddress
import json
import os
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .config import ROOT, settings

PAGE = os.path.join(ROOT, "ui", "remote.html")
EVENT_KINDS = {"user", "assistant_end", "action", "confirm", "confirm_done", "notify", "state", "brain"}
QUICK = {  # button -> (tool, args)
    "vol_up": ("change_volume", {"delta": 10}), "vol_down": ("change_volume", {"delta": -10}),
    "mute": ("mute", None), "play": ("media", {"action": "play_pause"}), "next": ("media", {"action": "next"}),
    "prev": ("media", {"action": "previous"}), "lock": ("power", {"action": "lock"}),
}

_events = collections.deque(maxlen=200)
_cond = threading.Condition()
_seq = [0]
_fails = {}  # ip -> [count, first_fail_time]
_server = {"httpd": None, "assistant": None}


def push(kind, data):
    if kind not in EVENT_KINDS or not _server["httpd"]:
        return
    with _cond:
        _seq[0] += 1
        _events.append({"id": _seq[0], "t": kind, "d": data})
        _cond.notify_all()


def lan_ip():
    try:  # a UDP "connect" picks the outgoing interface; no packet is sent
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def info():
    on = bool(_server["httpd"])
    port = int(settings.get("remote_port"))
    return {"enabled": bool(settings.get("remote_enabled")), "running": on,
            "url": f"http://{lan_ip()}:{port}" if on else "", "pin": settings.get("remote_pin") if on else ""}


def _ensure_pin():
    if not settings.get("remote_pin"):
        settings.update({"remote_pin": f"{secrets.randbelow(10**6):06d}"})


def new_pin():
    settings.update({"remote_pin": f"{secrets.randbelow(10**6):06d}", "remote_tokens": []})
    return settings.get("remote_pin")


class Handler(BaseHTTPRequestHandler):
    server_version = "NOVA"

    def log_message(self, *a):
        pass

    # ---------------------------------------------------------------- helpers
    def _local(self):
        try:
            ip = ipaddress.ip_address(self.client_address[0])
            return ip.is_private or ip.is_loopback or ip.is_link_local
        except ValueError:
            return False

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _authed(self):
        tok = self.headers.get("X-Nova-Token", "")
        return bool(tok) and any(secrets.compare_digest(tok, t) for t in settings.get("remote_tokens") or [])

    def _body(self):
        n = min(int(self.headers.get("Content-Length") or 0), 20000)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    # ---------------------------------------------------------------- routes
    def do_GET(self):
        if not self._local():
            return self._send(403, {"error": "local network only"})
        if self.path in ("/", "/index.html"):
            with open(PAGE, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if not self._authed():
            return self._send(401, {"error": "pin required"})
        if self.path.startswith("/api/events"):
            try:
                since = int(self.path.split("since=")[1].split("&")[0]) if "since=" in self.path else 0
            except ValueError:
                since = 0
            if since > _seq[0]:
                since = 0  # NOVA restarted: start over
            with _cond:
                if not any(e["id"] > since for e in _events):
                    _cond.wait(timeout=20)  # long-poll: answer as soon as something happens
                evs = [e for e in _events if e["id"] > since]
            a = _server["assistant"]
            return self._send(200, {"events": evs, "last": _seq[0], "busy": bool(a and a.busy)})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._local():
            return self._send(403, {"error": "local network only"})
        body = self._body()
        ip = self.client_address[0]
        if self.path == "/api/login":
            n, first = _fails.get(ip, [0, 0])
            if n >= 5 and time.time() - first < 600:
                return self._send(429, {"error": "too many wrong PINs, try again in 10 minutes"})
            if secrets.compare_digest(str(body.get("pin", "")), str(settings.get("remote_pin"))):
                _fails.pop(ip, None)
                tok = secrets.token_urlsafe(24)
                settings.update({"remote_tokens": (settings.get("remote_tokens") or [])[-4:] + [tok]})
                return self._send(200, {"token": tok})
            _fails[ip] = [n + 1 if time.time() - first < 600 else 1, first if n and time.time() - first < 600 else time.time()]
            time.sleep(1)  # slows guessing down further
            return self._send(403, {"error": "wrong PIN"})
        if not self._authed():
            return self._send(401, {"error": "pin required"})
        a = _server["assistant"]
        if self.path == "/api/send":
            text = str(body.get("text", "")).strip()[:500]
            if text and a:
                a.submit(text, "phone")
            return self._send(200, {"ok": True})
        if self.path == "/api/confirm":
            if a:
                a.answer_confirm(bool(body.get("yes")))
            return self._send(200, {"ok": True})
        if self.path == "/api/quick":
            from . import actions
            q = QUICK.get(body.get("action"))
            if not q:
                return self._send(400, {"error": "unknown button"})
            name, args = q
            if args is None:  # mute button toggles
                args = {"on": not actions.get_volume().get("muted", False)}
            return self._send(200, {"result": actions.run_tool(name, args)})
        if self.path == "/api/stop":
            if a:
                a.speaker.stop()
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "not found"})


def start(assistant=None):
    if assistant:
        _server["assistant"] = assistant
    if _server["httpd"] or not settings.get("remote_enabled"):
        return info()
    _ensure_pin()
    try:
        httpd = ThreadingHTTPServer(("0.0.0.0", int(settings.get("remote_port"))), Handler)
    except OSError as e:
        print("Phone remote couldn't start:", e)
        return dict(info(), error=str(e))
    httpd.daemon_threads = True
    _server["httpd"] = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True, name="remote").start()
    return info()


def stop():
    httpd = _server["httpd"]
    _server["httpd"] = None
    if httpd:
        threading.Thread(target=lambda: (httpd.shutdown(), httpd.server_close()), daemon=True).start()
        with _cond:
            _cond.notify_all()
    return info()


def apply_settings():
    return start() if settings.get("remote_enabled") else stop()
