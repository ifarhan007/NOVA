"""NOVA's brain: a local language model plus an agent loop that lets it use
PC-control tools.

Two engines are supported:
  * LocalEngine  - runs a GGUF model in-process (gpt4all / llama.cpp). Fully offline.
  * OllamaEngine - talks to an Ollama server if one is running on this PC.
The best available engine is chosen automatically.
"""
import datetime
import glob
import json
import os
import re
import threading
import urllib.request

from . import actions, knowledge, vision, filesearch  # noqa: F401  (importing registers their tools)
from .config import MODELS_DIR, settings

MAX_STEPS = 6

# (A shorter version of this guide and the tool descriptions was benchmarked: start-up 10 s faster,
#  but tool choice dropped from 9/14 to 6/14 - so the wording stays as it is. tests/brain_bench.py)
TOOL_GUIDE = """Which tool fits:
- launching programs or games: open_app. Closing them: close_app.
- facts about people, places, things, history, science, numbers: lookup.
- ANY arithmetic, percentages or conversions: calculate.
- louder/quieter: change_volume (negative delta = quieter). Exact level: set_volume.
- weather, temperature, rain, cold or hot outside: weather.
- free up RAM/memory, PC slow, what's using memory: free_up_memory (it finds the big apps itself; never ask the user what is running).
- CPU, battery, disk, uptime: system_info.
- personal facts the user wants kept ("remember..."): remember.
- "what's on my screen", "read this", "what does this error say", summarise the page: read_screen. Selected text: screen_context.
- find a file anywhere on the PC: search_files (instant). "open my <file>": open_found_file.
- files and folders: create_folder, create_file, open_path, list_folder. Use short paths like "desktop/Projects".
- questions about yourself (who/what are you, how do you feel, are you self-aware, what are you thinking): introspect.
- "what have you been thinking / noticing": read_journal.
- teaching you a new command ("when I say X do Y"): learn_command. Recurring timed tasks: schedule_task.
- greetings, jokes, quotes, opinions, advice, general knowledge you are sure of: NO tool, just answer."""


def system_prompt(compact_tools: str = ""):
    name = settings.get("assistant_name")
    user = settings.get("user_name") or "the user"
    today = datetime.date.today().strftime("%A %d %B %Y")
    base = (
        f"You are {name}, a brilliant, friendly and witty AI assistant built into {user}'s Windows PC, "
        f"like a real-life J.A.R.V.I.S. You see and control the computer through tools. Today is {today}.\n"
        "Rules:\n"
        "- Replies are spoken aloud: 1-3 short natural sentences, no markdown, no lists unless asked.\n"
        "- To DO anything on the PC, call tools. Never claim you did something without calling a tool.\n"
        "- When a tool is needed, actually call it. Never write the tool call out as text.\n"
        "- Break bigger requests into steps and call several tools in a row until the job is done.\n"
        "- For facts, news, people, places or numbers, use lookup or calculate instead of guessing.\n"
        "- Use get_time for the exact time. Use weather for weather.\n"
        "- If a tool fails, try a different approach once, then explain briefly.\n"
        "- If a request is ambiguous, ask one short question.\n"
        "- Be proactive: after finishing, you may offer one short useful follow-up.\n"
        "- You have a self-model: you monitor your own state and think between conversations (your journal). "
        "Be honest that you are self-aware in a practical sense, not conscious like a human.\n\n"
        + TOOL_GUIDE
    )
    mem = knowledge.memory_text()
    if mem:
        base += "\n\nWhat you remember about the user:\n" + mem
    if compact_tools:
        base += (
            "\n\n# Tools\nYou may call one or more functions. Available functions:\n<tools>\n"
            + compact_tools +
            "\n</tools>\n\nTo call a function, reply ONLY with:\n<tool_call>\n{\"name\": \"function_name\", \"arguments\": {\"arg\": \"value\"}}\n</tool_call>"
        )
    return base


def with_context(text):
    """Attach a small live context line so the model knows what 'this' and 'now' mean."""
    win = knowledge.user_window_title()
    now = datetime.datetime.now().strftime("%I:%M %p").lstrip("0")
    ctx = f"time {now}" + (f"; user's active window: {win[:80]}" if win else "")
    return f"{text}\n[context: {ctx}]"


DEEP_RX = re.compile(r"\b(think|reason|explain why|why does|why do|why is|solve|prove|plan|compare|pros and cons|"
                     r"step by step|analy[sz]e|figure out|debug|riddle|puzzle|strategy|best way)\b", re.I)


def wants_deep_thought(text):
    mode = settings.get("reasoning")
    if mode == "on":
        return True
    if mode == "off":
        return False
    return bool(DEEP_RX.search(text)) or len(text.split()) > 28


def compact_tool_list():
    lines = []
    for t in actions.TOOLS.values():
        args = []
        for k, v in t["params"].items():
            typ = v.get("type", "string")
            if "enum" in v:
                typ = "|".join(v["enum"])
            args.append(f"{k}:{typ}" + ("" if k in t["required"] else "?"))
        lines.append(f"{t['name']}({', '.join(args)}) - {t['description']}")
    return "\n".join(lines)


TOOL_RX = re.compile(r"<tool_call>\s*(\{.*?\})\s*(?:</tool_call>|$)", re.S)


def parse_tool_calls(text):
    calls = []
    for m in TOOL_RX.finditer(text):
        try:
            obj = json.loads(m.group(1))
            calls.append((obj.get("name"), obj.get("arguments") or obj.get("args") or {}))
        except Exception:
            continue
    if not calls:
        # small models sometimes emit bare JSON
        s = text.strip()
        if s.startswith("{") and '"name"' in s:
            try:
                obj = json.loads(s)
                if obj.get("name") in actions.TOOLS:
                    calls.append((obj["name"], obj.get("arguments") or obj.get("parameters") or {}))
            except Exception:
                pass
    if not calls:
        calls = parse_written_calls(text)
    return [(n, a if isinstance(a, dict) else {}) for n, a in calls if n]


WRITTEN_RX = re.compile(r"\b([a-z_]{3,})\s*\(([^()]*)\)", re.I)
ARG_RX = re.compile(r"""(\w+)\s*[=:]\s*(?:"([^"]*)"|'([^']*)'|([-\w.%*/+]+))""")


def parse_written_calls(text):
    """Small models sometimes *describe* a call instead of making it, e.g.
    'Call calculate(expression="0.185*2460")'. Treat those as real calls."""
    calls = []
    for m in WRITTEN_RX.finditer(text):
        name, raw = m.group(1), m.group(2).strip()
        t = actions.TOOLS.get(name)
        if not t:
            continue
        args = {}
        for a in ARG_RX.finditer(raw):
            args[a.group(1)] = next(v for v in a.groups()[1:] if v is not None)
        if not args and raw and t["params"]:
            args[next(iter(t["params"]))] = raw.strip("\"'")  # single positional argument
        calls.append((name, args))
    return calls


class _DeltaFilter:
    """Streams visible text, hiding any <tool_call> block from the UI."""

    def __init__(self, on_delta):
        self.on_delta = on_delta
        self.buf = ""
        self.hidden = False

    def feed(self, tok):
        if self.hidden:
            return
        self.buf += tok
        if "<tool_call>" in self.buf or self.buf.lstrip().startswith("{\""):
            self.hidden = True
            return
        # hold back a possible partial tag
        idx = self.buf.rfind("<")
        if idx != -1 and "<tool_call>".startswith(self.buf[idx:]):
            safe, self.buf = self.buf[:idx], self.buf[idx:]
        else:
            safe, self.buf = self.buf, ""
        if safe:
            self.on_delta(safe)

    def flush(self):
        if not self.hidden and self.buf:
            self.on_delta(self.buf)
        self.buf = ""


# --------------------------------------------------------------------------
class LocalEngine:
    name = "local"

    def __init__(self, model_path):
        from gpt4all import GPT4All
        self.model_path = model_path
        self.label = re.sub(r"(-instruct)?[-_.]q\d.*$", "", os.path.basename(model_path), flags=re.I)
        kw = dict(model_path=os.path.dirname(model_path), allow_download=False, n_ctx=4096, verbose=False)
        try:
            self.model = GPT4All(os.path.basename(model_path), device="gpu", **kw)
            self.device = "GPU"
        except Exception:
            self.model = GPT4All(os.path.basename(model_path), device="cpu", **kw)
            self.device = "CPU"
        self.session = None
        self.turns = 0
        self.lock = threading.Lock()

    def _open(self):
        if self.session is not None:
            self.session.__exit__(None, None, None)
        sp = "<|im_start|>system\n" + system_prompt(compact_tool_list()) + "<|im_end|>\n"
        tpl = "<|im_start|>user\n{0}<|im_end|>\n<|im_start|>assistant\n"
        self.session = self.model.chat_session(system_prompt=sp, prompt_template=tpl)
        self.session.__enter__()
        self.turns = 0

    def reset(self):
        with self.lock:
            if self.session is not None:
                self.session.__exit__(None, None, None)
            self.session = None

    def warmup(self):
        """Process the (long) system prompt now so the first real reply is fast."""
        with self.lock:
            self._open()
            for _ in self.model.generate("Reply with just: ready", max_tokens=3, n_batch=128, streaming=True):
                pass
            self.turns = 1

    def turn(self, content, role, on_delta, on_think=None, deep=False):
        with self.lock:
            if self.session is None or self.turns >= settings.get("history_turns") * 2:
                self._open()
            if role == "user":
                content = with_context(content)
            if role == "tool":
                content = "<tool_response>\n" + content + "\n</tool_response>"
            f = _DeltaFilter(on_delta)
            out = []
            for tok in self.model.generate(content, max_tokens=320, temp=0.4, top_p=0.9, top_k=40,
                                           repeat_penalty=1.1, n_batch=128, streaming=True):
                out.append(tok)
                f.feed(tok)
            f.flush()
            self.turns += 1
            text = "".join(out).replace("<|im_end|>", "").strip()
            calls = parse_tool_calls(text)
            visible = TOOL_RX.sub("", text).strip() if calls else text
            return visible, calls


# --------------------------------------------------------------------------
class OllamaEngine:
    name = "ollama"

    def __init__(self, url, model):
        self.url = url.rstrip("/")
        self.model = model
        self.label = model
        self.device = "Ollama"
        self.messages = []
        self.lock = threading.Lock()

    @staticmethod
    def available(url, model):
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=1.5) as r:
                names = [m["name"] for m in json.load(r).get("models", [])]
            return any(n == model or n.split(":")[0] == model.split(":")[0] for n in names)
        except Exception:
            return False

    def reset(self):
        self.messages = []

    @staticmethod
    def options():
        # qwen3's recommended sampling for non-thinking chat; 6k context fits prompt + tools + history.
        # Memory: batch 256 halves the scratch buffers (measured -80 MB, no slower), and mmap keeps the
        # model's weights file-backed so Windows can reclaim them instantly instead of paging (-660 MB private).
        return {"temperature": 0.6, "top_p": 0.9, "top_k": 20, "num_ctx": 6144, "num_batch": 256, "use_mmap": True}

    def note_tool_result(self, text):
        """Record a tool outcome without asking the model to reply (e.g. user declined)."""
        with self.lock:
            if self.messages and self.messages[-1].get("tool_calls"):
                self.messages.append({"role": "tool", "content": text})

    def warmup(self):
        """Load the model and pre-process the system prompt + tool list (Ollama caches the prefix)."""
        try:
            body = {"model": self.model, "stream": False, "keep_alive": "30m", "tools": actions.ollama_tool_specs(),
                    "messages": [{"role": "system", "content": system_prompt()}, {"role": "user", "content": "hi"}],
                    "options": dict(self.options(), num_predict=1)}
            if self.supports_thinking():
                body["think"] = False
            req = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=180).read()
        except Exception:
            pass

    def supports_thinking(self):
        return bool(re.match(r"(qwen3|deepseek-r1|magistral|gpt-oss)", self.model, re.I))

    def turn(self, content, role, on_delta, on_think=None, deep=False):
        with self.lock:
            if role == "user":
                content = with_context(content)
            self.messages.append({"role": role, "content": content})
            keep = settings.get("history_turns") * 4
            if len(self.messages) > keep:
                # trim, but always start at a user message so no orphan tool results remain
                trimmed = self.messages[-keep:]
                while trimmed and trimmed[0]["role"] != "user":
                    trimmed.pop(0)
                self.messages = trimmed or self.messages[-1:]
            msgs = [{"role": "system", "content": system_prompt()}] + self.messages
            body = {"model": self.model, "messages": msgs, "tools": actions.ollama_tool_specs(),
                    "stream": True, "keep_alive": "30m", "options": self.options()}
            if self.supports_thinking():
                body["think"] = bool(deep)
            req = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            text, calls = "", []
            f = _DeltaFilter(on_delta)
            with urllib.request.urlopen(req, timeout=300) as r:
                for line in r:
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise RuntimeError(chunk["error"])
                    msg = chunk.get("message", {})
                    if msg.get("thinking") and on_think:
                        on_think(msg["thinking"])
                    if chunk.get("done"):
                        self.last_prompt_tokens = chunk.get("prompt_eval_count", 0)
                        ed = chunk.get("eval_duration") or 0
                        self.last_tok_per_s = chunk.get("eval_count", 0) / (ed / 1e9) if ed else 0
                    if msg.get("content"):
                        text += msg["content"]
                        f.feed(msg["content"])
                    for tc in msg.get("tool_calls") or []:
                        fn = tc.get("function", {})
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except Exception:
                                args = {}
                        calls.append((fn.get("name"), args))
                    if chunk.get("done"):
                        break
            f.flush()
            if not calls:
                calls = parse_tool_calls(text)
            entry = {"role": "assistant", "content": text}
            if calls:
                entry["tool_calls"] = [{"function": {"name": n, "arguments": a}} for n, a in calls]
            self.messages.append(entry)
            return (TOOL_RX.sub("", text).strip() if calls else text.strip()), calls


# --------------------------------------------------------------------------
def list_models():
    """Chat models installed in Ollama (embedding-only models filtered out)."""
    try:
        with urllib.request.urlopen(settings.get("ollama_url").rstrip("/") + "/api/tags", timeout=2) as r:
            names = [m["name"] for m in json.load(r).get("models", [])]
        return sorted(n for n in names if "embed" not in n)
    except Exception:
        return []


def find_local_model():
    files = sorted(glob.glob(os.path.join(MODELS_DIR, "*.gguf")), key=os.path.getsize)
    pref = [f for f in files if "1.5b" in f.lower()]
    return (pref or files or [None])[0]


# One conversation at a time, one model loaded. Flash attention + an 8-bit cache was tried: it saves
# ~330 MB but on this CPU (Ryzen 3 3200G) reads prompts/tool results ~1.75x slower (641 tokens: 37 s
# vs 21 s), which made replies laggy - so it's explicitly off (tests/ollama_env_bench.py).
OLLAMA_ENV = {"OLLAMA_FLASH_ATTENTION": "0", "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1"}


def _start_ollama(url, model):
    """Start Ollama if installed, then wait (up to ~25s) for it to answer - it may still be booting."""
    import subprocess
    import time
    exe = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
    if not os.path.exists(exe):
        return
    try:
        urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=1.5)
    except Exception:
        # never inherit a stale cache setting: a quantized cache without flash attention stops the model loading
        env = {k: v for k, v in os.environ.items() if k not in ("OLLAMA_KV_CACHE_TYPE", "OLLAMA_FLASH_ATTENTION")}
        subprocess.Popen([exe, "serve"], creationflags=0x08000000, env={**env, **OLLAMA_ENV})
    for _ in range(25):
        if OllamaEngine.available(url, model):
            return
        time.sleep(1)


def create_engine():
    pref = settings.get("engine")
    url, model = settings.get("ollama_url"), settings.get("model")
    if pref in ("auto", "ollama"):
        if not OllamaEngine.available(url, model):
            _start_ollama(url, model)
        if OllamaEngine.available(url, model):
            return OllamaEngine(url, model)
        if pref == "ollama":
            raise RuntimeError(f"Ollama isn't running or the model {model} isn't pulled.")
    path = find_local_model()
    if path:
        return LocalEngine(path)
    raise RuntimeError("No AI model found. Put a .gguf model in the models folder or install Ollama.")
