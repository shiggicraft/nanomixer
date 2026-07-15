"""PipeWire/WirePlumber access — plain subprocess helpers, no mido/Qt.

Used by both the runtime and the UI (the UI lists running streams & sinks).
Reading via ``pw-dump``, volume/mute via ``wpctl`` (global IDs == pw-dump IDs),
default sink / source lists via ``pactl`` (stable via names).
"""

from __future__ import annotations

import json
import subprocess
from typing import Any, Optional

# Streams considered playing media (mode="media")
MEDIA_ROLES = {"Music", "Video", "Movie", "Game", "Production"}


def run(cmd: list[str], capture: bool = False, timeout: float = 3.0) -> Optional[str]:
    try:
        if capture:
            return subprocess.check_output(
                cmd, stderr=subprocess.DEVNULL, timeout=timeout
            ).decode().strip()
        subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout
        )
        return None
    except Exception:
        return None


def run_shell(command: str, timeout: float = 3.0) -> None:
    """Free-text shell command (action=shell). Detached, errors swallowed."""
    try:
        subprocess.Popen(
            command, shell=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Reading streams
# ---------------------------------------------------------------------------
def get_streams() -> list[dict[str, Any]]:
    out = run(["pw-dump"], capture=True)
    if not out:
        return []
    try:
        nodes = json.loads(out)
    except json.JSONDecodeError:
        return []
    streams: list[dict[str, Any]] = []
    for n in nodes:
        if n.get("type") != "PipeWire:Interface:Node":
            continue
        info = n.get("info", {})
        props = info.get("props", {})
        if props.get("media.class") != "Stream/Output/Audio":
            continue
        pid = props.get("application.process.id")
        try:
            pid = int(pid) if pid is not None else None
        except (ValueError, TypeError):
            pid = None
        cv = props.get("channelVolumes")
        if not cv:
            params = info.get("params", {})
            props_params = params.get("Props", [])
            if props_params and isinstance(props_params, list):
                first = props_params[0]
                cv = first.get("channelVolumes") if isinstance(first, dict) else None
        streams.append({
            "id": n["id"],
            "binary": props.get("application.process.binary", ""),
            "app_name": props.get("application.name", ""),
            "media_name": props.get("media.name", ""),
            "role": props.get("media.role", ""),
            "category": props.get("media.category", ""),
            "pid": pid,
            "state": info.get("state", "unknown"),
            "cv": cv if cv else [],
        })
    return streams


def is_media_stream(s: dict[str, Any]) -> bool:
    """Heuristic for mode="media": collect playing app streams."""
    if s.get("role") in MEDIA_ROLES:
        return True
    if s.get("category") == "Playback":
        return True
    # no role info: a normal app playback stream -> counts as media
    return not s.get("role") and not s.get("category")


def running_apps() -> list[dict[str, str]]:
    """Unique running streams for the UI dropdown (binary/app_name)."""
    seen: dict[tuple[str, str], dict[str, str]] = {}
    for s in get_streams():
        key = (s["binary"], s["app_name"])
        if key in seen:
            continue
        seen[key] = {
            "binary": s["binary"],
            "app_name": s["app_name"],
            "media_name": s["media_name"],
        }
    return list(seen.values())


# ---------------------------------------------------------------------------
# Focused window (KDE/Wayland)
# ---------------------------------------------------------------------------
def get_focused_pid() -> Optional[int]:
    out = run(["kdotool", "getactivewindow", "getwindowpid"], capture=True)
    try:
        return int(out) if out else None
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Target resolution (compatible with the old runtime syntax + app:/media)
# ---------------------------------------------------------------------------
def resolve_target_nodes(target: Optional[str], streams: Optional[list] = None) -> list[str]:
    if target is None:
        return []
    if target == "master":
        return ["@DEFAULT_AUDIO_SINK@"]
    if target == "mic":
        return ["@DEFAULT_AUDIO_SOURCE@"]
    if streams is None:
        streams = get_streams()
    if target == "focused":
        pid = get_focused_pid()
        if pid is None:
            return []
        return [str(s["id"]) for s in streams if s["pid"] == pid]
    if target == "media":
        return [str(s["id"]) for s in streams if is_media_stream(s)]
    if target.startswith("binary:"):
        name = target[len("binary:"):]
        return [str(s["id"]) for s in streams if s["binary"] == name]
    if target.startswith("app:"):
        name = target[len("app:"):]
        return [str(s["id"]) for s in streams if s["app_name"] == name]
    return []


# ---------------------------------------------------------------------------
# Setting volume / mute / default sink
# ---------------------------------------------------------------------------
def set_volume_id(node_id: str, fraction: float) -> None:
    fraction = max(0.0, min(1.0, fraction))
    run(["wpctl", "set-volume", node_id, f"{fraction:.3f}"])


def set_mute_id(node_id: str, muted: bool) -> None:
    run(["wpctl", "set-mute", node_id, "1" if muted else "0"])


def set_default_sink(name: str) -> None:
    run(["pactl", "set-default-sink", name])


# ---------------------------------------------------------------------------
# Sink/source lists (UI: set_default_sink selection)
# ---------------------------------------------------------------------------
def _pactl_list(kind: str) -> list[dict[str, str]]:
    """kind = 'sinks' | 'sources'. Parses 'pactl list <kind>'."""
    out = run(["pactl", "list", kind], capture=True)
    if not out:
        return []
    items: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith(("Sink #", "Source #")):
            if cur:
                items.append(cur)
            cur = {}
        elif stripped.startswith("Name:"):
            cur["name"] = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("Description:"):
            cur["description"] = stripped.split(":", 1)[1].strip()
    if cur:
        items.append(cur)
    # filter out monitors
    return [i for i in items if i.get("name") and ".monitor" not in i["name"]]


def list_sinks() -> list[dict[str, str]]:
    default = run(["pactl", "get-default-sink"], capture=True) or ""
    sinks = _pactl_list("sinks")
    for s in sinks:
        s["default"] = "true" if s.get("name") == default else "false"
    return sinks


def list_sources() -> list[dict[str, str]]:
    default = run(["pactl", "get-default-source"], capture=True) or ""
    sources = _pactl_list("sources")
    for s in sources:
        s["default"] = "true" if s.get("name") == default else "false"
    return sources
