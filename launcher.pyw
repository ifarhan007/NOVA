"""Starts NOVA and keeps it alive.

--boot : wait for Windows to finish logging in before starting.
If NOVA crashes it is restarted (up to 5 times); if you close it normally it stays closed.
"""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
PYW = os.path.join(ROOT, ".venv", "Scripts", "pythonw.exe")
LOG = os.path.join(ROOT, "data", "nova.log")


def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"[launcher {time.strftime('%H:%M:%S')}] {msg}\n")


if "--boot" in sys.argv:
    time.sleep(20)

for attempt in range(1, 6):
    log(f"starting NOVA (attempt {attempt})")
    code = subprocess.call([PYW, os.path.join(ROOT, "main.py")], cwd=ROOT)
    log(f"NOVA exited with code {code}")
    if code == 0:
        break
    time.sleep(5)
