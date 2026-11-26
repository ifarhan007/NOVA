"""Benchmark Ollama models as NOVA's brain: does it pick the right tool, and how fast?
Usage: .venv\\Scripts\\python.exe tests\\brain_bench.py qwen3:1.7b qwen2.5:1.5b ..."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova.brain import OllamaEngine  # noqa: E402
from nova.config import settings  # noqa: E402
from nova.core import PROMISE_RX  # noqa: E402

# (request, expected first tool or None for a direct answer, required arg check)
CASES = [
    ("Could you launch spotify for me", "open_app", lambda a: "spotify" in str(a).lower()),
    ("how tall is mount everest", "lookup", lambda a: "everest" in str(a).lower()),
    ("what is 18.5 percent of 2,460", "calculate", lambda a: "2460" in str(a).replace(",", "") or "2,460" in str(a)),
    ("I need it a bit quieter in here", "change_volume", lambda a: int(a.get("delta", 0)) < 0),
    ("make a folder on my desktop called Projects", "create_folder", lambda a: "projects" in str(a).lower()),
    ("Remember that my favourite game is Valorant", "remember", lambda a: "valorant" in str(a).lower()),
    ("is it cold outside right now?", "weather", lambda a: True),
    ("what's eating my RAM", "free_up_memory", lambda a: True),
    ("how are you doing today?", None, None),
    ("give me a one-line motivational quote", None, None),
    ("what does the error on my screen say?", "read_screen", lambda a: True),
    ("where is my resume file?", "search_files", lambda a: "resume" in str(a).lower()),
    ("find the photos I took this week", "search_files", lambda a: True),
    ("open the project report pdf", "open_found_file", lambda a: "report" in str(a).lower()),
]


def run(model):
    eng = OllamaEngine(settings.get("ollama_url"), model)
    t0 = time.time()
    eng.warmup()
    load = time.time() - t0
    score, times = 0, []
    print(f"\n=== {model}  (load + prompt warm-up {load:.1f}s)")
    for q, want, check in CASES:
        eng.reset()
        t0 = time.time()
        try:
            text, calls = eng.turn(q, "user", lambda d: None)
            if not calls and PROMISE_RX.search(text):  # same one-time nudge NOVA's core applies
                text, calls = eng.turn("[system] You said you would do that but did not call a tool. Call the right "
                                       "tool now. If no tool is needed, give the final answer.", "user", lambda d: None)
        except Exception as e:
            print(f"  ERROR {q!r}: {e}")
            continue
        dt = time.time() - t0
        times.append(dt)
        got = calls[0][0] if calls else None
        args = calls[0][1] if calls else {}
        ok = got == want and (check is None or check(args))
        score += ok
        print(f"  {'OK ' if ok else 'BAD'} {dt:5.1f}s {getattr(eng, 'last_tok_per_s', 0):4.1f}t/s {q!r:45} -> {got}({args}) {'' if calls else repr(text[:70])}")
    print(f"  SCORE {score}/{len(CASES)}   avg {sum(times) / max(1, len(times)):.1f}s/turn")
    return score


if __name__ == "__main__":
    for m in sys.argv[1:]:
        run(m)
