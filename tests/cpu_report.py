"""NOVA's CPU use per part over N seconds, plus whether its window responds.
Run: .venv\\Scripts\\python.exe tests\\cpu_report.py [seconds]"""
import ctypes
import sys
import time

import psutil
from ram_report import parts  # noqa: F401  (same grouping rules)


def groups():
    out = {}
    main = [p for p in psutil.process_iter(["cmdline"]) if "main.py" in " ".join(p.info["cmdline"] or [])
            and "Python312" in " ".join(p.info["cmdline"] or [])]
    for m in main:
        out.setdefault("NOVA python", []).append(m)
        for k in m.children(recursive=True):
            if k.name().lower().startswith("msedgewebview2"):
                out.setdefault("UI window (WebView2)", []).append(k)
    for p in psutil.process_iter(["name", "cmdline"]):
        n = (p.info["name"] or "").lower()
        if n.startswith("ollama"):
            key = "AI brain runner" if "runner" in " ".join(p.info["cmdline"] or []) else "Ollama server"
            out.setdefault(key, []).append(p)
    return out


secs = float(sys.argv[1]) if len(sys.argv) > 1 else 20
g = groups()
for ps in g.values():
    for p in ps:
        try:
            p.cpu_percent(None)
        except Exception:
            pass
psutil.cpu_percent(None)
time.sleep(secs)
ncpu = psutil.cpu_count()
for k, ps in g.items():
    tot = 0.0
    for p in ps:
        try:
            tot += p.cpu_percent(None)
        except Exception:
            pass
    print(f"{k:24} {tot / ncpu:5.1f}% of the whole CPU")
print(f"{'whole PC':24} {psutil.cpu_percent(None):5.1f}%")
u = ctypes.windll.user32
h = u.FindWindowW(None, "NOVA")
print("window:", "not found" if not h else ("NOT RESPONDING" if u.IsHungAppWindow(h) else "responsive"),
      "| minimized" if h and u.IsIconic(h) else "| visible" if h else "")
