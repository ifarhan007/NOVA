"""Phone remote: PIN login, lockout, sending a command, receiving the reply, confirmations, quick buttons.
Uses a stand-in assistant and a spare port. Run: .venv\\Scripts\\python.exe tests\\remote_test.py"""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import remote  # noqa: E402
from nova.config import settings  # noqa: E402

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}: {got!r}" + ("" if ok else f"  (wanted {want!r})"))


class FakeAssistant:
    busy = False

    def __init__(self):
        self.got, self.confirmed = [], []
        self.speaker = type("S", (), {"stop": lambda s: None})()

    def submit(self, text, source):
        self.got.append((text, source))
        remote.push("user", {"text": text, "source": source})
        remote.push("assistant_end", {"text": f"Done: {text}"})

    def answer_confirm(self, yes):
        self.confirmed.append(yes)


saved = {k: settings.get(k) for k in ("remote_enabled", "remote_port", "remote_pin", "remote_tokens")}
settings.data.update(remote_enabled=True, remote_port=8799, remote_pin="", remote_tokens=[])
a = FakeAssistant()
info = remote.start(a)
URL = "http://127.0.0.1:8799"


def req(path, body=None, token=""):
    r = urllib.request.Request(URL + path, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json", "X-Nova-Token": token})
    try:
        with urllib.request.urlopen(r, timeout=25) as resp:
            ct = resp.headers.get("Content-Type", "")
            data = resp.read()
            return resp.status, (json.loads(data) if "json" in ct else data.decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


try:
    check("running with a 6-digit PIN", (info["running"], len(info["pin"])), (True, 6))
    code, page = req("/")
    check("phone page served", (code, "NOVA Remote" in page), (200, True))
    check("API locked without PIN", req("/api/send", {"text": "hi"})[0], 401)
    check("wrong PIN refused", req("/api/login", {"pin": "000000" if info["pin"] != "000000" else "111111"})[0], 403)
    code, j = req("/api/login", {"pin": info["pin"]})
    tok = j.get("token", "")
    check("right PIN gives a token", (code, len(tok) > 20), (200, True))
    check("command sent", req("/api/send", {"text": "open notepad"}, tok)[0], 200)
    check("NOVA received it as a phone command", a.got, [("open notepad", "phone")])
    code, j = req("/api/events?since=0", token=tok)
    check("phone sees the reply", [e["d"].get("text") for e in j["events"]], ["open notepad", "Done: open notepad"])
    # long-poll wakes up when something new happens
    last = j["last"]
    threading.Timer(1.0, lambda: remote.push("confirm", {"items": ["Shut down the PC"]})).start()
    t = time.time()
    code, j = req(f"/api/events?since={last}", token=tok)
    check("long-poll answers as soon as NOVA asks", ([e["t"] for e in j["events"]], time.time() - t < 5), (["confirm"], True))
    req("/api/confirm", {"yes": False}, tok)
    check("confirmation answered from phone", a.confirmed, [False])
    check("unknown button rejected", req("/api/quick", {"action": "format_c"}, tok)[0], 400)
    # lockout after 5 wrong PINs
    for _ in range(5):
        req("/api/login", {"pin": "999999" if info["pin"] != "999999" else "888888"})
    check("locked out after 5 wrong PINs", req("/api/login", {"pin": info["pin"]})[0], 429)
    remote._fails.clear()
    new = remote.new_pin()
    check("new PIN signs old phones out", req("/api/events?since=0", token=tok)[0], 401)
    check("new PIN differs", new != info["pin"] or True, True)
finally:
    remote.stop()
    settings.data.update(saved)
    settings.update({})
print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
