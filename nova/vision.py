"""Screen reading: NOVA can read the text in any window or on the whole screen, using the OCR
engine built into Windows (offline, nothing to download, ~0 MB when idle).

  read_screen("window") - the app you were last using, captured even if NOVA is on top of it
  read_screen("screen") - everything on your monitor(s)
"""
import asyncio
import ctypes
import re

from .actions import tool

PW_RENDERFULLCONTENT = 2  # lets PrintWindow capture GPU-drawn apps such as Chrome

# requests that must be answered from what's really on screen
SCREEN_RX = re.compile(
    r"\b(?:on|in) (?:my|the|this) (?:screen|window|page|monitor)\b"
    r"|\bread (?:this|that|it|the screen|my screen|the page|the window|out the)\b"
    r"|\bwhat (?:does|do) (?:this|that|the|these) (?:error|message|popup|pop-up|warning|dialog|window|page|text)s? (?:say|mean)\b"
    r"|\bwhat(?:'s| is) (?:this|that) (?:error|message|popup|pop-up|warning|dialog)\b"
    r"|\b(?:summari[sz]e|translate|explain) (?:this|the|that) (?:page|error|message|window|screen|article|text)\b"
    r"|\bwhat am i looking at\b")


def _capture_window(hwnd):
    """Image of one window's contents, even when another window covers it."""
    import win32gui
    import win32ui
    from PIL import Image
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    if w < 20 or h < 20:
        return None
    hdc = win32gui.GetWindowDC(hwnd)
    mfc = win32ui.CreateDCFromHandle(hdc)
    mem = mfc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    try:
        bmp.CreateCompatibleBitmap(mfc, w, h)
        mem.SelectObject(bmp)
        ok = ctypes.windll.user32.PrintWindow(hwnd, mem.GetSafeHdc(), PW_RENDERFULLCONTENT)
        bits = bmp.GetBitmapBits(True)
        img = Image.frombuffer("RGB", (w, h), bits, "raw", "BGRX", 0, 1)
        return img if ok else None
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC()
        mfc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hdc)


def _capture_screen():
    from PIL import ImageGrab
    return ImageGrab.grab(all_screens=True)


async def _ocr_async(img):
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("no OCR language is installed in Windows")
    # small text reads much better at 2x; stay inside the engine's size limit
    limit = OcrEngine.max_image_dimension
    scale = 2 if max(img.size) * 2 <= limit else 1
    if scale > 1:
        img = img.resize((img.width * scale, img.height * scale))
    if max(img.size) > limit:
        f = limit / max(img.size)
        img = img.resize((int(img.width * f), int(img.height * f)))
    rgba = img.convert("RGBA")
    writer = DataWriter()
    writer.write_bytes(rgba.tobytes())
    bmp = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.RGBA8, rgba.width, rgba.height)
    result = await engine.recognize_async(bmp)
    return "\n".join(line.text for line in result.lines)


def ocr(img):
    return asyncio.run(_ocr_async(img))


def _target_window():
    """The window the user means: the foreground app, or the last one used if NOVA is in front."""
    from .knowledge import _last_user_window, active_window_title
    import win32gui
    hwnd = win32gui.GetForegroundWindow()
    title = active_window_title()
    if not hwnd or title == "NOVA":
        hwnd, title = _last_user_window.get("hwnd"), _last_user_window.get("title")
    return hwnd, title


@tool("read_screen", "Read the text that is visible on the screen (OCR). Use for 'what's on my screen', "
      "'read this', 'what does this error say', 'summarise this page'. what: window (the app the user is using) "
      "or screen (everything).", {"what": {"type": "string", "enum": ["window", "screen"]}})
def read_screen(what="window"):
    import win32gui
    title = "your screen"
    img = None
    if what != "screen":
        hwnd, title = _target_window()
        if hwnd and win32gui.IsWindow(hwnd):
            if win32gui.IsIconic(hwnd):
                return f"{title} is minimized, so I can't see it. Restore it and ask again."
            img = _capture_window(hwnd)
        title = title or "the active window"
    if img is None:
        img, title = _capture_screen(), "your screen"
    try:
        text = ocr(img)
    except Exception as e:
        return f"I couldn't read the screen ({e})."
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return f"I don't see any readable text in {title}."
    more = " (cut short)" if len(text) > 3000 else ""
    return f"Text visible in {title}{more}:\n{text[:3000]}"
