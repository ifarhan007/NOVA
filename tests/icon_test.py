"""Extract icons for every app NOVA found and report how many worked."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nova import actions, icons  # noqa: E402

apps = actions.list_apps()
t0 = time.time()
made = icons.extract([a["path"] for a in apps])
have = [a for a in apps if icons.cached_icon(a["path"])]
print(f"{len(apps)} apps, {made} icons extracted in {time.time() - t0:.1f}s, {len(have)} cached total")
print("missing:", [a["name"] for a in apps if not icons.cached_icon(a["path"])][:20])
