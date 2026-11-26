"""Tries Ollama load options and reports the brain's memory and speed for each.
Run: .venv\\Scripts\\python.exe tests\\brain_opts.py"""
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import actions, brain  # noqa: E402
from ram_report import parts  # noqa: E402

URL = "http://127.0.0.1:11434/api/chat"


def chat(opts, q, keep="30m"):
    body = {"model": "qwen3:1.7b", "stream": False, "keep_alive": keep, "think": False, "tools": actions.ollama_tool_specs(),
            "messages": [{"role": "system", "content": brain.system_prompt()}, {"role": "user", "content": q}],
            "options": opts}
    t0 = time.time()
    r = json.load(urllib.request.urlopen(urllib.request.Request(URL, data=json.dumps(body).encode(),
                                                                headers={"Content-Type": "application/json"}), timeout=600))
    return r, time.time() - t0


base = {"temperature": 0.6, "top_p": 0.9, "top_k": 20, "num_ctx": 6144}
configs = [("current", {}), ("batch 256", {"num_batch": 256}), ("batch 128", {"num_batch": 128}),
           ("batch 128 + mmap", {"num_batch": 128, "use_mmap": True})]
for name in (sys.argv[1:] or [c[0] for c in configs]):
    extra = dict(configs)[name]
    opts = dict(base, **extra)
    chat(opts, "hi", keep=0)  # unload so the new options take effect
    time.sleep(3)
    r, load = chat(dict(opts, num_predict=1), "hi")
    ws, pr, _ = parts().get("AI brain (model runner)", [0, 0, 0])
    r, t = chat(dict(opts, num_predict=40), "Tell me three facts about the moon in one paragraph.")
    pe = r.get("prompt_eval_duration", 0) / 1e9
    tps = r.get("eval_count", 0) / (r.get("eval_duration", 1) / 1e9)
    print(f"{name:18} load {load:5.1f}s  RAM working set {ws / 2**20:5.0f} MB  private {pr / 2**20:5.0f} MB  "
          f"| new prompt {pe:4.1f}s  speed {tps:4.1f} tok/s", flush=True)
