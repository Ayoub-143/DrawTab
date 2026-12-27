# Phone Tablet

Use an Android phone as a pen tablet for your Linux laptop over USB. The laptop sees a real tablet
with a pressure axis, so Krita / GIMP / Photoshop (Wine) work normally. The phone has no pressure
sensor, so the app *simulates* pressure (see below).

```
phone touch -> Android app --TCP over USB (adb reverse)--> phonetablet daemon --uinput--> virtual pen tablet
```

## Setup (about 5 minutes, once)

On the laptop:

```
./setup.sh
```

That's the whole thing. It installs adb, allows virtual tablets (asks for sudo once), installs the
daemon as a background service that starts at every login, and then offers to build and install
the phone app for you (no Android Studio needed; it fetches JDK 25 and the Android SDK itself).

The only thing it can't do for you is switch on USB debugging on the phone, once:
Settings > About phone > tap *Build number* 7 times, then Settings > System > Developer options > *USB debugging*.
The script tells you this while it builds, and then waits for the phone.

## Daily use

Plug the phone in. The app opens by itself and the side panel turns green. Draw in the grey pad.
That's it: nothing to start on either device.

If the phone shows "Waiting for the laptop", it lists what to check. On the laptop:
`phonetablet status` / `phonetablet logs`.

## Commands

| Command | What it does |
|---|---|
| `phonetablet status` | Is the background service running? |
| `phonetablet logs` | Live log (shows plain-language hints like "tap Allow on the phone") |
| `phonetablet aspect 16:10` | Set the screen shape the pad matches (default `auto` detects it) |
| `phonetablet area` | Drag a box to limit the pen to part of the screen (`area reset` = whole screen) |
| `phonetablet phone` | Rebuild + reinstall the phone app (e.g. after an update) |
| `phonetablet restart` / `stop` / `start` | Control the service |
| `phonetablet uninstall` | Remove everything |

To update: unzip the new version and run `./setup.sh` again.

## Finding your place again

When you lift your finger, a yellow ring stays on the pad where you stopped. Touch down inside the ring (about 3.5 mm) and the pen snaps to that exact point, so the next stroke continues from it instead of a few pixels off. Touch outside the ring and nothing special happens. Turn it off with the **Last point** checkbox. Needs the app rebuilt once: `phonetablet phone`.

## Screen view and Big pad

**Screen view:** when you lift your finger, the pad on the phone shows a live picture of your drawing area (the whole screen, or the box from `phonetablet area`). Put your finger down and the picture hides so it doesn't get in the way. About 5 pictures a second, only while your finger is up. Turn it off with the **Screen view** checkbox.
Needs `grim` on Wayland (`sudo pacman -S grim`, setup tries to install it). On Windows it works without extras. The laptop's cursor shows in the picture on Linux, not on Windows.

**Big pad:** tap **Big pad** in the side panel. The pad takes the whole phone screen, and a small column of mini buttons floats in the top-right corner: **Exit**, **INK** (only in Precision mode), **Stylus**, **Area**, **Full**. Volume keys still change the pressure. **Exit** brings the normal layout back.

Both need the app rebuilt once: `phonetablet phone`.

## Limit the drawing area

Want the pen to cover only part of the screen (like picking a screenshot area)?

1. Tap **Area** on the phone (or run `phonetablet area` on the laptop).
2. Drag a box on the screen. Esc cancels.
3. Done: the phone pad now matches that box, and the pen can't leave it.

**Full** on the phone (or `phonetablet area reset`) goes back to the whole screen. Exact numbers also work:
`phonetablet area 200,100,800,500` (X,Y,width,height in pixels). The area is remembered after a restart.

- Needs `slurp` on Wayland (`sudo pacman -S slurp`; setup tries to install it) or `slop` on X11. Won't work on GNOME Wayland - use the exact-numbers form there.
- The **Area / Full** buttons need the app rebuilt once: `phonetablet phone`. The command line works without it.
- More than one monitor? The pen maps to all of them together. If you set Hyprland's `input:tablet:output` to one monitor, start the daemon with the same one: `--tablet-output DP-1`.

## Pressure ideas (all combine by multiplying)

| Control | What it does |
|---|---|
| **Volume +/-** | Base pressure, 5% steps. The left slider shows and sets the same value. |
| **Slider** (left) | Drag with your other thumb while drawing. |
| **Speed** | Slow = heavy, fast = light, like a real pen. Gives natural tapered flicks. |
| **Contact** | Uses finger contact area, auto-calibrated. Only works if your screen reports touch size; leave off otherwise. |
| **Ramp in** | Pressure eases in over the first ~140 ms, so strokes start softly. |
| **Taper out** | When you lift, a short fading tail is played so strokes end thin. |
| **Precision** | For accurate placement. Pressure locked at 100%. Your finger only *aims* (crosshair on the phone, brush outline on the laptop, no ink). Hold the big **INK** button with your other thumb to draw. |
| **Eraser** | Switches the tool to the pen's eraser end. |
| **Stylus btn** | Hold = the pen's side button. Bind it in Krita (e.g. pan, eyedropper). |

The ring that follows your finger grows with the pressure being sent. Only the first finger draws.

## Krita tips
- **Hyprland / other Wayland compositors:** if Krita's Tablet Tester only shows "pen near / pen away", run Krita in X11 mode:
  `QT_QPA_PLATFORM=xcb krita`. To make the app-menu launcher do that, run:
  `mkdir -p ~/.local/share/applications && sed 's|^Exec=|Exec=env QT_QPA_PLATFORM=xcb |' /usr/share/applications/org.kde.krita.desktop > ~/.local/share/applications/org.kde.krita.desktop`
- Settings > Configure Krita > Tablet Settings > *Tablet Tester* to check pressure is arriving.
- If pressure is dead on Wayland, use a recent Krita (5.2+) and leave the Tablet Input API on its default.
- Krita's own pressure curve (Tablet Settings > Pressure Curve) is the place to fine-tune the feel.
- With several monitors, map the tablet to the right screen in your desktop's tablet settings
  (KDE: System Settings > Drawing Tablet).

## Troubleshooting
- **Service won't start, log says `Cannot open /dev/uinput`:** log out and back in once (the permission
  rule applies to new sessions), or run `sudo setfacl -m u:$USER:rw /dev/uinput`.
- **`adb devices` shows `no permissions`:** `sudo pacman -S android-udev`, replug.
- **Phone says `unauthorized`:** tap *Allow* on the phone's prompt (tick *Always allow*).
- **Strokes look stretched:** `phonetablet aspect W:H` with the right shape, and map the tablet to the right screen.
- **App didn't open on plug-in:** open it once by hand; make sure it's installed (`phonetablet phone`).
- **Different port:** change `--port` in `~/.config/phonetablet/env` (`PHONETABLET_ARGS=--port N`) and `PORT` in `MainActivity.kt`.
- **Debug without a device:** `python3 daemon/phonetablet.py --dry-run --no-adb` prints the events.

## Files
- `setup.sh`, `install-phone.sh`, `uninstall.sh`, `common.sh` - setup tooling
- `daemon/phonetablet.py` - laptop daemon (stdlib only); the protocol is documented at the top
- `android/` - Kotlin app, no external dependencies, Gradle wrapper pinned. `PressureEngine.kt` has all the pressure logic.
