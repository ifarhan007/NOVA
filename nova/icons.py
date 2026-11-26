"""Real app icons for the Apps menu.

Uses the Windows Shell (IShellItemImageFactory), the same API File Explorer uses, so
shortcuts, Store-app links and .url game shortcuts all get their proper icon, with
transparency and without the little shortcut arrow. Icons are cached as PNG files in
ui/icons so the UI loads them instantly afterwards.
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import os
import threading

from .config import ROOT

ICON_DIR = os.path.join(ROOT, "ui", "icons")
os.makedirs(ICON_DIR, exist_ok=True)
SIZE_PX = 48

_lock = threading.Lock()


def icon_name(path):
    try:
        mt = int(os.path.getmtime(path))
    except OSError:
        mt = 0
    return hashlib.md5(f"{path}|{mt}".encode("utf-8")).hexdigest()[:16] + ".png"


def cached_icon(path):
    """URL (relative to the UI) of a cached icon, or None if not extracted yet."""
    n = icon_name(path)
    return "icons/" + n if os.path.exists(os.path.join(ICON_DIR, n)) else None


def _setup():
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

    class IShellItemImageFactory(IUnknown):
        _iid_ = GUID("{bcc18b79-ba16-442f-80c4-8a59c30c463b}")
        _methods_ = [COMMETHOD([], HRESULT, "GetImage",
                               (["in"], SIZE, "size"), (["in"], ctypes.c_int, "flags"),
                               (["out"], ctypes.POINTER(wt.HBITMAP), "phbm"))]

    create = ctypes.windll.shell32.SHCreateItemFromParsingName
    create.argtypes = [wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(GUID),
                       ctypes.POINTER(ctypes.POINTER(IShellItemImageFactory))]
    create.restype = HRESULT
    return comtypes, SIZE, IShellItemImageFactory, create


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class BITMAP(ctypes.Structure):
    _fields_ = [("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long), ("bmHeight", ctypes.c_long),
                ("bmWidthBytes", ctypes.c_long), ("bmPlanes", wt.WORD), ("bmBitsPixel", wt.WORD),
                ("bmBits", ctypes.c_void_p)]


_gdi = ctypes.WinDLL("gdi32")
_user = ctypes.WinDLL("user32")
# 64-bit handles must be declared, or ctypes truncates/overflows them
_gdi.GetObjectW.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p]
_gdi.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
_gdi.DeleteObject.argtypes = [wt.HANDLE]
_user.GetDC.argtypes = [wt.HWND]
_user.GetDC.restype = wt.HDC
_user.ReleaseDC.argtypes = [wt.HWND, wt.HDC]


def _hbitmap_to_png(hbm, out_path, size=SIZE_PX, crop=True):
    from PIL import Image
    gdi = _gdi
    bm = BITMAP()
    gdi.GetObjectW(hbm, ctypes.sizeof(bm), ctypes.byref(bm))
    w, h = bm.bmWidth, bm.bmHeight
    bih = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-h,  # top-down
                           biPlanes=1, biBitCount=32, biCompression=0)
    buf = ctypes.create_string_buffer(w * h * 4)
    hdc = _user.GetDC(None)
    try:
        gdi.GetDIBits(hdc, hbm, 0, h, buf, ctypes.byref(bih), 0)
    finally:
        _user.ReleaseDC(None, hdc)
    img = Image.frombuffer("RGBA", (w, h), buf.raw, "raw", "BGRA", 0, 1)
    amin, amax = img.getextrema()[3]
    if amax == 0:  # bitmap without alpha channel: make it opaque
        img.putalpha(255)
    elif amin < 255:
        # the shell returns premultiplied alpha; un-premultiply so edges aren't dark
        px = img.load()
        for y in range(h):
            for x in range(w):
                r, g, b, a = px[x, y]
                if 0 < a < 255:
                    px[x, y] = (min(255, r * 255 // a), min(255, g * 255 // a), min(255, b * 255 // a), a)
    if crop:
        bbox = img.getbbox()
        if bbox:
            img = img.crop(bbox)  # trim empty padding so small icons fill the tile
    img.thumbnail((size, size))
    img.save(out_path)


ICON_ONLY, BIGGER_OK = 0x4, 0x1

# --- files & folders -------------------------------------------------------
THUMB_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".ico",
             ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v"}
OWN_ICON_EXT = {".exe", ".lnk", ".url", ".msc", ".cpl", ".scr", ".appref-ms"}
THUMB_PX = 96


def file_icon_job(path, is_dir):
    """(cache file name, source path, shell flags, size, crop) for a file-browser entry."""
    ext = os.path.splitext(path)[1].lower()
    if is_dir or ext in OWN_ICON_EXT:  # folders (Desktop, Downloads...) and programs have their own icons
        return icon_name(path), path, ICON_ONLY | BIGGER_OK, SIZE_PX, True
    if ext in THUMB_EXT:  # real picture / video thumbnails
        return "t_" + icon_name(path), path, BIGGER_OK, THUMB_PX, False
    # everything else shares one icon per file type
    key = hashlib.md5(("ext:" + (ext or "(none)")).encode()).hexdigest()[:16] + ".png"
    return key, path, ICON_ONLY | BIGGER_OK, SIZE_PX, True


def cached_file_icon(path, is_dir):
    n = file_icon_job(path, is_dir)[0]
    return "icons/" + n if os.path.exists(os.path.join(ICON_DIR, n)) else None


# --- extraction ---------------------------------------------------------------
def _run_jobs(jobs):
    """jobs: iterable of (name, path, flags, size, crop). Skips names already cached."""
    seen, todo = set(), []
    for j in jobs:
        if j[0] not in seen and not os.path.exists(os.path.join(ICON_DIR, j[0])):
            seen.add(j[0])
            todo.append(j)
    if not todo:
        return 0
    made = 0
    with _lock:
        comtypes, SIZE, IFactory, create = _setup()
        comtypes.CoInitialize()
        try:
            for name, p, flags, size, crop in todo:
                try:
                    fac = ctypes.POINTER(IFactory)()
                    create(p, None, ctypes.byref(IFactory._iid_), ctypes.byref(fac))
                    hbm = fac.GetImage(SIZE(size * 2, size * 2), flags)
                    try:
                        _hbitmap_to_png(hbm, os.path.join(ICON_DIR, name), size, crop)
                        made += 1
                    finally:
                        _gdi.DeleteObject(hbm)
                except Exception:
                    continue
        finally:
            comtypes.CoUninitialize()
    return made


def extract(paths, on_done=None):
    """App shortcuts -> icons (used by the Apps menu)."""
    made = _run_jobs((icon_name(p), p, ICON_ONLY | BIGGER_OK, SIZE_PX, True) for p in paths)
    if on_done and made:
        on_done()
    return made


def extract_async(paths, on_done=None):
    threading.Thread(target=extract, args=(list(paths), on_done), daemon=True, name="icons").start()


_file_busy = set()


def extract_files_async(items, on_done=None):
    """items: [(path, is_dir)] from one folder. Icons first (fast), then thumbnails."""
    jobs = [file_icon_job(p, d) for p, d in items]
    jobs.sort(key=lambda j: j[0].startswith("t_"))
    key = tuple(sorted(j[0] for j in jobs))
    if key in _file_busy:
        return
    _file_busy.add(key)

    def run():
        try:
            if _run_jobs(jobs) and on_done:
                on_done()
        finally:
            _file_busy.discard(key)
    threading.Thread(target=run, daemon=True, name="file-icons").start()
