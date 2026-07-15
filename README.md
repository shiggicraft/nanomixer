# nanomixer — a GUI configurator for a nanoKONTROL2 PipeWire mixer

<p align="center">
  <img src="docs/logo_preview.png" alt="nanomixer logo" width="360">
</p>

<p align="center">
  <img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-blue.svg">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-blue.svg">
  <img alt="Platform" src="https://img.shields.io/badge/Platform-KDE%20Plasma%20%2F%20Wayland-1d99f3.svg">
</p>

Turn a **Korg nanoKONTROL2** into a per-application audio mixer on **PipeWire + KDE
Plasma (Wayland)**. A small always-running service maps the device's faders, knobs
and buttons to actions (control an app's volume, mute, solo, switch the default
sink, run a shell command, …). This repository adds a **PyQt6 GUI** to configure
all of that visually — no editing Python by hand.

<p align="center">
  <img src="docs/preview.png" alt="Configurator window" width="720">
</p>

---

## Table of contents

- [Features](#features)
- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Installation (step by step)](#installation-step-by-step)
- [Using the configurator](#using-the-configurator)
- [The config file](#the-config-file)
- [Applying changes vs. restarting](#applying-changes-vs-restarting)
- [Troubleshooting](#troubleshooting)
- [Development & tests](#development--tests)
- [Project layout](#project-layout)
- [Legacy script](#legacy-script)
- [License](#license)

---

## Features

- **Scale image of the device** — 8 channel strips (fader, knob, S/M/R buttons) plus
  the transport / marker / track cluster. Click any element to assign it.
- **Live feedback** — move a real fader or press a button and the matching element
  lights up in the GUI.
- **MIDI-Learn** per element, with conflict detection.
- **Fader/knob modes**: focused window, all media, a specific program, system
  volume (default sink), microphone (default source), or unassigned. Per element:
  min/max range, curve (linear / logarithmic dB taper), invert, and **exempt from
  Solo**.
- **Button actions**: mute/unmute, solo (mute everything else), switch default
  sink, media control (playerctl), reset volume, or any **shell command**. LED per
  button: follow state / always on / always off.
- **Profiles**: create, rename, delete, import/export.
- **Program matching survives restarts** — a fader is bound to a program by its
  `application.process.binary` / `application.name`, not by a volatile stream id.

<p align="center">
  <img src="docs/dialog_preview.png" alt="Assignment dialog" width="440">
</p>

## How it works

Two processes:

1. **The runtime** (`nanomixer.runtime`) runs as a systemd **user service**. It owns
   the MIDI connection, drives the LEDs, and applies volume/mute via PipeWire.
2. **The GUI** (`nanomixer.ui`) is a separate app that writes a config file and asks
   the runtime to reload it.

They talk over a **Unix domain socket** (`$XDG_RUNTIME_DIR/nanokontrol-mixer.sock`,
newline-delimited JSON). The runtime broadcasts every incoming MIDI event (that is
how the GUI shows live feedback and does MIDI-Learn); the GUI sends commands back
(`reload`, `learn`, …). The GUI **never** touches the device directly — that avoids
ALSA conflicts and keeps the LEDs alive. Reload is a **hot-reload**: the config is
re-read **without** closing the MIDI port.

## Requirements

- **KDE Plasma on Wayland** (the "focused program" mode uses `kdotool`; everything
  else works on other setups too).
- **PipeWire + WirePlumber** (`wpctl`, `pw-dump`) and `pactl` (from `pipewire-pulse`).
- **Python 3.11+**.
- Python packages: `PyQt6`, `mido`, `python-rtmidi`, `tomli-w`
  (config *reading* uses the stdlib `tomllib`; `tomli-w` is only needed to *write*).
- Optional: `playerctl` (media buttons), `kdotool` (focused-window mode).

> ⚠️ **Important about Python:** the service and the GUI launcher use
> `/usr/bin/python3` (the system Python). If you have Anaconda/Miniconda, your shell's
> `python3` may be a *different* interpreter. Install the Python packages into the
> **system** Python, or adjust the launcher/unit (see [Troubleshooting](#troubleshooting)).

## Installation (step by step)

### 1. Get the code

```sh
git clone https://github.com/USER/REPO.git nanomixer
cd nanomixer
```

You can clone it anywhere — the installer writes the actual path into the service
and the launcher.

### 2. Install the dependencies

**Arch / CachyOS / Manjaro:**

```sh
# GUI + MIDI + PipeWire control
sudo pacman -S --needed python-pyqt6 python-mido python-rtmidi wireplumber

# Optional: media buttons (play/pause/next/…) and focused-window mode
sudo pacman -S --needed playerctl        # media control
# kdotool is in the AUR (needed only for the "focused program" fader mode):
#   yay -S kdotool      # or: paru -S kdotool

# tomli-w (to let the GUI write the config). Try the package first:
sudo pacman -S --needed python-tomli-w 2>/dev/null \
  || /usr/bin/python3 -m pip install --user --break-system-packages tomli-w
```

**Debian / Ubuntu:**

```sh
sudo apt update
sudo apt install -y python3-pyqt6 python3-mido python3-rtmidi \
                    wireplumber pipewire-pulse playerctl
/usr/bin/python3 -m pip install --user tomli-w    # if python3-tomli-w is unavailable
```

**Fedora:**

```sh
sudo dnf install -y python3-pyqt6 python3-mido python3-rtmidi \
                    wireplumber pipewire-pulseaudio playerctl
/usr/bin/python3 -m pip install --user tomli-w
```

**Any distro (pip only):** make sure `wireplumber` (for `wpctl`) and `pipewire-pulse`
(for `pactl`) are installed, then:

```sh
/usr/bin/python3 -m pip install --user PyQt6 mido python-rtmidi tomli-w
```

Check everything is visible to the system Python:

```sh
/usr/bin/python3 -c "import mido, PyQt6.QtCore, tomllib, tomli_w; print('deps OK')"
```

### 3. Run the installer

```sh
bash install.sh
```

It backs up any existing service, installs the systemd unit, the GUI launcher
(`~/.local/bin/nanomixer-config`), the app icon and the `.desktop` entry, creates a
starter config if you don't have one, and (re)starts the service. It never deletes
anything of yours.

### 4. Put the device in External LED Mode (for LED feedback)

LEDs are optional but nice. Use Korg's **KORG KONTROL Editor** once to set the
nanoKONTROL2 to *External LED Mode* (LED Mode = External). Volume/mute control works
regardless.

### 5. Launch the GUI

```sh
nanomixer-config
```

(or find **"nanoKONTROL2 Mixer"** in your application launcher). Move a fader on the
device — the matching element in the GUI should light up.

## Using the configurator

- **Click** any element (fader / knob / button) to open its assignment dialog.
- Assigned elements are highlighted; unassigned ones are greyed out.
- **Assign a program**: set a fader's mode to *Specific program*, then pick from the
  **Running now** list (populated from apps that currently play audio) or type the
  program name. It is matched by binary/app name, so it keeps working after the app
  restarts.
- **MIDI-Learn**: click *MIDI-Learn* in the dialog, then move the control on the
  device to (re)assign its CC. Conflicts are shown.
- **Exempt from Solo**: tick this on a fader so it stays audible even when another
  channel is switched to Solo.
- **Profiles**: use the buttons in the header to create / rename / delete, and
  Import / Export a profile as a standalone `.toml`.
- **Save** writes the config file; **Apply** writes it *and* reloads the runtime.

## The config file

`~/.config/nanokontrol-mixer/config.toml` — one file, multiple profiles,
hand-editable. Short excerpt:

```toml
version = 1
active_profile = "default"

[device]                  # CC mapping, overridable via MIDI-Learn
sliders   = [0,1,2,3,4,5,6,7]
knobs     = [16,17,18,19,20,21,22,23]

[profiles.default]
label = "Default"

[profiles.default.sliders.2]     # fader 2 (key = channel 1..8)
mode = "binary"                  # focused | media | binary | master | mic | none
match_by = "binary"; match_value = "Discord"
min = 0.0; max = 1.0; curve = "linear"   # linear | log
invert = false; default = 0.80; solo_exempt = false

[profiles.default.buttons.m2]    # button id: s1..r8, play/stop/…, marker_*, track_*
action = "toggle_mute"           # none|toggle_mute|solo|set_default_sink|shell|reset_volume|media
target = "slider:2"; led = "follow"      # follow | on | off
```

Without a config file, the runtime uses built-in defaults, so it behaves like a
sensible out-of-the-box mixer.

## Applying changes vs. restarting

- Changed something **in the GUI**? → **Apply** (hot-reload; MIDI stays connected).
- Updated the **code** (e.g. after `git pull`)? → **restart the service**, because a
  reload only re-reads config *data*, not Python code:

  ```sh
  systemctl --user restart nanokontrol-mixer.service
  ```

## Troubleshooting

**`ModuleNotFoundError: PyQt6` (or `mido`/`tomli_w`) when starting the GUI**
The launcher uses `/usr/bin/python3`. Install the packages into that interpreter
(see step 2) — not only into a conda/venv. Check with:
`/usr/bin/python3 -c "import PyQt6, mido, tomli_w"`.

**The taskbar shows a generic icon**
Re-run `bash install.sh` (installs the icon + `.desktop`), relaunch the app, and if
KDE still caches the old icon, restart the shell:
`kquitapp6 plasmashell; kstart plasmashell &` (or log out/in).

**No live feedback / "runtime offline" in the title bar**
The service isn't running or the device isn't connected. Check:
`systemctl --user status nanokontrol-mixer.service` and
`journalctl --user -u nanokontrol-mixer.service -e`.

**Volume/LEDs don't react**
Make sure `wpctl` works (`wpctl status`) and the device shows up
(`mido`/ALSA sees "nanoKONTROL2"). LEDs additionally need *External LED Mode*.

**Solo mutes an exempt channel anyway**
You changed runtime behaviour — restart the service (see above). "Apply" alone is
not enough for code changes.

## Development & tests

Most tests run without hardware (they stub `mido` and mock PipeWire):

```sh
bash run-tests.sh
```

- `test_config` / `test_ipc` / `test_runtime` need only Python (+ `tomli-w`).
- `test_ui_smoke` builds the whole window offscreen (`QT_QPA_PLATFORM=offscreen`,
  needs `PyQt6`).

See [CONTRIBUTING.md](CONTRIBUTING.md) for the module layout and conventions.

## Project layout

```
nanomixer/
  pw.py           shared PipeWire access (pw-dump/wpctl/pactl) — no mido/Qt
  config/         TOML schema (dataclasses), load/save, profiles, import/export
  ipc/            Unix-socket protocol: runtime broadcasts MIDI, UI sends commands
  runtime/        the config-driven runtime (MIDI, LEDs, watcher)
  ui/             PyQt6 GUI: scale device image, element dialogs, live feedback
resources/        systemd unit, .desktop, GUI launcher, app icon
legacy/           the original single-file script this project grew out of
tests/            hardware-free tests + an offscreen UI smoke test
install.sh        installer (backups, idempotent)
```

## Legacy script

[`legacy/nanokontrol_mixer.py`](legacy/nanokontrol_mixer.py) is the original
single-file script this project started from, kept for reference. The current
runtime reproduces its default behaviour.

## License

[MIT](LICENSE) © the nanomixer contributors.
