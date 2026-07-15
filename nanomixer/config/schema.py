"""Config schema as dataclasses.

Design goals:
  * Human-readable as TOML, hand-editable.
  * Robust loading: missing fields fall back to defaults, never a hard crash on
    runtime start. ``validate()`` collects problems as a list (for the UI) instead
    of raising.
  * The built-in defaults reproduce the previous behaviour of the script so the
    runtime behaves identically without a config file.

Element IDs (stable, used identically in config, UI and MIDI-Learn):
    slider1..slider8   faders
    knob1..knob8       knobs
    s1..s8 m1..m8 r1..r8   channel buttons (Solo/Mute/Rec rows)
    play stop rewind forward record cycle    transport
    marker_set marker_prev marker_next       marker
    track_prev track_next                    track
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Constants / allowed values
# ---------------------------------------------------------------------------
CONTINUOUS_MODES = ("focused", "media", "binary", "master", "mic", "none")
CURVES = ("linear", "log")
MATCH_BY = ("binary", "app_name")

BUTTON_ACTIONS = (
    "none",
    "toggle_mute",
    "solo",
    "set_default_sink",
    "shell",
    "reset_volume",
    "media",
)
MEDIA_KEYS = ("play_pause", "stop", "next", "previous", "shuffle")
LED_MODES = ("follow", "on", "off")

# Button element IDs
TRANSPORT_IDS = ("play", "stop", "rewind", "forward", "record", "cycle")
MARKER_IDS = ("marker_set", "marker_prev", "marker_next")
TRACK_IDS = ("track_prev", "track_next")


def slider_id(idx: int) -> str:
    return f"slider{idx}"


def knob_id(idx: int) -> str:
    return f"knob{idx}"


def channel_button_ids() -> list[str]:
    ids: list[str] = []
    for prefix in ("s", "m", "r"):
        ids.extend(f"{prefix}{i}" for i in range(1, 9))
    return ids


def all_button_ids() -> list[str]:
    """All assignable button element IDs in a sensible order."""
    return [*channel_button_ids(), *TRANSPORT_IDS, *MARKER_IDS, *TRACK_IDS]


# ---------------------------------------------------------------------------
# DeviceMap — CC mapping of the physical device
# ---------------------------------------------------------------------------
@dataclass
class DeviceMap:
    """CC numbers of the nanoKONTROL2. Overridable via MIDI-Learn."""

    sliders: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6, 7])
    knobs: list[int] = field(default_factory=lambda: [16, 17, 18, 19, 20, 21, 22, 23])
    buttons_s: list[int] = field(default_factory=lambda: [32, 33, 34, 35, 36, 37, 38, 39])
    buttons_m: list[int] = field(default_factory=lambda: [48, 49, 50, 51, 52, 53, 54, 55])
    buttons_r: list[int] = field(default_factory=lambda: [64, 65, 66, 67, 68, 69, 70, 71])
    transport: dict[str, int] = field(
        default_factory=lambda: {
            "play": 41, "stop": 42, "rewind": 43,
            "forward": 44, "record": 45, "cycle": 46,
        }
    )
    marker: dict[str, int] = field(
        default_factory=lambda: {"marker_set": 60, "marker_prev": 61, "marker_next": 62}
    )
    track: dict[str, int] = field(
        default_factory=lambda: {"track_prev": 58, "track_next": 59}
    )

    # -- element_id <-> cc -------------------------------------------------
    def cc_for(self, element_id: str) -> Optional[int]:
        return self._forward_map().get(element_id)

    def element_for_cc(self, cc: int) -> Optional[str]:
        return self._reverse_map().get(cc)

    def set_cc(self, element_id: str, cc: int) -> None:
        """Assign a new CC to an element (MIDI-Learn)."""
        if element_id.startswith("slider"):
            self.sliders[int(element_id[6:]) - 1] = cc
        elif element_id.startswith("knob"):
            self.knobs[int(element_id[4:]) - 1] = cc
        elif element_id.startswith("s") and element_id[1:].isdigit():
            self.buttons_s[int(element_id[1:]) - 1] = cc
        elif element_id.startswith("m") and element_id[1:].isdigit():
            self.buttons_m[int(element_id[1:]) - 1] = cc
        elif element_id.startswith("r") and element_id[1:].isdigit():
            self.buttons_r[int(element_id[1:]) - 1] = cc
        elif element_id in self.transport:
            self.transport[element_id] = cc
        elif element_id in self.marker:
            self.marker[element_id] = cc
        elif element_id in self.track:
            self.track[element_id] = cc
        else:
            raise KeyError(f"unknown element: {element_id}")

    def _forward_map(self) -> dict[str, int]:
        m: dict[str, int] = {}
        for i, cc in enumerate(self.sliders):
            m[slider_id(i + 1)] = cc
        for i, cc in enumerate(self.knobs):
            m[knob_id(i + 1)] = cc
        for i, cc in enumerate(self.buttons_s):
            m[f"s{i + 1}"] = cc
        for i, cc in enumerate(self.buttons_m):
            m[f"m{i + 1}"] = cc
        for i, cc in enumerate(self.buttons_r):
            m[f"r{i + 1}"] = cc
        m.update(self.transport)
        m.update(self.marker)
        m.update(self.track)
        return m

    def _reverse_map(self) -> dict[int, str]:
        # On (theoretical) CC collisions the first element in the order of
        # _forward_map wins — deterministic.
        rev: dict[int, str] = {}
        for eid, cc in self._forward_map().items():
            rev.setdefault(cc, eid)
        return rev

    def conflicts(self) -> dict[int, list[str]]:
        """CC -> list of elements if the same CC is assigned more than once."""
        by_cc: dict[int, list[str]] = {}
        for eid, cc in self._forward_map().items():
            by_cc.setdefault(cc, []).append(eid)
        return {cc: els for cc, els in by_cc.items() if len(els) > 1}

    # -- serialization -----------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "sliders": list(self.sliders),
            "knobs": list(self.knobs),
            "buttons_s": list(self.buttons_s),
            "buttons_m": list(self.buttons_m),
            "buttons_r": list(self.buttons_r),
            "transport": dict(self.transport),
            "marker": dict(self.marker),
            "track": dict(self.track),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "DeviceMap":
        base = cls()
        return cls(
            sliders=_int_list(d.get("sliders"), base.sliders),
            knobs=_int_list(d.get("knobs"), base.knobs),
            buttons_s=_int_list(d.get("buttons_s"), base.buttons_s),
            buttons_m=_int_list(d.get("buttons_m"), base.buttons_m),
            buttons_r=_int_list(d.get("buttons_r"), base.buttons_r),
            transport=_int_dict(d.get("transport"), base.transport),
            marker=_int_dict(d.get("marker"), base.marker),
            track=_int_dict(d.get("track"), base.track),
        )


# ---------------------------------------------------------------------------
# RuntimeParams — timing/tolerances (from the old script)
# ---------------------------------------------------------------------------
@dataclass
class RuntimeParams:
    watch_interval: float = 0.1
    throttle_ms: int = 30
    echo_window: float = 0.15
    led_blink_half: float = 0.4
    player_poll_sec: float = 0.6
    transport_debounce: float = 0.3
    vol_tolerance: float = 0.05

    def to_dict(self) -> dict[str, Any]:
        return {
            "watch_interval": self.watch_interval,
            "throttle_ms": self.throttle_ms,
            "echo_window": self.echo_window,
            "led_blink_half": self.led_blink_half,
            "player_poll_sec": self.player_poll_sec,
            "transport_debounce": self.transport_debounce,
            "vol_tolerance": self.vol_tolerance,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "RuntimeParams":
        base = cls()
        return cls(
            watch_interval=_num(d.get("watch_interval"), base.watch_interval),
            throttle_ms=int(_num(d.get("throttle_ms"), base.throttle_ms)),
            echo_window=_num(d.get("echo_window"), base.echo_window),
            led_blink_half=_num(d.get("led_blink_half"), base.led_blink_half),
            player_poll_sec=_num(d.get("player_poll_sec"), base.player_poll_sec),
            transport_debounce=_num(d.get("transport_debounce"), base.transport_debounce),
            vol_tolerance=_num(d.get("vol_tolerance"), base.vol_tolerance),
        )


# ---------------------------------------------------------------------------
# ContinuousAssign — assignment of a fader or knob
# ---------------------------------------------------------------------------
@dataclass
class ContinuousAssign:
    mode: str = "none"          # CONTINUOUS_MODES
    match_by: str = "binary"    # only relevant for mode=binary
    match_value: str = ""       # only relevant for mode=binary
    min: float = 0.0
    max: float = 1.0
    curve: str = "linear"       # CURVES
    invert: bool = False
    default: float = 0.80
    solo_exempt: bool = False   # stays active when another channel triggers Solo

    @property
    def is_assigned(self) -> bool:
        if self.mode == "none":
            return False
        if self.mode == "binary":
            return bool(self.match_value)
        return True

    def resolve_target(self) -> Optional[str]:
        """Internal target string the runtime understands.

        Compatible with the old syntax: focused|master|mic|binary:NAME|None.
        (app_name matching is expressed with the 'app:' prefix on the runtime side.)
        """
        if self.mode == "none":
            return None
        if self.mode in ("focused", "master", "mic", "media"):
            return self.mode
        if self.mode == "binary":
            if not self.match_value:
                return None
            prefix = "binary" if self.match_by == "binary" else "app"
            return f"{prefix}:{self.match_value}"
        return None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"mode": self.mode}
        if self.mode == "binary":
            d["match_by"] = self.match_by
            d["match_value"] = self.match_value
        d["min"] = self.min
        d["max"] = self.max
        d["curve"] = self.curve
        d["invert"] = self.invert
        d["default"] = self.default
        d["solo_exempt"] = self.solo_exempt
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ContinuousAssign":
        base = cls()
        return cls(
            mode=_choice(d.get("mode"), CONTINUOUS_MODES, base.mode),
            match_by=_choice(d.get("match_by"), MATCH_BY, base.match_by),
            match_value=str(d.get("match_value", base.match_value)),
            min=_num(d.get("min"), base.min),
            max=_num(d.get("max"), base.max),
            curve=_choice(d.get("curve"), CURVES, base.curve),
            invert=bool(d.get("invert", base.invert)),
            default=_num(d.get("default"), base.default),
            solo_exempt=bool(d.get("solo_exempt", base.solo_exempt)),
        )


# ---------------------------------------------------------------------------
# ButtonAssign — assignment of a button
# ---------------------------------------------------------------------------
@dataclass
class ButtonAssign:
    action: str = "none"        # BUTTON_ACTIONS
    target: str = ""            # e.g. "slider:1" (mute/solo/reset)
    command: str = ""           # for action=shell
    media_key: str = "play_pause"  # for action=media
    sink: str = ""              # for action=set_default_sink (node.name)
    led: str = "follow"         # LED_MODES

    @property
    def is_assigned(self) -> bool:
        return self.action != "none"

    def target_slider_index(self) -> Optional[int]:
        """Extract N from target='slider:N', 1-based."""
        if self.target.startswith("slider:"):
            try:
                return int(self.target.split(":", 1)[1])
            except ValueError:
                return None
        return None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"action": self.action}
        if self.action in ("toggle_mute", "solo", "reset_volume") and self.target:
            d["target"] = self.target
        if self.action == "shell":
            d["command"] = self.command
        if self.action == "media":
            d["media_key"] = self.media_key
        if self.action == "set_default_sink":
            d["sink"] = self.sink
        d["led"] = self.led
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ButtonAssign":
        base = cls()
        return cls(
            action=_choice(d.get("action"), BUTTON_ACTIONS, base.action),
            target=str(d.get("target", base.target)),
            command=str(d.get("command", base.command)),
            media_key=_choice(d.get("media_key"), MEDIA_KEYS, base.media_key),
            sink=str(d.get("sink", base.sink)),
            led=_choice(d.get("led"), LED_MODES, base.led),
        )


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------
@dataclass
class Profile:
    label: str = ""
    sliders: dict[int, ContinuousAssign] = field(default_factory=dict)
    knobs: dict[int, ContinuousAssign] = field(default_factory=dict)
    buttons: dict[str, ButtonAssign] = field(default_factory=dict)

    def slider(self, idx: int) -> ContinuousAssign:
        return self.sliders.get(idx, ContinuousAssign())

    def knob(self, idx: int) -> ContinuousAssign:
        return self.knobs.get(idx, ContinuousAssign())

    def button(self, element_id: str) -> ButtonAssign:
        return self.buttons.get(element_id, ButtonAssign())

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "sliders": {str(i): a.to_dict() for i, a in sorted(self.sliders.items())},
            "knobs": {str(i): a.to_dict() for i, a in sorted(self.knobs.items())},
            "buttons": {k: a.to_dict() for k, a in self.buttons.items()},
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Profile":
        sliders = {
            int(k): ContinuousAssign.from_dict(v)
            for k, v in (d.get("sliders") or {}).items()
        }
        knobs = {
            int(k): ContinuousAssign.from_dict(v)
            for k, v in (d.get("knobs") or {}).items()
        }
        buttons = {
            str(k): ButtonAssign.from_dict(v)
            for k, v in (d.get("buttons") or {}).items()
        }
        return cls(
            label=str(d.get("label", "")),
            sliders=sliders,
            knobs=knobs,
            buttons=buttons,
        )


# ---------------------------------------------------------------------------
# Config — root
# ---------------------------------------------------------------------------
CONFIG_VERSION = 1


@dataclass
class Config:
    version: int = CONFIG_VERSION
    active_profile: str = "default"
    device: DeviceMap = field(default_factory=DeviceMap)
    runtime: RuntimeParams = field(default_factory=RuntimeParams)
    profiles: dict[str, Profile] = field(default_factory=dict)

    def active(self) -> Profile:
        prof = self.profiles.get(self.active_profile)
        if prof is None:
            # never end up without a profile
            prof = Profile(label="Default")
            self.profiles[self.active_profile] = prof
        return prof

    def copy(self) -> "Config":
        import copy
        return copy.deepcopy(self)

    def validate(self) -> list[str]:
        """Collect problems as readable strings. Empty == all good."""
        problems: list[str] = []
        if not self.profiles:
            problems.append("no profiles defined")
        if self.active_profile not in self.profiles:
            problems.append(f"active profile '{self.active_profile}' does not exist")
        for cc, els in self.device.conflicts().items():
            problems.append(f"CC {cc} assigned twice: {', '.join(els)}")
        for name, prof in self.profiles.items():
            for idx, a in {**prof.sliders, **prof.knobs}.items():
                if a.min > a.max:
                    problems.append(f"{name}/channel {idx}: min > max")
                if a.mode == "binary" and not a.match_value:
                    problems.append(f"{name}/channel {idx}: binary mode without a program")
            for bid, b in prof.buttons.items():
                if b.action == "shell" and not b.command.strip():
                    problems.append(f"{name}/{bid}: shell action without a command")
                if b.action == "set_default_sink" and not b.sink:
                    problems.append(f"{name}/{bid}: no sink selected")
        return problems

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "active_profile": self.active_profile,
            "device": self.device.to_dict(),
            "runtime": self.runtime.to_dict(),
            "profiles": {name: p.to_dict() for name, p in self.profiles.items()},
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Config":
        profiles = {
            str(name): Profile.from_dict(pd)
            for name, pd in (d.get("profiles") or {}).items()
        }
        cfg = cls(
            version=int(d.get("version", CONFIG_VERSION)),
            active_profile=str(d.get("active_profile", "default")),
            device=DeviceMap.from_dict(d.get("device") or {}),
            runtime=RuntimeParams.from_dict(d.get("runtime") or {}),
            profiles=profiles,
        )
        if not cfg.profiles:
            cfg.profiles["default"] = build_default_config().profiles["default"]
        return cfg


# ---------------------------------------------------------------------------
# Defaults that reproduce the previous script behaviour
# ---------------------------------------------------------------------------
def build_default_config() -> Config:
    """Build the default config = current hardcoded behaviour of the script."""
    # slider targets from the old script (0-based there -> 1-based here)
    prof = Profile(label="Default")

    def cont(**kw: Any) -> ContinuousAssign:
        return ContinuousAssign(**kw)

    prof.sliders = {
        1: cont(mode="focused", default=0.80),
        2: cont(mode="binary", match_value="Discord", default=0.80),
        3: cont(mode="binary", match_value="feishin", default=0.70),
        4: cont(mode="binary", match_value="firefox", default=0.70),
        5: cont(mode="none"),
        6: cont(mode="none"),
        7: cont(mode="master", default=0.80),
        8: cont(mode="mic", default=0.85),
    }
    # Knob 8 controlled the microphone volume in the old script
    prof.knobs = {8: cont(mode="mic", default=0.85)}

    # M buttons: toggle_mute of the channel; R buttons: reset_volume; S: none (as before)
    for i in range(1, 9):
        prof.buttons[f"m{i}"] = ButtonAssign(
            action="toggle_mute", target=f"slider:{i}", led="follow"
        )
        prof.buttons[f"r{i}"] = ButtonAssign(
            action="reset_volume", target=f"slider:{i}", led="follow"
        )
        prof.buttons[f"s{i}"] = ButtonAssign(action="none", led="off")

    # Transport as in the old script (playerctl), now as media actions
    prof.buttons["play"] = ButtonAssign(action="media", media_key="play_pause", led="follow")
    prof.buttons["stop"] = ButtonAssign(action="media", media_key="stop", led="on")
    prof.buttons["rewind"] = ButtonAssign(action="media", media_key="previous", led="on")
    prof.buttons["forward"] = ButtonAssign(action="media", media_key="next", led="on")
    prof.buttons["cycle"] = ButtonAssign(action="media", media_key="shuffle", led="on")

    return Config(
        version=CONFIG_VERSION,
        active_profile="default",
        device=DeviceMap(),
        runtime=RuntimeParams(),
        profiles={"default": prof},
    )


# ---------------------------------------------------------------------------
# small, tolerant conversion helpers
# ---------------------------------------------------------------------------
def _num(v: Any, default: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _int_list(v: Any, default: list[int]) -> list[int]:
    if not isinstance(v, (list, tuple)):
        return list(default)
    out: list[int] = []
    for x in v:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            return list(default)
    return out


def _int_dict(v: Any, default: dict[str, int]) -> dict[str, int]:
    if not isinstance(v, dict):
        return dict(default)
    out: dict[str, int] = {}
    for k, x in v.items():
        try:
            out[str(k)] = int(x)
        except (TypeError, ValueError):
            continue
    return out or dict(default)


def _choice(v: Any, allowed: tuple[str, ...], default: str) -> str:
    return v if isinstance(v, str) and v in allowed else default
