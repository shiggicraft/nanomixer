# Contributing

Thanks for your interest! Here are the essentials.

## Layout

- `nanomixer/config/` — TOML schema (dataclasses), load/save, profiles. stdlib only.
- `nanomixer/ipc/` — Unix-socket protocol (newline JSON) between runtime & GUI. stdlib only.
- `nanomixer/pw.py` — PipeWire access (pw-dump/wpctl/pactl). No mido/Qt.
- `nanomixer/runtime/` — the config-driven runtime (MIDI, LEDs, watcher).
- `nanomixer/ui/` — the PyQt6 GUI.

## Tests

Most tests run without hardware:

```sh
bash run-tests.sh
```

- `config`, `ipc`, `runtime` need only Python (+ `tomli-w`); `runtime` stubs `mido`
  and mocks `pw`.
- `ui` is an offscreen smoke test (`QT_QPA_PLATFORM=offscreen`, needs `PyQt6`).

Real MIDI/LED/`wpctl`/`kdotool` can only be tested on a host with a device.

## Conventions

- Small, focused PRs. New runtime logic should come with a hardware-free test
  (see `tests/test_runtime.py` as a template).
- If you change **runtime code**, the running service must be **restarted**
  (`systemctl --user restart nanokontrol-mixer.service`) — "Apply" in the GUI only
  reloads the config data, not the Python code.

## Note

This project targets KDE Plasma / Wayland + PipeWire. Ports (X11 focus, GNOME,
PulseAudio-only) are welcome but should stay optional.
