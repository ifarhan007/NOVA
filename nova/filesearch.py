"""Instant file search: a small index of your files' names (SQLite on disk, a few MB),
built in the background at idle priority and refreshed every couple of hours.

Indexed: your user folders on C: (Desktop, Documents, Downloads, Pictures, Music, Videos, OneDrive)
and every other fixed drive (D:, E: ...). Skipped: Windows, Program Files, AppData, caches,
Python environments, node_modules, .git and the Recycle Bin. Only names, sizes and dates are stored,
never file contents.
"""
import ctypes
import datetime
import os
import sqlite3
import string
import threading
import time

from .actions import HOME, _expand, tool
from .config import DATA_DIR

DB = os.path.join(DATA_DIR, "files.db")
REFRESH_HOURS = 2
SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "appdata", "$recycle.bin",
             "system volume information", "recovery", "perflogs", "msocache", "node_modules", "__pycache__",
             ".git", ".svn", ".venv", "venv", "env", ".idea", ".vscode", "site-packages", ".cache", ".gradle",
             ".m2", ".nuget", "cache", "temp", "tmp", "$windows.~bt", "$windows.~ws", "config.msi"}
KINDS = {
    "document": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".ppt", ".pptx", ".md"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".svg", ".tif", ".tiff"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v"},
    "music": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "program": {".exe", ".msi", ".lnk", ".bat"},
}
state = {"ready": False, "indexing": False, "count": 0, "built": 0.0}
_lock = threading.Lock()


def _connect():
    c = sqlite3.connect(DB, timeout=10, check_same_thread=False)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, name TEXT, ext TEXT, folder INT, "
              "size INT, mtime REAL, scan INT)")
    c.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    return c


def roots():
    out = [os.path.join(HOME, x) for x in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos",
                                           "OneDrive")]
    sysdrive = os.environ.get("SystemDrive", "C:").upper()
    for d in string.ascii_uppercase[2:]:
        root = f"{d}:\\"
        if f"{d}:" != sysdrive and ctypes.windll.kernel32.GetDriveTypeW(root) == 3:  # fixed disks only
            out.append(root)
    return [r for r in out if os.path.isdir(r)]


def _own_dirs():
    """NOVA's own caches and models are not 'your files'."""
    from .config import MODELS_DIR, ROOT
    return {os.path.normcase(p) for p in (os.path.join(ROOT, "ui", "icons"), MODELS_DIR, DATA_DIR,
                                           os.path.join(ROOT, ".venv"))}


def _walk(root):
    own = _own_dirs()
    stack = [root]
    while stack:
        d = stack.pop()
        if os.path.normcase(d) in own:
            continue
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        is_dir = e.is_dir(follow_symlinks=False)
                        if is_dir and (e.name.lower() in SKIP_DIRS or e.name.startswith(".")):
                            continue
                        st = e.stat(follow_symlinks=False)
                        yield e.path, e.name, is_dir, st.st_size, st.st_mtime
                        if is_dir:
                            stack.append(e.path)
                    except OSError:
                        continue
        except OSError:
            continue


def build():
    """(Re)index everything. Runs at idle priority with tiny pauses so NOVA stays responsive."""
    with _lock:
        if state["indexing"]:
            return
        state["indexing"] = True
    try:
        ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), -15)  # IDLE
    except Exception:
        pass
    try:
        c = _connect()
        scan = int(time.time())
        batch, n = [], 0
        for root in roots():
            for path, name, is_dir, size, mtime in _walk(root):
                ext = "" if is_dir else os.path.splitext(name)[1].lower()
                batch.append((path, name.lower(), ext, int(is_dir), size, mtime, scan))
                n += 1
                if len(batch) >= 2000:
                    c.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?)", batch)
                    c.commit()
                    batch.clear()
                    time.sleep(0.02)  # let the voice and UI threads run
        if batch:
            c.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?)", batch)
        c.execute("DELETE FROM files WHERE scan < ?", (scan,))  # files that no longer exist
        c.execute("INSERT OR REPLACE INTO meta VALUES ('built', ?)", (str(time.time()),))
        c.commit()
        c.close()
        state.update(ready=True, count=n, built=time.time())
    except Exception as e:
        print("File index error:", e)
    finally:
        state["indexing"] = False


def _maintain():
    try:
        c = _connect()
        row = c.execute("SELECT v FROM meta WHERE k='built'").fetchone()
        state["count"] = c.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        c.close()
        built = float(row[0]) if row else 0.0
        if built and state["count"]:
            state.update(ready=True, built=built)  # yesterday's index is usable straight away
    except Exception:
        built = 0.0
    time.sleep(45)  # let NOVA finish starting up first
    while True:
        if time.time() - state["built"] > REFRESH_HOURS * 3600:
            build()
        time.sleep(600)


def start():
    threading.Thread(target=_maintain, daemon=True, name="file-index").start()


def search(query, kind="", days=0, limit=12):
    words = [w for w in query.lower().replace("*", " ").split() if w]
    if not words and not (kind or days):  # "photos from this week" has no name words, only filters
        return []
    sql, args = "SELECT path, name, folder, size, mtime FROM files WHERE 1=1", []
    for w in words:
        sql += " AND name LIKE ?"
        args.append(f"%{w}%")
    if kind == "folder":
        sql += " AND folder=1"
    elif kind in KINDS:
        exts = sorted(KINDS[kind])
        sql += f" AND ext IN ({','.join('?' * len(exts))})"
        args += exts
    if days:
        sql += " AND mtime >= ?"
        args.append(time.time() - float(days) * 86400)
    q = " ".join(words)
    # best first: exact name, then names starting with the words, then most recently changed
    sql += " ORDER BY (name = ? OR name LIKE ?) DESC, (name LIKE ?) DESC, mtime DESC LIMIT ?"
    args += [q, q + ".%", q + "%", limit]
    c = _connect()
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def _human(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


@tool("search_files", "Find files or folders on this PC by name, instantly. kind: any, document, image, video, music, "
      "archive, program or folder. days: only things changed in the last N days (0 = any time).",
      {"name": {"type": "string", "description": "words from the file name, e.g. 'resume'"},
       "kind": {"type": "string", "enum": ["any", "document", "image", "video", "music", "archive", "program", "folder"]},
       "days": {"type": "number"}}, ["name"])
def search_files(name="", kind="any", days=0):
    name = (name or "").strip()
    if not state["ready"]:
        if not name:
            return "My file index is still being built. Ask me again in a minute."
        from .actions import _search  # index still being built: fall back to a quick folder walk
        found = _search(name)
        return (f"Found {len(found)} (my file index is still being built, so I only checked your main folders): "
                + "; ".join(found)) if found else f"No files matching {name} in your main folders yet."
    rows = search(name, "" if kind == "any" else kind, days)
    what = f"{kind} files" if kind not in ("", "any") else "files"
    if not rows:
        return f"No {what} matching '{name}'." if name else f"No {what} from the last {days:g} days."
    if not name:
        what += f" from the last {days:g} days" if days else ""
    out = []
    for path, _n, folder, size, mtime in rows:
        when = datetime.datetime.fromtimestamp(mtime).strftime("%d %b %Y")
        out.append(f"{path} ({'folder' if folder else _human(size)}, {when})")
    return f"Found {len(rows)} {what}{' (best matches)' if len(rows) >= 12 else ''}:\n" + "\n".join(out)


@tool("open_found_file", "Open the best match for a file name search (after search_files, or when the user says "
      "'open my resume').", {"name": {"type": "string"}, "kind": {"type": "string"}}, ["name"])
def open_found_file(name, kind="any"):
    rows = search(name, "" if kind in ("", "any") else kind, 0, 1) if state["ready"] else []
    if not rows:
        p = _expand(name)
        if os.path.exists(p):
            os.startfile(p)
            return f"Opened {p}."
        return f"I couldn't find a file called {name}."
    os.startfile(rows[0][0])
    return f"Opened {rows[0][0]}."
