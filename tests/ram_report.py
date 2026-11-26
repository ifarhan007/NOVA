"""NOVA's total memory, per part. Run: .venv\\Scripts\\python.exe tests\\ram_report.py
Private = memory only NOVA can use (what really costs RAM); working set includes shared/file-backed pages."""
import psutil


def parts():
    out = {}
    procs = list(psutil.process_iter(["pid", "ppid", "name", "cmdline"]))
    main = [p for p in procs if "main.py" in " ".join(p.info["cmdline"] or []) and "Python312" in " ".join(p.info["cmdline"] or [])]
    main_pids = {p.pid for p in main}

    def kids(pid):
        try:
            return psutil.Process(pid).children(recursive=True)
        except Exception:
            return []
    for p in procs:
        n = (p.info["name"] or "").lower()
        cmd = " ".join(p.info["cmdline"] or []).lower()
        if p.pid in main_pids:
            key = "NOVA python"
        elif n.startswith("msedgewebview2") and any(p.pid == k.pid for m in main_pids for k in kids(m)):
            key = "UI window (WebView2)"
        elif n.startswith("ollama") and "runner" in cmd or "llama" in n:
            key = "AI brain (model runner)"
        elif n.startswith("ollama"):
            key = "Ollama server"
        elif "launcher.pyw" in cmd:
            key = "launcher"
        else:
            continue
        try:
            m = p.memory_full_info()
            ws, priv = m.rss, getattr(m, "private", m.uss)
        except Exception:
            mi = p.memory_info()
            ws, priv = mi.rss, getattr(mi, "private", mi.rss)
        a = out.setdefault(key, [0, 0, 0])
        a[0] += ws
        a[1] += priv
        a[2] += 1
    return out


if __name__ == "__main__":
    tot_ws = tot_pr = 0
    for k, (ws, pr, n) in sorted(parts().items(), key=lambda x: -x[1][0]):
        print(f"{k:26} {n:2} proc  working set {ws / 2**20:6.0f} MB   private {pr / 2**20:6.0f} MB")
        tot_ws += ws
        tot_pr += pr
    print(f"{'TOTAL':26}          working set {tot_ws / 2**20:6.0f} MB   private {tot_pr / 2**20:6.0f} MB")
    vm = psutil.virtual_memory()
    print(f"PC: {vm.percent}% used, {vm.available / 2**30:.1f} GB free of {vm.total / 2**30:.1f} GB")
