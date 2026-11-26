"""Measures the brain's RAM and speed with NOVA's real prompt/tools. Run: .venv\\Scripts\\python.exe tests\\brain_mem.py"""
import os
import sys
import time

import psutil

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova.brain import OllamaEngine  # noqa: E402
from nova.config import settings  # noqa: E402


def brain_mb():
    """Memory of Ollama's model runner (the process that actually holds the model)."""
    tot = 0
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            n = (p.info["name"] or "").lower()
            cmd = " ".join(p.info["cmdline"] or []).lower()
            if "llama" in n or (n.startswith("ollama") and "runner" in cmd):
                tot += p.memory_info().rss
        except Exception:
            pass
    return tot / 2**20


eng = OllamaEngine(settings.get("ollama_url"), settings.get("model"))
t0 = time.time()
eng.warmup()
print(f"load + prompt: {time.time() - t0:.1f}s   brain RAM: {brain_mb():.0f} MB")
speeds, firsts = [], []
for q in ["how are you doing today?", "give me a one-line motivational quote", "what can you do for me?"]:
    eng.reset()
    t0, first = time.time(), []
    eng.turn(q, "user", lambda d: first or first.append(time.time() - t0))
    speeds.append(eng.last_tok_per_s)
    firsts.append(first[0] if first else time.time() - t0)
print(f"speed: {sum(speeds) / len(speeds):.1f} tok/s   first word after: {sum(firsts) / len(firsts):.1f}s"
      f"   brain RAM now: {brain_mb():.0f} MB   free RAM: {psutil.virtual_memory().available / 2**30:.1f} GB")
