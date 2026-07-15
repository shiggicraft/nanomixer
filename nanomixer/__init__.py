"""nanomixer — configurator + runtime for the nanoKONTROL2 PipeWire mixer.

Packages:
    config/   config schema (dataclasses), TOML load/save, profiles.
    ipc/      Unix-socket protocol between the running runtime and the UI.
    runtime/  the runtime (successor of ~/.local/bin/nanokontrol_mixer.py), config-driven.
    ui/       PyQt6 configurator with a scale image of the device.
"""

__version__ = "1.0.0"
