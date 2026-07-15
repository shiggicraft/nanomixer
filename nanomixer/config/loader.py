"""Load/save the config as TOML + profile import/export.

Reading: stdlib ``tomllib`` (Python >= 3.11) — no external dependency.
Writing: ``tomli_w`` (only needed on the UI side, see README). If it is missing,
``save_config`` raises a clear error so the UI can prompt to install it.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

from .schema import Config, Profile, build_default_config

CONFIG_DIR = Path(
    os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")
) / "nanokontrol-mixer"
CONFIG_PATH = CONFIG_DIR / "config.toml"

_HEADER = (
    "# nanoKONTROL2 Mixer — Configuration\n"
    "# Managed by the GUI, but hand-editable. After editing, click 'Apply' in\n"
    "# the GUI or run: systemctl --user reload nanokontrol-mixer\n\n"
)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def load_config(path: Path | None = None) -> Config:
    """Load the config. If no file exists -> built-in defaults.

    A broken file does not crash the runtime: it falls back to defaults.
    """
    p = path or CONFIG_PATH
    if not p.exists():
        return build_default_config()
    try:
        with open(p, "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        # broken file -> defaults rather than a total runtime failure
        return build_default_config()
    return Config.from_dict(data)


def load_config_strict(path: Path | None = None) -> Config:
    """Like load_config, but raises on parse errors (for the UI/import)."""
    p = path or CONFIG_PATH
    with open(p, "rb") as f:
        data = tomllib.load(f)
    return Config.from_dict(data)


# ---------------------------------------------------------------------------
# Saving (atomic)
# ---------------------------------------------------------------------------
def save_config(cfg: Config, path: Path | None = None) -> Path:
    p = path or CONFIG_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    text = _serialize(cfg.to_dict())
    _atomic_write(p, text)
    return p


def _serialize(data: dict[str, Any]) -> str:
    try:
        import tomli_w

        return _HEADER + tomli_w.dumps(data)
    except ImportError:
        raise RuntimeError(
            "tomli_w is not installed — required to write the TOML config "
            "(pip install --user tomli-w)."
        )


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Profile import/export (standalone TOML file)
# ---------------------------------------------------------------------------
def export_profile(cfg: Config, profile_name: str, path: Path) -> Path:
    """Export a single profile as a standalone TOML file."""
    prof = cfg.profiles.get(profile_name)
    if prof is None:
        raise KeyError(f"profile '{profile_name}' does not exist")
    payload = {
        "nanomixer_profile": 1,
        "name": profile_name,
        "profile": prof.to_dict(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, _profile_header(profile_name) + _dumps(payload))
    return path


def import_profile(path: Path) -> tuple[str, Profile]:
    """Read an exported profile file -> (name, Profile)."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    if "profile" not in data:
        raise ValueError("not a valid nanomixer profile file")
    name = str(data.get("name") or path.stem)
    return name, Profile.from_dict(data["profile"])


def _dumps(data: dict[str, Any]) -> str:
    import tomli_w

    return tomli_w.dumps(data)


def _profile_header(name: str) -> str:
    return f"# nanomixer profile export: {name}\n\n"
