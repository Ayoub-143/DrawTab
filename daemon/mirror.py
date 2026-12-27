"""Screen view: streams the active area of the laptop screen to the phone while the finger is lifted.

Wire format (laptop -> phone):   F <w> <h> <n>\\n  followed by n bytes = zlib(RGB, w*h*3 bytes)
Phone -> laptop:                 V 1  (start sending frames)   V 0  (stop)

Capture back-ends (no third-party Python packages):
  Wayland (Hyprland, Sway, ...)  grim      (sudo pacman -S grim)
  X11                            ImageMagick `import`
  Windows                        GDI through ctypes (built in)
"""
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
import zlib

import areasel

MAX_W = 800        # frames are scaled down to at most this width
FPS = 5


class MirrorError(Exception):
    pass


# --------------------------------------------------------------- helpers
def parse_ppm(data):
    """Binary PPM (P6) -> (w, h, rgb bytes)."""
    if data[:2] != b"P6":
        raise MirrorError("capture tool did not return a PPM image")
    pos, vals = 2, []
    n = len(data)
    while len(vals) < 3:
        while pos < n and data[pos:pos + 1].isspace():
            pos += 1
        if pos < n and data[pos:pos + 1] == b"#":
            while pos < n and data[pos:pos + 1] != b"\n":
                pos += 1
            continue
        start = pos
        while pos < n and not data[pos:pos + 1].isspace():
            pos += 1
        if start == pos:
            raise MirrorError("bad PPM header")
        vals.append(int(data[start:pos]))
    w, h, mx = vals
    pos += 1                                   # the single whitespace after maxval
    if mx != 255 or w <= 0 or h <= 0:
        raise MirrorError("unsupported PPM image")
    body = data[pos:pos + w * h * 3]
    if len(body) != w * h * 3:
        raise MirrorError("PPM image is truncated")
    return w, h, body


def bgra_to_rgb(raw):
    out = bytearray(len(raw) // 4 * 3)
    out[0::3] = raw[2::4]
    out[1::3] = raw[1::4]
    out[2::3] = raw[0::4]
    return bytes(out)


def _run_ppm(cmd, env=None):
    try:
        r = subprocess.run(cmd, capture_output=True, env=env, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        raise MirrorError(f"could not run {cmd[0]}: {e}")
    if r.returncode != 0:
        raise MirrorError(f"{cmd[0]} failed: {r.stderr.decode(errors='replace').strip()[:200]}")
    return parse_ppm(r.stdout)


# --------------------------------------------------------------- capture back-ends
def grim_capture(rect, max_w):
    x, y, w, h = rect
    scale = min(1.0, max_w / w)
    cmd = ["grim", "-c", "-t", "ppm", "-s", f"{scale:.4f}", "-g", f"{x},{y} {w}x{h}", "-"]
    return _run_ppm(cmd, areasel.desktop_env())


def magick_capture(rect, max_w):
    x, y, w, h = rect
    cmd = ["import", "-window", "root", "-crop", f"{w}x{h}+{x}+{y}", "+repage",
           "-resize", f"{min(w, max_w)}x", "ppm:-"]
    return _run_ppm(cmd, areasel.desktop_env())


def command_capture(cmd_text):
    """(testing) any command that prints a PPM image to stdout."""
    cmd = shlex.split(cmd_text)
    return lambda rect, max_w: _run_ppm(cmd)


def win_capture(rect, max_w):
    import ctypes as c

    u32, g32 = c.windll.user32, c.windll.gdi32
    vp = c.c_void_p
    u32.GetDC.restype, u32.GetDC.argtypes = vp, [vp]
    u32.ReleaseDC.argtypes = [vp, vp]
    g32.CreateCompatibleDC.restype, g32.CreateCompatibleDC.argtypes = vp, [vp]
    g32.CreateDIBSection.restype = vp
    g32.CreateDIBSection.argtypes = [vp, vp, c.c_uint, c.POINTER(vp), vp, c.c_uint]
    g32.SelectObject.restype, g32.SelectObject.argtypes = vp, [vp, vp]
    g32.DeleteObject.argtypes = [vp]
    g32.DeleteDC.argtypes = [vp]
    g32.SetStretchBltMode.argtypes = [vp, c.c_int]
    g32.StretchBlt.argtypes = [vp, c.c_int, c.c_int, c.c_int, c.c_int,
                               vp, c.c_int, c.c_int, c.c_int, c.c_int, c.c_uint]

    class BITMAPINFOHEADER(c.Structure):
        _fields_ = [("biSize", c.c_uint32), ("biWidth", c.c_int32), ("biHeight", c.c_int32),
                    ("biPlanes", c.c_uint16), ("biBitCount", c.c_uint16), ("biCompression", c.c_uint32),
                    ("biSizeImage", c.c_uint32), ("biXPelsPerMeter", c.c_int32),
                    ("biYPelsPerMeter", c.c_int32), ("biClrUsed", c.c_uint32), ("biClrImportant", c.c_uint32)]

    x, y, w, h = rect
    tw = min(w, max_w)
    th = max(1, round(h * tw / w))
    bmi = BITMAPINFOHEADER(40, tw, -th, 1, 32, 0, 0, 0, 0, 0, 0)       # negative height = top-down
    screen = u32.GetDC(None)
    mem = g32.CreateCompatibleDC(screen)
    bits = vp()
    bmp = g32.CreateDIBSection(screen, c.byref(bmi), 0, c.byref(bits), None, 0)
    if not bmp or not bits.value:
        g32.DeleteDC(mem)
        u32.ReleaseDC(None, screen)
        raise MirrorError("could not create a capture bitmap")
    old = g32.SelectObject(mem, bmp)
    try:
        g32.SetStretchBltMode(mem, 4)                                  # HALFTONE = smooth downscale
        # SRCCOPY | CAPTUREBLT (also grabs layered windows)
        if not g32.StretchBlt(mem, 0, 0, tw, th, screen, x, y, w, h, 0x00CC0020 | 0x40000000):
            raise MirrorError("StretchBlt failed")
        raw = c.string_at(bits.value, tw * th * 4)
    finally:
        g32.SelectObject(mem, old)
        g32.DeleteObject(bmp)
        g32.DeleteDC(mem)
        u32.ReleaseDC(None, screen)
    return tw, th, bgra_to_rgb(raw)


def default_capture(capture_cmd=None):
    if capture_cmd:
        return command_capture(capture_cmd)
    if sys.platform == "win32":
        return win_capture
    env = areasel.desktop_env()
    if env.get("WAYLAND_DISPLAY"):
        if shutil.which("grim"):
            return grim_capture
        raise MirrorError("screen view needs grim - install it (Arch/CachyOS: sudo pacman -S grim)")
    if env.get("DISPLAY") and shutil.which("import"):
        return magick_capture
    raise MirrorError("screen view needs grim (Wayland) or ImageMagick (X11) - install one of them")


# --------------------------------------------------------------- streamer
class Mirror:
    """Captures the active area ~5x per second while the phone asks for it (finger lifted)."""

    def __init__(self, rect_fn, send, capture_cmd=None):
        self.rect_fn = rect_fn
        self.send = send                      # send(bytes) -> delivers to the phone, may raise OSError
        self.capture_cmd = capture_cmd
        self.active = threading.Event()
        self.fresh = True                     # next frame must be sent even if the screen did not change
        self.thread = None
        self.last_error = None
        self.lock = threading.Lock()

    def set_active(self, on):
        with self.lock:
            if on:
                self.fresh = True
                if self.thread is None:
                    self.thread = threading.Thread(target=self._loop, daemon=True)
                    self.thread.start()
                self.active.set()
            else:
                self.active.clear()

    def _loop(self):
        capture = None
        last = None
        while True:
            self.active.wait()
            t0 = time.time()
            try:
                if capture is None:
                    capture = default_capture(self.capture_cmd)
                w, h, rgb = capture(self.rect_fn(), MAX_W)
                digest = hashlib.md5(rgb).digest()
                if self.fresh or digest != last:
                    payload = zlib.compress(rgb, 1)
                    self.fresh = False
                    last = digest
                    self.send(f"F {w} {h} {len(payload)}\n".encode() + payload)
                self.last_error = None
            except (MirrorError, areasel.AreaError) as e:
                if str(e) != self.last_error:          # say it once, not five times a second
                    self.last_error = str(e)
                    print(f"screen view: {e}")
                capture = None
                self.active.clear()                    # wait for the next request
                continue
            except OSError:
                self.active.clear()                    # phone went away
                continue
            time.sleep(max(0.0, 1.0 / FPS - (time.time() - t0)))
