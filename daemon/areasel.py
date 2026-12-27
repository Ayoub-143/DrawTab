#!/usr/bin/env python3
"""Active-area selection for Phone Tablet (shared by the Linux and Windows daemons).

The pen normally covers the whole screen. This module lets you drag a rectangle (like a
screenshot area); the phone pad is then mapped to just that rectangle.

  areasel.py ctl select          drag a rectangle on screen
  areasel.py ctl reset           back to the full screen
  areasel.py ctl set X,Y,W,H     exact rectangle in screen pixels
  areasel.py ctl status
"""
import glob
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import threading

MIN_SIZE = 40          # smallest area in pixels
PICK_TIMEOUT = 180     # seconds the user has to drag a rectangle


class AreaError(Exception):
    pass


# ------------------------------------------------------------ Linux helpers
def desktop_env():
    """Environment for talking to the desktop. A systemd user service does not have
    WAYLAND_DISPLAY & co, so look for them in the runtime dir."""
    env = dict(os.environ)
    rt = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env.setdefault("XDG_RUNTIME_DIR", rt)
    if not env.get("WAYLAND_DISPLAY"):
        socks = sorted(p for p in glob.glob(os.path.join(rt, "wayland-*")) if not p.endswith(".lock"))
        if socks:
            env["WAYLAND_DISPLAY"] = os.path.basename(socks[0])
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        dirs = [d for d in glob.glob(os.path.join(rt, "hypr", "*")) if os.path.isdir(d)]
        dirs.sort(key=os.path.getmtime, reverse=True)
        if dirs:
            env["HYPRLAND_INSTANCE_SIGNATURE"] = os.path.basename(dirs[0])
    if not env.get("SWAYSOCK"):
        socks = glob.glob(os.path.join(rt, "sway-ipc.*.sock"))
        if socks:
            env["SWAYSOCK"] = socks[0]
    if not env.get("WAYLAND_DISPLAY") and not env.get("DISPLAY") and os.path.exists("/tmp/.X11-unix/X0"):
        env["DISPLAY"] = ":0"
    return env


def _run(cmd, env=None, timeout=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _ints(text, n=4):
    try:
        vals = [int(float(v)) for v in text.split()]
    except ValueError:
        return None
    return vals[:n] if len(vals) >= n else None


def parse_rect(text):
    """'X,Y,W,H' or 'X Y W H' -> tuple of ints."""
    vals = _ints(text.replace(",", " "))
    if not vals or vals[2] <= 0 or vals[3] <= 0:
        raise AreaError("expected X,Y,WIDTH,HEIGHT  (for example 200,100,800,500)")
    return tuple(vals)


def linux_pick(pick_cmd=None):
    """Let the user drag a rectangle. Returns (x, y, w, h) in layout pixels."""
    env = desktop_env()
    if pick_cmd:
        cmd = shlex.split(pick_cmd)
    elif env.get("WAYLAND_DISPLAY") and shutil.which("slurp"):
        cmd = ["slurp", "-d", "-f", "%x %y %w %h"]
    elif env.get("DISPLAY") and shutil.which("slop"):
        cmd = ["slop", "-f", "%x %y %w %h"]
    elif env.get("WAYLAND_DISPLAY"):
        raise AreaError("slurp is not installed - install it (Arch/CachyOS: sudo pacman -S slurp)")
    else:
        raise AreaError("no area picker found - install slurp (Wayland) or slop (X11), "
                        "or use:  phonetablet area X,Y,W,H")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=PICK_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise AreaError("selection timed out")
    except OSError as e:
        raise AreaError(f"could not run {cmd[0]}: {e}")
    if r.returncode != 0:
        raise AreaError("selection cancelled")
    vals = _ints(r.stdout)
    if not vals or vals[2] <= 0 or vals[3] <= 0:
        raise AreaError(f"could not read the selection ({r.stdout.strip()!r})")
    return tuple(vals)


def _drm_size():
    best = None
    for status in glob.glob("/sys/class/drm/card*-*/status"):
        try:
            if open(status).read().strip() != "connected":
                continue
            mode = open(os.path.join(os.path.dirname(status), "modes")).read().split()[0]
            w, h = (int("".join(ch for ch in p if ch.isdigit())) for p in mode.split("x")[:2])
        except (OSError, IndexError, ValueError):
            continue
        internal = any(t in status for t in ("eDP", "LVDS", "DSI"))
        if best is None or (internal and not best[0]):
            best = (internal, w, h)
    return (0, 0, best[1], best[2]) if best else None


def linux_geometry(output=None):
    """Pixel rectangle (logical, layout coordinates) that the virtual tablet is mapped to:
    all monitors together, or just `output` when given."""
    env = desktop_env()
    rects = []
    out = _run(["hyprctl", "-j", "monitors"], env) if shutil.which("hyprctl") else None
    if out:
        try:
            for m in json.loads(out):
                if output and m.get("name") != output:
                    continue
                scale = float(m.get("scale") or 1) or 1.0
                w, h = m["width"] / scale, m["height"] / scale
                if int(m.get("transform", 0)) % 2:          # rotated 90/270 degrees
                    w, h = h, w
                rects.append((int(m["x"]), int(m["y"]), round(w), round(h)))
        except (ValueError, KeyError, TypeError):
            rects = []
    if not rects:
        out = _run(["swaymsg", "-t", "get_outputs", "-r"], env) if shutil.which("swaymsg") else None
        if out:
            try:
                for m in json.loads(out):
                    if not m.get("active", True) or (output and m.get("name") != output):
                        continue
                    r = m["rect"]
                    rects.append((r["x"], r["y"], r["width"], r["height"]))
            except (ValueError, KeyError, TypeError):
                rects = []
    if rects:
        x0 = min(r[0] for r in rects)
        y0 = min(r[1] for r in rects)
        x1 = max(r[0] + r[2] for r in rects)
        y1 = max(r[1] + r[3] for r in rects)
        return x0, y0, x1 - x0, y1 - y0
    if output:
        raise AreaError(f"could not find a monitor called {output!r}")
    size = _drm_size()
    if size:
        print("area: could not ask the compositor for monitor positions; assuming one unscaled screen "
              "(fix with --screen X,Y,W,H)")
        return size
    raise AreaError("could not work out the screen size - start the daemon with --screen X,Y,W,H")


# ---------------------------------------------------------- Windows overlay
def win_pick(geom):
    """Run the drag overlay in its own process (the daemon itself runs without a window)."""
    exe = sys.executable
    if os.path.basename(exe).lower() == "pythonw.exe":
        exe = os.path.join(os.path.dirname(exe), "python.exe")
    cmd = [exe, os.path.abspath(__file__), "overlay"] + [str(v) for v in geom]
    flags = 0x08000000 if sys.platform == "win32" else 0      # CREATE_NO_WINDOW
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=PICK_TIMEOUT, creationflags=flags)
    except subprocess.TimeoutExpired:
        raise AreaError("selection timed out")
    except OSError as e:
        raise AreaError(f"could not open the selection overlay: {e}")
    vals = _ints(r.stdout) if r.returncode == 0 else None
    if not vals or vals[2] <= 0 or vals[3] <= 0:
        raise AreaError("selection cancelled")
    return tuple(vals)


def overlay(gx, gy, gw, gh):
    """Dim the mapped screen area and let the user drag a rectangle. Prints 'x y w h'."""
    try:
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()      # same pixel units as the daemon
    except Exception:
        pass
    import tkinter as tk
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.35)
    root.geometry(f"{gw}x{gh}{gx:+d}{gy:+d}")
    cv = tk.Canvas(root, bg="black", highlightthickness=0, cursor="crosshair")
    cv.pack(fill="both", expand=True)
    cv.create_text(gw // 2, 40, fill="white", font=("Segoe UI", 18),
                   text="Drag to choose the drawing area   -   Esc or right-click to cancel")
    st = {"x": 0, "y": 0, "id": None}

    def press(e):
        st["x"], st["y"] = e.x, e.y
        st["id"] = cv.create_rectangle(e.x, e.y, e.x, e.y, outline="#4da3ff", width=3, fill="white")

    def drag(e):
        if st["id"] is not None:
            cv.coords(st["id"], st["x"], st["y"], e.x, e.y)

    def release(e):
        x0, x1 = sorted((st["x"], e.x))
        y0, y1 = sorted((st["y"], e.y))
        if x1 - x0 < 2 or y1 - y0 < 2:
            cancel()
            return
        print(gx + x0, gy + y0, x1 - x0, y1 - y0)
        root.destroy()

    def cancel(_e=None):
        root.destroy()
        sys.exit(1)

    cv.bind("<ButtonPress-1>", press)
    cv.bind("<B1-Motion>", drag)
    cv.bind("<ButtonRelease-1>", release)
    cv.bind("<Button-3>", cancel)
    root.bind("<Escape>", cancel)
    root.focus_force()
    root.mainloop()


# ---------------------------------------------------------------- controller
class AreaController:
    """Applies, remembers and announces the active area.

    geometry()  -> (x, y, w, h) the tablet is mapped to
    pick(geom)  -> (x, y, w, h) chosen by the user
    notify(w,h) -> tell the phone the new pad shape
    """

    def __init__(self, pen, geometry, pick, notify, base_aspect, save_path=None):
        self.pen = pen
        self.geometry = geometry
        self.pick = pick
        self.notify = notify
        self.base_aspect = base_aspect
        self.save_path = save_path
        self.rect = None
        self.busy = threading.Lock()
        self.restored = False

    # -- core
    def apply_rect(self, x, y, w, h, save=True):
        gx, gy, gw, gh = self.geometry()
        x0, y0 = max(x, gx), max(y, gy)
        x1, y1 = min(x + w, gx + gw), min(y + h, gy + gh)
        if x1 - x0 < MIN_SIZE or y1 - y0 < MIN_SIZE:
            raise AreaError(f"area is too small or outside the screen (screen is {gw}x{gh} at {gx},{gy}; "
                            f"minimum {MIN_SIZE} px)")
        self.pen.set_area((x0 - gx) / gw, (y0 - gy) / gh, (x1 - x0) / gw, (y1 - y0) / gh)
        self.rect = (x0, y0, x1 - x0, y1 - y0)
        self.notify(x1 - x0, y1 - y0)
        if save:
            self._save()
        print(f"area: pen limited to {x1 - x0}x{y1 - y0} px at ({x0},{y0})")
        return self.rect

    def reset(self):
        self.pen.set_area(0.0, 0.0, 1.0, 1.0)
        self.rect = None
        self.notify(*self.base_aspect)
        try:
            if self.save_path:
                os.remove(self.save_path)
        except OSError:
            pass
        print("area: pen back on the full screen")

    def select(self):
        if not self.busy.acquire(blocking=False):
            raise AreaError("a selection is already open on screen")
        try:
            geom = self.geometry()
            return self.apply_rect(*self.pick(geom))
        finally:
            self.busy.release()

    # -- persistence
    def _save(self):
        if not self.save_path or not self.rect:
            return
        try:
            os.makedirs(os.path.dirname(self.save_path), exist_ok=True)
            with open(self.save_path, "w") as f:
                json.dump({"rect": list(self.rect)}, f)
        except OSError:
            pass

    def restore(self):
        """Re-apply the area from the last session (once, best effort)."""
        if self.restored:
            return
        self.restored = True
        try:
            with open(self.save_path) as f:
                x, y, w, h = json.load(f)["rect"]
            self.apply_rect(x, y, w, h, save=False)
        except (OSError, ValueError, KeyError, TypeError, AreaError):
            pass

    def capture_rect(self):
        """What the phone should be shown: the chosen area, or the whole mapped screen."""
        return self.rect or self.geometry()

    def current_aspect(self):
        self.restore()
        return (self.rect[2], self.rect[3]) if self.rect else self.base_aspect

    def status(self):
        try:
            gx, gy, gw, gh = self.geometry()
            screen = f"screen {gw}x{gh} at {gx},{gy}"
        except AreaError as e:
            screen = f"screen unknown ({e})"
        if self.rect:
            return "area %d,%d,%d,%d  (%s)" % (*self.rect, screen)
        return f"full screen  ({screen})"

    # -- entry points
    def phone_request(self, line):
        """'R' = choose an area, 'R0' = back to full screen (from the phone's buttons)."""
        try:
            if line.strip() == "R0":
                self.reset()
            else:
                self.select()
        except AreaError as e:
            print(f"area: {e}")

    def command(self, text):
        """One control-port command -> one reply line."""
        parts = text.split(None, 1)
        cmd = parts[0].lower() if parts else ""
        arg = parts[1] if len(parts) > 1 else ""
        try:
            if cmd in ("select", "pick"):
                r = self.select()
                return "ok area %d,%d,%d,%d" % r
            if cmd in ("reset", "full", "clear"):
                self.reset()
                return "ok full screen"
            if cmd == "set":
                r = self.apply_rect(*parse_rect(arg))
                return "ok area %d,%d,%d,%d" % r
            if cmd == "status":
                return "ok " + self.status()
            return "error unknown command (use: select | reset | set X,Y,W,H | status)"
        except AreaError as e:
            return f"error {e}"


def start_control_server(ctl, port):
    """Tiny localhost server so `phonetablet area ...` can talk to the running daemon."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("127.0.0.1", port))
    except OSError as e:
        print(f"area: control port {port} unavailable ({e}); `phonetablet area` will not work")
        return
    srv.listen(2)

    def handle(conn):
        with conn:
            try:
                conn.settimeout(10)
                line = conn.makefile("r", encoding="utf-8", errors="replace").readline()
                conn.settimeout(None)
                conn.sendall((ctl.command(line.strip()) + "\n").encode())
            except OSError:
                pass

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(conn,), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()


def ctl_client(port, words):
    try:
        s = socket.create_connection(("127.0.0.1", port + 1), timeout=5)
    except OSError:
        print("Phone Tablet is not running (Linux: phonetablet start / Windows: phonetablet start).")
        return 1
    with s:
        s.settimeout(PICK_TIMEOUT + 10)
        try:
            s.sendall((" ".join(words) + "\n").encode())
            reply = s.makefile("r", encoding="utf-8", errors="replace").readline().strip()
        except OSError as e:
            print(f"no answer from Phone Tablet ({e})")
            return 1
    print(reply[3:].strip() if reply.startswith("ok") else reply)
    return 0 if reply.startswith("ok") else 1


def main(argv):
    if len(argv) >= 2 and argv[1] == "overlay" and len(argv) == 6:
        overlay(*(int(v) for v in argv[2:6]))
        return 0
    if len(argv) >= 3 and argv[1] == "ctl":
        port, words = 40404, argv[2:]
        if words[0] == "--port" and len(words) >= 3:
            port, words = int(words[1]), words[2:]
        return ctl_client(port, words)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
