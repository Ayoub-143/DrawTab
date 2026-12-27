#!/usr/bin/env python3
"""
phonetablet.py - laptop side of "Phone Tablet".

Listens on 127.0.0.1:PORT for touch events from the Android app (which reaches
us through `adb reverse` over USB) and turns them into a virtual pen tablet
(uinput) with a pressure axis, so Krita / GIMP / etc. see a real tablet.

Pure standard library. Linux only.

Wire protocol (phone -> laptop), one ASCII line per event:
    D x y p     pen down      x,y in 0..32767 (normalised inside the pad), p in 0..4095
    M x y p     pen move
    U           pen up
    E 0|1       eraser tool off/on   (applies from the next stroke)
    S 0|1       stylus side button released/pressed
Laptop -> phone, once on connect:
    A w h       aspect ratio of the screen the pad should match
"""
import argparse
import glob
import math
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time

# ---------------------------------------------------------------- constants
EV_SYN, EV_KEY, EV_ABS = 0x00, 0x01, 0x03
SYN_REPORT = 0
BTN_TOOL_PEN, BTN_TOOL_RUBBER = 0x140, 0x141
BTN_TOUCH, BTN_STYLUS, BTN_STYLUS2 = 0x14A, 0x14B, 0x14C
ABS_X, ABS_Y, ABS_PRESSURE = 0x00, 0x01, 0x18
INPUT_PROP_POINTER = 0x00

COORD_MAX = 32767      # phone sends 0..COORD_MAX on both axes
PRESSURE_MAX = 4095
# libinput only reports "tip down" once pressure passes ~5% of the range (it ignores BTN_TOUCH on
# tablets with a pressure axis), so never send less than ~8% while the pen is down.
MIN_PRESSURE = 330
HOVER_DELAY = 0.025   # seconds the pen hovers in range before it first touches
PROX_LINGER = 0.8     # seconds the pen stays in range after lift-off
RESOLUTION = 100       # units per mm, only matters for apps that care about physical size

# ioctl numbers for /dev/uinput (computed, not hard-coded)
def _IOC(direction, typ, nr, size):
    return (direction << 30) | (size << 16) | (ord(typ) << 8) | nr
def _IO(typ, nr):
    return _IOC(0, typ, nr, 0)
def _IOW(typ, nr, size):
    return _IOC(1, typ, nr, size)

UI_DEV_CREATE = _IO('U', 1)
UI_DEV_DESTROY = _IO('U', 2)
UI_DEV_SETUP = _IOW('U', 3, 92)    # struct uinput_setup
UI_ABS_SETUP = _IOW('U', 4, 28)    # struct uinput_abs_setup
UI_SET_EVBIT = _IOW('U', 100, 4)
UI_SET_KEYBIT = _IOW('U', 101, 4)
UI_SET_ABSBIT = _IOW('U', 103, 4)
UI_SET_PROPBIT = _IOW('U', 110, 4)

EVENT_FMT = "llHHi"   # struct input_event on Linux (24 bytes on 64-bit)


# ------------------------------------------------------------------- sinks
class UInputSink:
    """Real virtual tablet."""

    def __init__(self, xmax, ymax):
        import fcntl
        self._fcntl = fcntl
        try:
            self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        except OSError as e:
            sys.exit(
                f"Cannot open /dev/uinput ({e}).\n"
                "Run ./setup-linux.sh once (loads the module + udev rule), or start this with sudo.\n"
                "To test without a device use --dry-run."
            )
        ioctl = fcntl.ioctl
        for ev in (EV_SYN, EV_KEY, EV_ABS):
            ioctl(self.fd, UI_SET_EVBIT, ev)
        for key in (BTN_TOOL_PEN, BTN_TOOL_RUBBER, BTN_TOUCH, BTN_STYLUS, BTN_STYLUS2):
            ioctl(self.fd, UI_SET_KEYBIT, key)
        for axis in (ABS_X, ABS_Y, ABS_PRESSURE):
            ioctl(self.fd, UI_SET_ABSBIT, axis)
        ioctl(self.fd, UI_SET_PROPBIT, INPUT_PROP_POINTER)

        def absinfo(code, maximum, resolution):
            # struct uinput_abs_setup { u16 code; (pad) struct input_absinfo }
            # input_absinfo = value, minimum, maximum, fuzz, flat, resolution
            ioctl(self.fd, UI_ABS_SETUP,
                  struct.pack("H2xiiiiii", code, 0, 0, maximum, 0, 0, resolution))

        absinfo(ABS_X, xmax, RESOLUTION)
        absinfo(ABS_Y, ymax, RESOLUTION)
        absinfo(ABS_PRESSURE, PRESSURE_MAX, 0)

        name = b"Phone Tablet Pen"
        # struct uinput_setup { struct input_id {bustype,vendor,product,version}; char name[80]; u32 ff }
        setup = struct.pack("HHHH80sI", 0x03, 0x1209, 0x7A01, 1, name, 0)
        ioctl(self.fd, UI_DEV_SETUP, setup)
        ioctl(self.fd, UI_DEV_CREATE)
        time.sleep(0.3)   # let udev / the compositor pick the device up

    def frame(self, events):
        """events: list of (type, code, value); a SYN_REPORT is appended."""
        # timestamps left at 0: the kernel stamps events itself (wall-clock values confuse some stacks)
        data = b"".join(struct.pack(EVENT_FMT, 0, 0, t, c, v) for t, c, v in events)
        data += struct.pack(EVENT_FMT, 0, 0, EV_SYN, SYN_REPORT, 0)
        try:
            os.write(self.fd, data)
        except BlockingIOError:
            pass

    def close(self):
        try:
            self._fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)


class PrintSink:
    """--dry-run: print frames instead of injecting them."""
    NAMES = {
        (EV_KEY, BTN_TOOL_PEN): "TOOL_PEN", (EV_KEY, BTN_TOOL_RUBBER): "TOOL_RUBBER",
        (EV_KEY, BTN_TOUCH): "TOUCH", (EV_KEY, BTN_STYLUS): "STYLUS",
        (EV_ABS, ABS_X): "X", (EV_ABS, ABS_Y): "Y", (EV_ABS, ABS_PRESSURE): "PRESSURE",
    }

    def __init__(self, xmax, ymax):
        print(f"[dry-run] virtual tablet would be {xmax} x {ymax}, pressure 0..{PRESSURE_MAX}")

    def frame(self, events):
        print("  frame: " + " ".join(f"{self.NAMES.get((t, c), hex(c))}={v}" for t, c, v in events))

    def close(self):
        pass


# --------------------------------------------------------------------- pen
class Pen:
    """Translates protocol lines into tablet event frames.

    Mimics a real pen: it first comes into range and hovers for a moment, then touches, and it
    stays in range for a little while after lift-off. Compositors such as Hyprland need that
    hover phase before they will deliver a touch to the focused app.
    """

    def __init__(self, sink, ymax):
        self.sink = sink
        self.ymax = ymax
        self.lock = threading.Lock()
        self.down = False       # touching
        self.prox = False       # in range (hovering or touching)
        self.tool = BTN_TOOL_PEN
        self.eraser = False
        self.stylus = False
        self.owner = None
        self.timer = None
        self.last_activity = 0.0
        self.area = (0.0, 0.0, 1.0, 1.0)   # active area as fractions of the whole screen

    def set_area(self, fx, fy, fw, fh):
        """Limit the pen to a sub-rectangle of the screen (fractions 0..1)."""
        with self.lock:
            self.area = (fx, fy, fw, fh)

    def _xy(self, x, y):
        fx, fy, fw, fh = self.area
        u = min(max(x, 0), COORD_MAX) / COORD_MAX
        v = min(max(y, 0), COORD_MAX) / COORD_MAX
        tx = round((fx + u * fw) * COORD_MAX)
        ty = round((fy + v * fh) * self.ymax)
        return min(max(tx, 0), COORD_MAX), min(max(ty, 0), self.ymax)

    def handle(self, owner, line):
        parts = line.split()
        if not parts:
            return
        cmd = parts[0]
        with self.lock:
            if owner is not self.owner:      # a newer connection took over
                return
            try:
                if cmd in ("D", "M") and len(parts) >= 4:
                    x, y = self._xy(int(parts[1]), int(parts[2]))
                    p = min(max(int(parts[3]), 0), PRESSURE_MAX)
                    if p:
                        p = max(p, MIN_PRESSURE)
                    if cmd == "D" or not self.down:
                        self._pen_down(x, y, p)
                    else:
                        self.sink.frame([(EV_ABS, ABS_X, x), (EV_ABS, ABS_Y, y), (EV_ABS, ABS_PRESSURE, p)])
                elif cmd == "H" and len(parts) >= 3:
                    x, y = self._xy(int(parts[1]), int(parts[2]))
                    self._hover(x, y)
                elif cmd == "U":
                    self._pen_up()
                elif cmd == "E" and len(parts) >= 2:
                    self.eraser = parts[1] == "1"
                elif cmd == "S" and len(parts) >= 2:
                    want = parts[1] == "1"
                    if want != self.stylus:
                        self.stylus = want
                        if self.prox:   # buttons only matter while the tool is in range
                            self.sink.frame([(EV_KEY, BTN_STYLUS, int(want))])
            except ValueError:
                pass   # garbage line, ignore

    # -- state changes (call with the lock held)

    def _cancel_timer(self):
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def _enter_prox(self, x, y):
        self.tool = BTN_TOOL_RUBBER if self.eraser else BTN_TOOL_PEN
        nudge = x + 1 if x < COORD_MAX else x - 1
        first = [(EV_KEY, self.tool, 1), (EV_ABS, ABS_X, nudge), (EV_ABS, ABS_Y, y), (EV_ABS, ABS_PRESSURE, 0)]
        if self.stylus:
            first.append((EV_KEY, BTN_STYLUS, 1))
        self.sink.frame(first)
        self.prox = True
        time.sleep(HOVER_DELAY)
        self.sink.frame([(EV_ABS, ABS_X, x), (EV_ABS, ABS_Y, y)])     # a hover move, like a real pen
        time.sleep(HOVER_DELAY)

    def _prox_out(self):
        if not self.prox:
            return
        out = [(EV_KEY, self.tool, 0)]
        if self.stylus:
            out.insert(0, (EV_KEY, BTN_STYLUS, 0))
        self.sink.frame(out)
        self.prox = False

    def _lift(self):
        self.sink.frame([(EV_ABS, ABS_PRESSURE, 0), (EV_KEY, BTN_TOUCH, 0)])
        self.down = False

    def _pen_down(self, x, y, p):
        self._cancel_timer()
        if self.down:
            self._lift()
        wanted = BTN_TOOL_RUBBER if self.eraser else BTN_TOOL_PEN
        if self.prox and self.tool != wanted:      # switched pen <-> eraser
            self._prox_out()
        if not self.prox:
            self._enter_prox(x, y)
        else:
            self.sink.frame([(EV_ABS, ABS_X, x), (EV_ABS, ABS_Y, y)])
            time.sleep(0.008)
        self.sink.frame([(EV_ABS, ABS_PRESSURE, p), (EV_KEY, BTN_TOUCH, 1)])
        self.down = True

    def _hover(self, x, y):
        """Pen in range but not touching: the app shows the brush outline so you can aim."""
        if self.down:
            self._lift()
        wanted = BTN_TOOL_RUBBER if self.eraser else BTN_TOOL_PEN
        if self.prox and self.tool != wanted:
            self._prox_out()
        if not self.prox:
            self._enter_prox(x, y)
        else:
            self.sink.frame([(EV_ABS, ABS_X, x), (EV_ABS, ABS_Y, y)])
        self._arm_linger()

    def _pen_up(self):
        if not self.down:
            return
        self._lift()
        self._cancel_timer()
        self._arm_linger()

    def _arm_linger(self):
        """Leave range PROX_LINGER seconds after the last pen activity."""
        self.last_activity = time.monotonic()
        if self.timer is None:
            self._start_timer(PROX_LINGER)

    def _start_timer(self, delay):
        self.timer = threading.Timer(delay, self._linger_check)
        self.timer.daemon = True
        self.timer.start()

    def _linger_check(self):
        with self.lock:
            self.timer = None
            if self.down or not self.prox:
                return
            remaining = PROX_LINGER - (time.monotonic() - self.last_activity)
            if remaining > 0.02:
                self._start_timer(remaining)
            else:
                self._prox_out()

    def release(self, owner):
        """Connection closed: lift and leave range immediately."""
        with self.lock:
            if owner is self.owner:
                self._cancel_timer()
                if self.down:
                    self._lift()
                self._prox_out()


# ------------------------------------------------------------- aspect ratio
def detect_aspect():
    """Pick the preferred mode of the first connected display (laptop panel first)."""
    cands = []
    for status in glob.glob("/sys/class/drm/card*-*/status"):
        try:
            if open(status).read().strip() != "connected":
                continue
            modes = open(os.path.join(os.path.dirname(status), "modes")).read().split()
            w, h = modes[0].split("x")
            w, h = int("".join(c for c in w if c.isdigit())), int("".join(c for c in h if c.isdigit()))
            internal = any(t in status for t in ("eDP", "LVDS", "DSI"))
            cands.append((0 if internal else 1, status, w, h))
        except (OSError, IndexError, ValueError):
            continue
    if not cands:
        return None
    cands.sort()
    _, status, w, h = cands[0]
    return w, h, os.path.basename(os.path.dirname(status))


def parse_aspect(text):
    if text == "auto":
        found = detect_aspect()
        if found:
            w, h, src = found
            print(f"Screen aspect: {w}x{h} (auto-detected from {src})")
            return w, h
        print("Screen aspect: could not detect, using 16:9 (override with --aspect W:H)")
        return 16, 9
    for sep in (":", "x", "/"):
        if sep in text:
            a, b = text.split(sep, 1)
            return int(a), int(b)
    sys.exit("--aspect must be 'auto' or like 16:9 / 16:10 / 1920x1080")


# ---------------------------------------------------------------------- adb
HINTS = (
    ("unauthorized", "phone is asking to allow USB debugging - tap Allow on the phone (tick 'Always allow')"),
    ("no devices", "waiting for a phone - plug it in with a USB cable and turn on USB debugging"),
    ("offline", "phone shows as offline - unplug and replug the cable"),
    ("insufficient permissions", "no permission to talk to the phone - install android-udev "
                                 "(sudo pacman -S android-udev) and replug"),
)


def explain(msg):
    low = msg.lower()
    for key, text in HINTS:
        if key in low:
            return text
    return msg


def launch_app(adb):
    """Open the app on the phone so plugging in is all you have to do."""
    try:
        r = subprocess.run([adb, "shell", "am", "start", "-n", "dev.phonetablet/.MainActivity"],
                           capture_output=True, text=True, timeout=10)
        out = r.stdout + r.stderr
        if r.returncode != 0 or "Error" in out:
            print("adb: could not open the app on the phone - is it installed? (run: phonetablet phone)")
        else:
            print("adb: opened Phone Tablet on the phone")
    except (OSError, subprocess.SubprocessError) as e:
        print(f"adb: could not open the app: {e}")


def adb_keeper(port, stop, connected, launch):
    """Keep `adb reverse` alive so unplugging/replugging the phone just works."""
    adb = shutil.which("adb")
    if not adb:
        print("adb not found - install it (Arch/CachyOS: sudo pacman -S android-tools) "
              "or run `adb reverse tcp:%d tcp:%d` yourself." % (port, port))
        return
    last = None
    while not stop.is_set():
        if not connected():
            try:
                r = subprocess.run([adb, "reverse", f"tcp:{port}", f"tcp:{port}"],
                                   capture_output=True, text=True, timeout=10)
                state = "ok" if r.returncode == 0 else (r.stderr.strip() or r.stdout.strip() or "adb error")
            except (OSError, subprocess.SubprocessError) as e:
                state = str(e)
            if state != last:
                last = state
                if state == "ok":
                    print("adb: phone found, USB link ready")
                    if launch:
                        launch_app(adb)
                else:
                    print("adb: " + explain(state))
        stop.wait(2.0)


# --------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Use an Android phone as a pen tablet (laptop side).")
    ap.add_argument("--port", type=int, default=40404)
    ap.add_argument("--aspect", default="auto", help="screen aspect the pad should match: auto, 16:9, 16:10 ...")
    ap.add_argument("--no-adb", action="store_true", help="don't run `adb reverse` automatically")
    ap.add_argument("--no-launch", action="store_true", help="don't open the app on the phone when it is plugged in")
    ap.add_argument("--dry-run", action="store_true", help="print events instead of creating a device")
    ap.add_argument("--screen", help="size/position the tablet is mapped to, as X,Y,W,H (default: ask the compositor)")
    ap.add_argument("--tablet-output", help="monitor name if the tablet is mapped to a single monitor (e.g. DP-1)")
    ap.add_argument("--capture-cmd", help="(testing) command that prints a PPM image instead of grim")
    ap.add_argument("--pick-cmd", help="command that prints 'X Y W H' to choose an area (default: slurp / slop)")
    args = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)   # so logs show up live under systemd

    aw, ah = parse_aspect(args.aspect)
    ymax = max(1, round(COORD_MAX * ah / aw))
    sink = (PrintSink if args.dry_run else UInputSink)(COORD_MAX, ymax)
    pen = Pen(sink, ymax)

    import areasel
    if args.screen:
        fixed = areasel.parse_rect(args.screen)
        geometry = lambda: fixed                                    # noqa: E731
    else:
        geometry = lambda: areasel.linux_geometry(args.tablet_output)   # noqa: E731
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

    ctl = areasel.AreaController(
        pen, geometry, lambda g: areasel.linux_pick(args.pick_cmd), notify_phone, (aw, ah),
        os.path.join(os.path.expanduser("~"), ".config", "phonetablet", "area.json"))
    areasel.start_control_server(ctl, args.port + 1)

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", args.port))
    srv.listen(2)

    stop = threading.Event()

    if not args.no_adb:
        threading.Thread(target=adb_keeper,
                         args=(args.port, stop, lambda: state["conn"] is not None, not args.no_launch),
                         daemon=True).start()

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

    print(f"Listening on 127.0.0.1:{args.port} - open the Phone Tablet app on the phone. Ctrl+C to quit.")
    try:
        while True:
            conn, _ = srv.accept()
            old = state["conn"]
            state["conn"] = conn
            pen.owner = conn
            if old is not None:      # a reconnect replaces the stale connection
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
