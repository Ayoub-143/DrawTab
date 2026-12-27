# Phone Tablet on Windows

Same phone app, same features (Precision mode, pressure volume keys, eraser...), now with a Windows
laptop. This is separate from the Linux setup: nothing in the Linux files was changed.

The laptop side creates a real **pen** using Windows' built-in pen injection (Windows 10 version 1809
or newer, 64-bit). No driver to install. Apps that use Windows Ink (Krita, Photoshop, Clip Studio,
Paint, OneNote...) see an ordinary pen with pressure and hover.

## Setup (once)

1. Double-click **`setup.bat`**.
2. It installs Python 3 (through winget, if you don't have it), downloads Google's adb tool, starts a
   background service that also starts at every sign-in, and then offers to put the app on your phone.
3. On the phone (one time): Settings > About phone > tap *Build number* 7 times, then Settings > System >
   Developer options > turn on *USB debugging*. Tap **Allow** when the phone asks.

### Getting the app onto the phone (pick one)
- **Easiest if you already built it on Linux:** copy `app-debug.apk` to the Windows PC and run
  `setup.bat`, then answer Enter at the app question, or later:
  `phonetablet phone` (it picks up `phonetablet.apk` placed next to the scripts in
  `%LOCALAPPDATA%\phonetablet`), or `powershell -File install-phone.ps1 -Apk C:\path\app-debug.apk`.
  (The Linux build puts it at `android/app/build/outputs/apk/debug/app-debug.apk`.)
- **Build it on Windows:** just answer Enter at the app question. It downloads JDK 17 and the Android
  SDK (about 1 GB, one time) and builds. Use `phonetablet phone rebuild` to build again later.

## Daily use
Plug the phone in. The app opens by itself, the side panel turns green, draw in the grey pad.

## Check the pen without the phone
Open Paint or Krita (in Krita: Settings > Configure Krita > Tablet Settings > *Windows Ink*), then run

    phonetablet selftest

A diagonal line with rising pressure is drawn after 3 seconds. If that works, the Windows side is fine.

## Commands (open a new terminal after setup)
| Command | What it does |
|---|---|
| `phonetablet status` | Is it running? Shows the last log lines |
| `phonetablet logs` | Live log |
| `phonetablet aspect 16:10` | Pad shape if the auto-detected one is wrong (`auto` resets it) |
| `phonetablet area` | Drag a box to limit the pen to part of the screen (`area reset` = whole screen) |
| `phonetablet selftest` | Draw a test line |
| `phonetablet phone` | (Re)install the app on the phone |
| `phonetablet restart` / `stop` / `start` | Control the service |
| `phonetablet uninstall` | Remove everything |

## Screen view and Big pad

**Screen view:** when you lift your finger, the pad on the phone shows a live picture of your drawing area (the whole screen, or the box from `phonetablet area`). Put your finger down and the picture hides so it doesn't get in the way. About 5 pictures a second, only while your finger is up. Turn it off with the **Screen view** checkbox.
Needs `grim` on Wayland (`sudo pacman -S grim`, setup tries to install it). On Windows it works without extras. The laptop's cursor shows in the picture on Linux, not on Windows.

**Big pad:** tap **Big pad** in the side panel. The pad takes the whole phone screen, and a small column of mini buttons floats in the top-right corner: **Exit**, **INK** (only in Precision mode), **Stylus**, **Area**, **Full**. Volume keys still change the pressure. **Exit** brings the normal layout back.

Both need the app rebuilt once: `phonetablet phone`.

## Limit the drawing area

1. Tap **Area** on the phone (or run `phonetablet area`).
2. Drag a box on the screen. Esc or right-click cancels.
3. The phone pad now matches that box.

**Full** on the phone (or `phonetablet area reset`) goes back. Exact numbers: `phonetablet area 200,100,800,500`. The app buttons need the app reinstalled once (`phonetablet phone rebuild`). The drag overlay uses Python's built-in tkinter (not tested on a real Windows machine yet).

## Notes and troubleshooting
- The pen is mapped to your **primary monitor**. To use another area:
  `python daemon\phonetablet_win.py --screen X,Y,WIDTH,HEIGHT`.
- **Krita:** use *Windows Ink* as the Tablet Input API (Settings > Configure Krita > Tablet Settings), restart Krita.
- **No pen events in an app that runs as administrator:** Windows blocks input into elevated programs.
  Run the daemon as administrator too, or run that app normally.
- **Phone never shows up in `adb devices`:** install your phone maker's USB driver (or Google's USB driver),
  use a data cable, and set USB mode to "File transfer".
- Log file: `%LOCALAPPDATA%\phonetablet\daemon.log`.
- Debug the injection: stop the service, then run `python daemon\phonetablet_win.py --debug --no-adb`.

## Honest status
The Windows daemon was tested for protocol handling and the Windows pen structures' memory layout on a
Linux test machine, not on a real Windows PC. The first real run is the real test, so please report
anything odd (`phonetablet logs` and `--debug` show exactly what is injected).
