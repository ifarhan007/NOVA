"""Restarts Ollama with different server settings and measures reading (prompt) and writing speed.
Restores NOVA's normal settings at the end. Run: .venv\\Scripts\\python.exe tests\\ollama_env_bench.py"""
import json
import os
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import actions, brain  # noqa: E402

EXE = os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Ollama", "ollama.exe")
URL = "http://127.0.0.1:11434"


def restart(env):
    subprocess.run(["taskkill", "/F", "/IM", "ollama.exe"], capture_output=True)
    subprocess.run(["taskkill", "/F", "/IM", "llama-server.exe"], capture_output=True)
    time.sleep(2)
    e = {k: v for k, v in os.environ.items() if not k.startswith("OLLAMA_")}
    e.update(env)
    subprocess.Popen([EXE, "serve"], env=e, creationflags=0x08000000)
    for _ in range(30):
        try:
            urllib.request.urlopen(URL + "/api/version", timeout=1)
            return
        except Exception:
            time.sleep(1)


def chat(opts, q="hi", n=1):
    body = {"model": "qwen3:1.7b", "stream": False, "keep_alive": "30m", "think": False, "tools": actions.ollama_tool_specs(),
            "messages": [{"role": "system", "content": brain.system_prompt()}, {"role": "user", "content": q}],
            "options": dict(opts, num_predict=n)}
    return json.load(urllib.request.urlopen(urllib.request.Request(URL + "/api/chat", data=json.dumps(body).encode(),
                                                                   headers={"Content-Type": "application/json"}), timeout=900))


opts = brain.OllamaEngine.options()
LONG = "Here is a tool result to summarise: " + " ".join(f"process{i}.exe uses {i*7} MB," for i in range(60))
tests = {
    "flash + 8-bit, batch 512": dict(brain.OLLAMA_ENV, _batch=512),
    "no flash 16-bit, batch 512": {"OLLAMA_FLASH_ATTENTION": "0", "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1", "_batch": 512},
    "flash + 8-bit cache (now)": dict(brain.OLLAMA_ENV),
    "no flash, 16-bit cache": {"OLLAMA_FLASH_ATTENTION": "0", "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1"},
    "flash, 16-bit cache": {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1"},
}
for name in (sys.argv[1:] or list(tests)):
    env = dict(tests[name]); b = env.pop("_batch", None)
    o = dict(opts, num_batch=b) if b else opts
    restart(env)
    r = chat(o)
    cold = r["prompt_eval_count"] / (r["prompt_eval_duration"] / 1e9)
    r2 = chat(o, "Tell me three facts about the moon in one short paragraph.", 60)
    r3 = chat(o, LONG, 1)
    turn = r3["prompt_eval_count"] - r["prompt_eval_count"]
    tr = r3["prompt_eval_duration"] / 1e9
    gen = r2["eval_count"] / (r2["eval_duration"] / 1e9)
    print(f"{name:28} start-up {r['total_duration'] / 1e9:5.1f}s  reading {cold:4.0f} tok/s  writing {gen:4.1f} tok/s  | {turn}-token tool result read in {tr:4.1f}s", flush=True)
restart(brain.OLLAMA_ENV)  # back to NOVA's settings
print("restored NOVA's Ollama settings")
