"""Time file-icon and thumbnail extraction on real folders."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import actions, icons  # noqa: E402

for folder in ("home", "downloads", "pictures", "desktop"):
    d = actions.list_dir(folder)
    items = [(i["path"], i["dir"]) for i in d["items"]][:500]
    done = threading.Event()
    t0 = time.time()
    icons.extract_files_async(items, on_done=done.set)
    done.wait(120)
    have = sum(1 for p, isd in items if icons.cached_file_icon(p, isd))
    thumbs = sum(1 for p, isd in items if (icons.cached_file_icon(p, isd) or "").startswith("icons/t_"))
    print(f"{d['path']}: {len(items)} items, {have} with icons ({thumbs} thumbnails) in {time.time() - t0:.1f}s")
