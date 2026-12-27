#!/usr/bin/env python3
"""
phonetablet_win.py - Windows laptop side of "Phone Tablet".

Same phone app, same wire protocol and same pen behaviour as the Linux daemon: phonetablet.py is
imported and reused unchanged (pen state machine, hover phase, pressure floor, adb handling).
The only Windows-specific part is the last step: pen events are injected through Windows'
synthetic pointer API (CreateSyntheticPointerDevice / InjectSyntheticPointerInput, Windows 10
1809+), which creates a real pen with pressure and hover. No driver needed.

Run:        python phonetablet_win.py
Test:       python phonetablet_win.py --selftest      (draws a test line, no phone needed)
Try it all without injecting anything:  --dry-run
Needs 64-bit Python 3.8+. If the target app runs "as administrator", run this as administrator too.
"""
import argparse
import ctypes
import os
import shlex
import shutil
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phonetablet as core  # noqa: E402  (the unchanged Linux module; only its portable parts are used)

c = ctypes

# ----------------------------------------------------------------- Win32 constants
PT_PEN = 3
POINTER_FEEDBACK_NONE = 3

F_NEW = 0x00000001
F_INRANGE = 0x00000002
F_INCONTACT = 0x00000004
F_FIRSTBUTTON = 0x00000010
F_SECONDBUTTON = 0x00000020
F_DOWN = 0x00010000
F_UPDATE = 0x00020000
F_UP = 0x00040000

PEN_FLAG_BARREL = 0x1
PEN_FLAG_INVERTED = 0x2
PEN_FLAG_ERASER = 0x4
PEN_MASK_PRESSURE = 0x1

WIN_PRESSURE_MAX = 1024

FLAG_NAMES = [(F_NEW, "NEW"), (F_INRANGE, "INRANGE"), (F_INCONTACT, "INCONTACT"),
              (F_FIRSTBUTTON, "FIRSTBUTTON"), (F_SECONDBUTTON, "SECONDBUTTON"),
              (F_DOWN, "DOWN"), (F_UPDATE, "UPDATE"), (F_UP, "UP")]


# ----------------------------------------------------------------- structures
# Explicit fixed-size types so the layout is the same as the Windows x64 headers.
class POINT(c.Structure):
    _fields_ = [("x", c.c_int32), ("y", c.c_int32)]


class RECT(c.Structure):
    _fields_ = [("left", c.c_int32), ("top", c.c_int32), ("right", c.c_int32), ("bottom", c.c_int32)]


class POINTER_INFO(c.Structure):
    _fields_ = [
        ("pointerType", c.c_uint32), ("pointerId", c.c_uint32),
        ("frameId", c.c_uint32), ("pointerFlags", c.c_uint32),
        ("sourceDevice", c.c_void_p), ("hwndTarget", c.c_void_p),
        ("ptPixelLocation", POINT), ("ptHimetricLocation", POINT),
        ("ptPixelLocationRaw", POINT), ("ptHimetricLocationRaw", POINT),
        ("dwTime", c.c_uint32), ("historyCount", c.c_uint32),
        ("InputData", c.c_int32), ("dwKeyStates", c.c_uint32),
        ("PerformanceCount", c.c_uint64), ("ButtonChangeType", c.c_uint32),
    ]


class POINTER_PEN_INFO(c.Structure):
    _fields_ = [
        ("pointerInfo", POINTER_INFO), ("penFlags", c.c_uint32), ("penMask", c.c_uint32),
        ("pressure", c.c_uint32), ("rotation", c.c_uint32),
        ("tiltX", c.c_int32), ("tiltY", c.c_int32),
    ]


class POINTER_TOUCH_INFO(c.Structure):   # only here so the union has the right size
    _fields_ = [
        ("pointerInfo", POINTER_INFO), ("touchFlags", c.c_uint32), ("touchMask", c.c_uint32),
        ("rcContact", RECT), ("rcContactRaw", RECT),
        ("orientation", c.c_uint32), ("pressure", c.c_uint32),
    ]


class _Union(c.Union):
    _fields_ = [("touchInfo", POINTER_TOUCH_INFO), ("penInfo", POINTER_PEN_INFO)]


class POINTER_TYPE_INFO(c.Structure):
    _fields_ = [("type", c.c_uint32), ("u", _Union)]


# ----------------------------------------------------------------- injectors
class WinInjector:
    """Real pen injection (Windows only)."""

    def __init__(self, debug=False):
        self.debug = debug
        self.warned = False
        u = c.WinDLL("user32", use_last_error=True)
        u.CreateSyntheticPointerDevice.argtypes = [c.c_uint32, c.c_ulong, c.c_uint32]
        u.CreateSyntheticPointerDevice.restype = c.c_void_p
        u.InjectSyntheticPointerInput.argtypes = [c.c_void_p, c.POINTER(POINTER_TYPE_INFO), c.c_uint32]
        u.InjectSyntheticPointerInput.restype = c.c_int
        u.DestroySyntheticPointerDevice.argtypes = [c.c_void_p]
        u.DestroySyntheticPointerDevice.restype = None
        self.u = u
        self.dev = u.CreateSyntheticPointerDevice(PT_PEN, 1, POINTER_FEEDBACK_NONE)
        if not self.dev:
            raise OSError(f"CreateSyntheticPointerDevice failed (error {c.get_last_error()}). "
                          "Needs Windows 10 version 1809 or newer.")

    def inject(self, flags, px, py, pressure, pen_flags):
        info = POINTER_TYPE_INFO()
        info.type = PT_PEN
        pen = info.u.penInfo
        pi = pen.pointerInfo
        pi.pointerType = PT_PEN
        pi.pointerId = 0
        pi.pointerFlags = flags
        pi.ptPixelLocation.x = pi.ptPixelLocationRaw.x = px
        pi.ptPixelLocation.y = pi.ptPixelLocationRaw.y = py
        pen.penFlags = pen_flags
        pen.penMask = PEN_MASK_PRESSURE
        pen.pressure = pressure
        ok = self.u.InjectSyntheticPointerInput(self.dev, c.byref(info), 1)
        if self.debug:
            print(f"inject {describe(flags)} ({px},{py}) p={pressure} pen={pen_flags:#x} -> {'ok' if ok else 'FAILED'}")
        if not ok and not self.warned:
            self.warned = True
            err = c.get_last_error()
            print(f"InjectSyntheticPointerInput failed (error {err}). "
                  "If the app you draw in runs as administrator, start this as administrator too.")

    def close(self):
        if self.dev:
            self.u.DestroySyntheticPointerDevice(self.dev)
            self.dev = None


class PrintInjector:
    """--dry-run (and tests on non-Windows): print what would be injected."""

    def inject(self, flags, px, py, pressure, pen_flags):
        print(f"  inject {describe(flags):<38} ({px},{py}) pressure={pressure} penflags={pen_flags:#x}")

    def close(self):
        pass


def describe(flags):
    return "|".join(n for bit, n in FLAG_NAMES if flags & bit) or "0"


# ----------------------------------------------------------------- sink for core.Pen
class WinSink:
    """Receives the Linux-style event frames from core.Pen and turns them into Windows pen input."""

    def __init__(self, xmax, ymax, rect, injector):
        self.xmax = xmax
        self.ymax = ymax
        self.left, self.top, self.width, self.height = rect
        self.inj = injector
        self.x = self.y = self.pressure = 0
        self.pen = self.rubber = self.touch = self.stylus = False
        self.in_range = False
        self.touching = False

    def _pixel(self):
        px = self.left + round(self.x * (self.width - 1) / self.xmax)
        py = self.top + round(self.y * (self.height - 1) / self.ymax)
        return px, py

    def _send(self, flags):
        px, py = self._pixel()
        pen_flags = 0
        if self.rubber:
            pen_flags |= PEN_FLAG_INVERTED | PEN_FLAG_ERASER
        if self.stylus:
            pen_flags |= PEN_FLAG_BARREL
            flags |= F_SECONDBUTTON
        pressure = 0
        if flags & F_INCONTACT:
            pressure = min(max(round(self.pressure * WIN_PRESSURE_MAX / core.PRESSURE_MAX), 1), WIN_PRESSURE_MAX)
        self.inj.inject(flags, px, py, pressure, pen_flags)

    def frame(self, events):
        was_range, was_touch, was_stylus = self.in_range, self.touching, self.stylus
        changed = False
        for etype, code, value in events:
            if etype == core.EV_ABS:
                if code == core.ABS_X and value != self.x:
                    self.x, changed = value, True
                elif code == core.ABS_Y and value != self.y:
                    self.y, changed = value, True
                elif code == core.ABS_PRESSURE and value != self.pressure:
                    self.pressure, changed = value, True
            elif etype == core.EV_KEY:
                if code == core.BTN_TOOL_PEN:
                    self.pen = bool(value)
                elif code == core.BTN_TOOL_RUBBER:
                    self.rubber = bool(value)
                elif code == core.BTN_TOUCH:
                    self.touch = bool(value)
                elif code == core.BTN_STYLUS:
                    self.stylus = bool(value)
        if self.stylus != was_stylus:
            changed = True

        now_range = self.pen or self.rubber
        touching = self.touch and now_range

        entered = False
        if now_range and not was_range:
            self._send(F_NEW | F_INRANGE)                       # pen comes into range (hover)
            was_touch = False
            entered = True
        elif was_range and not now_range:
            if was_touch:
                self._send(F_INRANGE | F_UP)
            self._send(F_UPDATE)                                # no INRANGE flag = pen leaves range
            self.in_range = False
            self.touching = False
            return
        elif not now_range:
            return

        base = F_INRANGE
        if touching and not was_touch:
            self._send(base | F_INCONTACT | F_FIRSTBUTTON | F_DOWN)
        elif touching:
            if changed:
                self._send(base | F_INCONTACT | F_FIRSTBUTTON | F_UPDATE)
        elif was_touch:
            self._send(base | F_UP)
        elif changed and not entered:
            self._send(base | F_UPDATE)                         # hover move

        self.in_range = True
        self.touching = touching

    def close(self):
        self.inj.close()


# ----------------------------------------------------------------- screen / misc
def set_dpi_aware():
    """Make pixel coordinates physical (otherwise Windows scaling would offset the pen)."""
    try:
        c.windll.user32.SetProcessDpiAwarenessContext(c.c_void_p(-4))   # per-monitor v2
        return
    except Exception:
        pass
    try:
        c.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        c.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def primary_screen_rect():
    u = c.windll.user32
    return 0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def parse_rect(text):
    try:
        x, y, w, h = (int(v) for v in text.split(","))
        if w > 0 and h > 0:
            return x, y, w, h
    except ValueError:
        pass
    sys.exit("--screen must look like X,Y,WIDTH,HEIGHT  (for example 0,0,1920,1080)")


def load_config_args():
    """Optional extra arguments, one line in ..\\args.txt (written by `phonetablet aspect`)."""
    path = os.path.join(os.path.dirname(HERE), "args.txt")
    try:
        with open(path, encoding="utf-8") as f:
            return shlex.split(f.read())
    except OSError:
        return []


def selftest(pen):
    """Draw a diagonal test line with rising pressure, using the same path as the phone."""
    token = object()
    pen.owner = token
    send = lambda line: pen.handle(token, line)       # noqa: E731
    print("selftest: drawing a diagonal line in 3 seconds. Open Paint or Krita and keep the window in front.")
    time.sleep(3)
    x0, y0, x1, y1, steps = 6000, 6000, 26000, 26000, 80
    send(f"H {x0} {y0}\n")
    time.sleep(0.4)
    send(f"D {x0} {y0} 600\n")
    for i in range(1, steps + 1):
        x = x0 + (x1 - x0) * i // steps
        y = y0 + (y1 - y0) * i // steps
        send(f"M {x} {y} {300 + 3700 * i // steps}\n")
        time.sleep(0.015)
    send("U\n")
    time.sleep(0.3)
    pen.release(token)
    print("selftest: done.")


# ----------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Use an Android phone as a pen tablet (Windows laptop side).")
    ap.add_argument("--port", type=int, default=40404)
    ap.add_argument("--aspect", default="auto", help="pad shape: auto (= your screen), 16:9, 16:10 ...")
    ap.add_argument("--screen", help="map the pen to this area instead of the primary monitor: X,Y,W,H")
    ap.add_argument("--no-adb", action="store_true", help="don't run `adb reverse` automatically")
    ap.add_argument("--no-launch", action="store_true", help="don't open the app on the phone when plugged in")
    ap.add_argument("--dry-run", action="store_true", help="print what would be injected, inject nothing")
    ap.add_argument("--selftest", action="store_true", help="draw a test line (no phone needed)")
    ap.add_argument("--debug", action="store_true", help="log every injected pen event")
    ap.add_argument("--capture-cmd", help="(testing) command that prints a PPM image instead of the screen")
    ap.add_argument("--pick-cmd", help="(testing) command that prints 'X Y W H' instead of the drag overlay")
    ap.add_argument("--log", help="write all output to this file (used when running without a window)")
    args = ap.parse_args(load_config_args() + sys.argv[1:])

    if args.log:
        sys.stdout = sys.stderr = open(args.log, "a", buffering=1, encoding="utf-8")
    elif sys.stdout is None:                      # pythonw.exe without a log file
        sys.stdout = sys.stderr = open(os.devnull, "w")
    else:
        sys.stdout.reconfigure(line_buffering=True)
    print(time.strftime("--- %Y-%m-%d %H:%M:%S  Phone Tablet (Windows) starting"))

    on_windows = sys.platform == "win32"
    if on_windows:
        set_dpi_aware()
        tools = os.path.join(os.path.dirname(HERE), "platform-tools")     # adb downloaded by setup.ps1
        if os.path.isdir(tools):
            os.environ["PATH"] = tools + os.pathsep + os.environ.get("PATH", "")

    if args.screen:
        rect = parse_rect(args.screen)
    elif on_windows:
        rect = primary_screen_rect()
    else:
        rect = (0, 0, 1920, 1080)                  # only reachable in --dry-run tests on non-Windows
    aspect = f"{rect[2]}:{rect[3]}" if args.aspect == "auto" else args.aspect
    aw, ah = core.parse_aspect(aspect)
    ymax = max(1, round(core.COORD_MAX * ah / aw))
    print(f"Pen mapped to {rect[2]}x{rect[3]} px at ({rect[0]},{rect[1]}), pad shape {aw}:{ah}")

    if args.dry_run or not on_windows:
        if not args.dry_run:
            sys.exit("This daemon injects Windows pen input and only runs on Windows (use --dry-run to test elsewhere).")
        injector = PrintInjector()
    else:
        try:
            injector = WinInjector(debug=args.debug)
        except OSError as e:
            sys.exit(str(e))
    sink = WinSink(core.COORD_MAX, ymax, rect, injector)
    pen = core.Pen(sink, ymax)

    import areasel
    state = {"conn": None}

    send_lock = threading.Lock()          # several threads write to the phone: keep messages whole

    def send_phone(data, conn=None):
        conn = conn or state["conn"]
        if conn is not None:
            with send_lock:
                conn.sendall(data)

    def notify_phone(w, h):
        try:
            send_phone(f"A {w} {h}\n".encode())
        except OSError:
            pass

    import mirror
    mir = mirror.Mirror(lambda: ctl.capture_rect(), send_phone, args.capture_cmd)

    if args.pick_cmd:
        pick = lambda g: areasel.linux_pick(args.pick_cmd)          # noqa: E731
    else:
        pick = areasel.win_pick
    ctl = areasel.AreaController(pen, lambda: rect, pick, notify_phone, (aw, ah),
                                 os.path.join(os.path.dirname(HERE), "area.json"))

    if args.selftest:
        selftest(pen)
        sink.close()
        return

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):    # on Windows SO_REUSEADDR would allow two daemons on one port
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("127.0.0.1", args.port))
    except OSError as e:
        sys.exit(f"Cannot listen on port {args.port} ({e}). Is Phone Tablet already running?")
    srv.listen(2)

    areasel.start_control_server(ctl, args.port + 1)
    stop = threading.Event()

    if not args.no_adb:
        if shutil.which("adb"):
            threading.Thread(target=core.adb_keeper,
                             args=(args.port, stop, lambda: state["conn"] is not None, not args.no_launch),
                             daemon=True).start()
        else:
            print("adb not found. Run setup.ps1 again (it downloads it), or install Android platform-tools "
                  "and add them to PATH.")

    def serve(conn):
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            send_phone("A {} {}\n".format(*ctl.current_aspect()).encode(), conn)
            with conn.makefile("r", encoding="ascii", errors="replace", newline="\n") as f:
                for line in f:
                    if line.startswith("V"):         # phone wants / no longer wants the screen view
                        mir.set_active(line.split()[-1:] == ["1"])
                        continue
                    if line.startswith("R"):         # phone asked to (re)choose the area
                        threading.Thread(target=ctl.phone_request, args=(line,), daemon=True).start()
                        continue
                    pen.handle(conn, line)
        except (OSError, ValueError):
            pass
        finally:
            if state["conn"] is conn:
                mir.set_active(False)
            pen.release(conn)
            try:
                conn.close()
            except OSError:
                pass
            if state["conn"] is conn:
                state["conn"] = None
                print("phone disconnected")

    print(f"Listening on 127.0.0.1:{args.port} - open the Phone Tablet app on the phone.")
    try:
        while True:
            conn, _ = srv.accept()
            old = state["conn"]
            state["conn"] = conn
            pen.owner = conn
            if old is not None:
                try:
                    old.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            print("phone connected")
            threading.Thread(target=serve, args=(conn,), daemon=True).start()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        stop.set()
        sink.close()


if __name__ == "__main__":
    main()
