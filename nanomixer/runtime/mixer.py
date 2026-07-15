#!/usr/bin/env python3
"""nanoKONTROL2 Mixer — runtime, config-driven.

Successor of the hardcoded ~/.local/bin/nanokontrol_mixer.py. Behaviour without
a config file is identical to the old script (build_default_config()).

New vs. old:
  * Assignments come from ~/.config/nanokontrol-mixer/config.toml (profiles).
  * ALL buttons are freely assignable (including the S row, which was dead before).
  * Sliders/knobs: min/max, curve (linear/log), invert.
  * IPC server (Unix socket): broadcasts MIDI for the UI's live feedback and
    accepts commands (reload, learn) — the MIDI port stays open.
  * Hot-reload via IPC or SIGHUP, without closing the MIDI connection.

REQUIREMENT for LEDs: the nanoKONTROL2 must be in "External LED Mode".
"""

from __future__ import annotations

import signal
import sys
import threading
import time
from pathlib import Path
from typing import Optional

import mido

from .. import __version__, pw
from ..config import Config, build_default_config, load_config
from ..config.loader import CONFIG_PATH
from ..config.schema import ButtonAssign, ContinuousAssign
from ..ipc.protocol import default_socket_path
from ..ipc.server import Handlers, IpcServer

# playerctl commands for action=media
MEDIA_COMMANDS = {
    "play_pause": ["playerctl", "play-pause"],
    "stop": ["playerctl", "stop"],
    "next": ["playerctl", "next"],
    "previous": ["playerctl", "previous"],
    "shuffle": ["playerctl", "shuffle", "Toggle"],
}


def log(*args: object) -> None:
    print(*args, file=sys.stderr, flush=True)


class Mixer:
    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.config_path = Path(config_path) if config_path else CONFIG_PATH

        # --- config + derived structures (guarded by _cfg_lock) ---
        self._cfg_lock = threading.Lock()
        self.cfg: Config = build_default_config()
        self.apply_config(self.cfg)

        # --- audio state ---
        self.target_frac: dict[str, float] = {}   # target string -> last fraction
        self.target_mute: dict[str, bool] = {}     # target string -> muted?
        self.solo_active: Optional[str] = None     # active solo target (toggle)

        # --- MIDI/LED ---
        self.out_port = None
        self._throttle: dict = {}
        self._button_last: dict[str, float] = {}
        self.led_states: dict[int, str] = {}
        self._led_lock = threading.Lock()
        self._blink_phase = False
        self._recent_sends: dict[int, float] = {}
        self._send_lock = threading.Lock()
        self._play_led = "on"  # maintained by player_status_watcher

        # --- learn ---
        self._learn_lock = threading.Lock()
        self._learn_element: Optional[str] = None

        # --- IPC / reload ---
        self.ipc: Optional[IpcServer] = None
        self._reload_event = threading.Event()
        self._stop = False

    # ======================================================================
    # Config application
    # ======================================================================
    def apply_config(self, cfg: Config) -> None:
        """Apply a config and rebuild lookup structures. Thread-safe."""
        profile = cfg.active()
        device = cfg.device
        rp = cfg.runtime

        # persistent targets (binary:/app:) for the watcher
        persistent: dict[str, ContinuousAssign] = {}
        continuous_targets: list[str] = []
        solo_exempt: set[str] = set()
        for idx, a in {**profile.sliders, **profile.knobs}.items():
            t = a.resolve_target()
            if t is None:
                continue
            continuous_targets.append(t)
            if a.solo_exempt:
                solo_exempt.add(t)
            if t.startswith(("binary:", "app:")):
                persistent[t] = a

        with self._cfg_lock:
            self.cfg = cfg
            self.profile = profile
            self.device = device
            self.rp = rp
            self.persistent_targets = persistent
            self.continuous_targets = sorted(set(continuous_targets))
            self.solo_exempt_targets = solo_exempt

    def snapshot(self):
        with self._cfg_lock:
            return self.profile, self.device, self.rp

    # ======================================================================
    # LED control (with echo tracking, as in the old script)
    # ======================================================================
    def send_led_raw(self, cc: int, on: bool) -> None:
        if self.out_port is None:
            return
        with self._send_lock:
            self._recent_sends[cc] = time.monotonic()
        try:
            self.out_port.send(mido.Message("control_change", control=cc, value=127 if on else 0))
        except Exception:
            pass

    def is_echo(self, cc: int) -> bool:
        with self._send_lock:
            last = self._recent_sends.get(cc, 0.0)
        return (time.monotonic() - last) < self.rp.echo_window

    def set_led(self, cc: int, state: str) -> None:
        """state: 'on' | 'off' | 'blink'."""
        with self._led_lock:
            if self.led_states.get(cc) == state:
                return
            self.led_states[cc] = state
        if state == "on":
            self.send_led_raw(cc, True)
        elif state == "off":
            self.send_led_raw(cc, False)
        # 'blink' is served by the blinker thread

    def led_blinker(self) -> None:
        while not self._stop:
            time.sleep(self.rp.led_blink_half)
            self._blink_phase = not self._blink_phase
            with self._led_lock:
                blinking = [cc for cc, st in self.led_states.items() if st == "blink"]
            for cc in blinking:
                self.send_led_raw(cc, self._blink_phase)

    def player_status_watcher(self) -> None:
        while not self._stop:
            time.sleep(self.rp.player_poll_sec)
            status = pw.run(["playerctl", "status"], capture=True)
            self._play_led = "blink" if status == "Paused" else "on"
            self.refresh_leds()

    # ----- desired LED states from config + state ------------------------
    def desired_led(self, element_id: str, b: ButtonAssign) -> str:
        if not b.is_assigned or b.led == "off":
            return "off"
        if b.led == "on":
            return "on"
        # follow
        if b.action == "toggle_mute":
            target = self._button_target(element_id, b)
            if target and self.target_mute.get(target, False):
                return "blink"
            return "on"
        if b.action == "media" and b.media_key == "play_pause":
            return self._play_led
        if b.action == "solo":
            target = self._button_target(element_id, b)
            return "blink" if self.solo_active == target else "on"
        return "on"

    def refresh_leds(self) -> None:
        if self.out_port is None:
            return
        profile, device, _ = self.snapshot()
        for element_id, b in profile.buttons.items():
            cc = device.cc_for(element_id)
            if cc is None:
                continue
            self.set_led(cc, self.desired_led(element_id, b))

    # ======================================================================
    # Startup animation (like old, then LEDs from config)
    # ======================================================================
    def startup_animation(self) -> None:
        if self.out_port is None:
            return
        _, device, _ = self.snapshot()
        columns = [
            [device.buttons_s[i], device.buttons_m[i], device.buttons_r[i]] for i in range(8)
        ]
        transport_ccs = list(device.transport.values())
        for col in columns:
            for cc in col:
                self.send_led_raw(cc, True)
            time.sleep(0.06)
        for cc in transport_ccs:
            self.send_led_raw(cc, True)
            time.sleep(0.06)
        time.sleep(0.4)
        all_ccs = [cc for col in columns for cc in col] + transport_ccs
        for cc in all_ccs:
            self.send_led_raw(cc, False)
            with self._led_lock:
                self.led_states[cc] = "off"
        time.sleep(0.25)
        self.refresh_leds()

    def shutdown_leds(self) -> None:
        if self.out_port is None:
            return
        _, device, _ = self.snapshot()
        ccs = (
            device.buttons_s + device.buttons_m + device.buttons_r
            + list(device.transport.values())
            + list(device.marker.values())
            + list(device.track.values())
        )
        for cc in ccs:
            self.send_led_raw(cc, False)

    # ======================================================================
    # Writing volume (throttled, like old)
    # ======================================================================
    @staticmethod
    def curve_value(a: ContinuousAssign, value127: int) -> float:
        raw = value127 / 127.0
        if a.invert:
            raw = 1.0 - raw
        if a.curve == "log":
            # dB taper: fine resolution at the bottom, ~-60 dB at zero
            import math
            f = math.pow(10.0, (raw - 1.0) * 3.0) if raw > 0 else 0.0
        else:
            f = raw
        out = a.min + f * (a.max - a.min)
        return max(0.0, min(1.0, out))

    def throttled_set(self, target: str, fraction: float) -> None:
        rp = self.rp
        state = self._throttle.setdefault(
            target, {"pending": None, "last_apply": 0.0, "lock": threading.Lock(), "timer": None}
        )
        with state["lock"]:
            state["pending"] = fraction
            if state["timer"] is not None:
                return
            now = time.monotonic()
            wait = rp.throttle_ms / 1000.0 - (now - state["last_apply"])
            if wait <= 0:
                threading.Thread(target=self._apply, args=(target, state), daemon=True).start()
            else:
                state["timer"] = threading.Timer(wait, self._apply, args=(target, state))
                state["timer"].daemon = True
                state["timer"].start()

    def _apply(self, target: str, state: dict) -> None:
        with state["lock"]:
            val = state["pending"]
            state["pending"] = None
            state["timer"] = None
            state["last_apply"] = time.monotonic()
        if val is not None:
            self.set_volume(target, val)

    def set_volume(self, target: str, fraction: float) -> None:
        for nid in pw.resolve_target_nodes(target):
            pw.set_volume_id(nid, fraction)

    def set_target_mute(self, target: str, muted: bool) -> None:
        self.target_mute[target] = muted
        for nid in pw.resolve_target_nodes(target):
            pw.set_mute_id(nid, muted)

    # ======================================================================
    # Watcher — drift/new/resume for persistent targets
    # ======================================================================
    def watcher_loop(self) -> None:
        known: set[int] = set()
        states: dict[int, str] = {}
        while not self._stop:
            time.sleep(self.rp.watch_interval)
            try:
                streams = pw.get_streams()
            except Exception:
                continue
            with self._cfg_lock:
                persistent = self.persistent_targets
            current: set[int] = set()
            for s in streams:
                sid = s["id"]
                current.add(sid)
                cur_state = s["state"]
                prev_state = states.get(sid)

                target = None
                assign = None
                for cand in (f"binary:{s['binary']}", f"app:{s['app_name']}"):
                    if cand in persistent:
                        target, assign = cand, persistent[cand]
                        break
                if target is None:
                    states[sid] = cur_state
                    continue

                expected = self.target_frac.get(target, assign.default)
                is_new = sid not in known
                became_running = cur_state == "running" and prev_state not in ("running", None)
                drifted = (not self._matches(s["cv"], expected)) if s["cv"] else False

                if is_new or became_running or drifted:
                    reason = "new" if is_new else ("resume" if became_running else "drift")
                    pw.set_volume_id(str(sid), expected)
                    if self.target_mute.get(target, False):
                        pw.set_mute_id(str(sid), True)
                    log(f"  watcher: {reason} {target} ({sid}) -> {expected:.0%}")
                states[sid] = cur_state

            for sid in list(states):
                if sid not in current:
                    del states[sid]
            known = current

    def _matches(self, actual_cv: list, expected: float) -> bool:
        if not actual_cv:
            return False
        a = max(actual_cv)
        cubic = expected ** 3
        tol = self.rp.vol_tolerance
        return abs(a - expected) <= tol or abs(a - cubic) <= tol

    # ======================================================================
    # Event routing
    # ======================================================================
    def route(self, element_id: str, value: int) -> None:
        profile, _, _ = self.snapshot()
        if element_id.startswith("slider"):
            self._handle_continuous(profile.slider(int(element_id[6:])), value)
        elif element_id.startswith("knob"):
            self._handle_continuous(profile.knob(int(element_id[4:])), value)
        else:
            self._handle_button(element_id, profile.button(element_id), value)

    def _handle_continuous(self, a: ContinuousAssign, value: int) -> None:
        target = a.resolve_target()
        if target is None:
            return
        frac = self.curve_value(a, value)
        self.target_frac[target] = frac
        self.throttled_set(target, frac)

    def _button_target(self, element_id: str, b: ButtonAssign) -> Optional[str]:
        idx = b.target_slider_index()
        if idx is None:
            return None
        profile, _, _ = self.snapshot()
        return profile.slider(idx).resolve_target()

    def _handle_button(self, element_id: str, b: ButtonAssign, value: int) -> None:
        if value < 64 or b.action == "none":
            return
        now = time.monotonic()
        if now - self._button_last.get(element_id, 0.0) < self.rp.transport_debounce:
            return
        self._button_last[element_id] = now

        if b.action == "toggle_mute":
            target = self._button_target(element_id, b)
            if target:
                self.set_target_mute(target, not self.target_mute.get(target, False))
                log(f"  {element_id}: {target} {'MUTED' if self.target_mute[target] else 'unmuted'}")
        elif b.action == "solo":
            self._do_solo(self._button_target(element_id, b))
        elif b.action == "reset_volume":
            self._do_reset(b)
        elif b.action == "media":
            cmd = MEDIA_COMMANDS.get(b.media_key)
            if cmd:
                log(f"  {element_id}: media {b.media_key}")
                pw.run(cmd)
        elif b.action == "set_default_sink":
            if b.sink:
                log(f"  {element_id}: default-sink -> {b.sink}")
                pw.set_default_sink(b.sink)
        elif b.action == "shell":
            if b.command.strip():
                log(f"  {element_id}: shell -> {b.command}")
                pw.run_shell(b.command)
        self.refresh_leds()

    def _do_solo(self, this_target: Optional[str]) -> None:
        if this_target is None:
            return
        exempt = self.solo_exempt_targets  # left untouched
        if self.solo_active is None:
            for t in self.continuous_targets:
                if t in exempt:
                    continue
                self.set_target_mute(t, t != this_target)
            self.solo_active = this_target
            kept = ", ".join(sorted(exempt))
            log(f"  solo: only {this_target}" + (f" (+ exempt: {kept})" if kept else ""))
        else:
            for t in self.continuous_targets:
                if t in exempt:
                    continue
                self.set_target_mute(t, False)
            self.solo_active = None
            log("  solo: off")

    def _do_reset(self, b: ButtonAssign) -> None:
        idx = b.target_slider_index()
        if idx is None:
            return
        profile, _, _ = self.snapshot()
        a = profile.slider(idx)
        target = a.resolve_target()
        if target is None:
            return
        self.target_frac[target] = a.default
        self.set_volume(target, a.default)
        log(f"  reset {target} -> {a.default:.0%}")

    # ======================================================================
    # MIDI dispatch + learn
    # ======================================================================
    def dispatch(self, msg) -> None:
        if msg.type != "control_change":
            return
        cc, val = msg.control, msg.value
        if self.is_echo(cc):
            return
        _, device, _ = self.snapshot()
        element = device.element_for_cc(cc)

        if self.ipc:
            self.ipc.broadcast_midi("cc", cc, val, element)

        with self._learn_lock:
            learn_el = self._learn_element
        if learn_el is not None:
            self._finish_learn(learn_el, cc)
            return

        if element is None:
            return
        self.route(element, val)

    def _finish_learn(self, element: str, cc: int) -> None:
        _, device, _ = self.snapshot()
        conflict = device.element_for_cc(cc)
        if conflict == element:
            conflict = None
        with self._learn_lock:
            self._learn_element = None
        log(f"  learn: {element} <- CC {cc}" + (f" (conflict: {conflict})" if conflict else ""))
        if self.ipc:
            self.ipc.notify_learned(element, "cc", cc, conflict)

    # ======================================================================
    # IPC handlers
    # ======================================================================
    def on_reload(self) -> tuple[bool, Optional[str]]:
        ok, err = self.reload_from_disk()
        return ok, err

    def on_learn(self, element: str) -> None:
        with self._learn_lock:
            self._learn_element = element
        log(f"  learn mode: waiting for MIDI for {element}")

    def on_learn_cancel(self) -> None:
        with self._learn_lock:
            self._learn_element = None

    def on_get_state(self) -> dict:
        return {
            "active_profile": self.cfg.active_profile,
            "mutes": dict(self.target_mute),
        }

    def hello_info(self) -> tuple[int, str]:
        return (self.cfg.version, self.cfg.active_profile)

    def reload_from_disk(self) -> tuple[bool, Optional[str]]:
        try:
            cfg = load_config(self.config_path)
            self.apply_config(cfg)
            self.refresh_leds()
            log(f"  reload ok — profile '{cfg.active_profile}'")
            return True, None
        except Exception as e:  # noqa: BLE001
            log(f"  reload ERROR: {e}")
            return False, str(e)

    def _reload_watcher(self) -> None:
        while not self._stop:
            self._reload_event.wait()
            self._reload_event.clear()
            if self._stop:
                break
            ok, err = self.reload_from_disk()
            if self.ipc:
                self.ipc.notify_reloaded(ok, err)

    # ======================================================================
    # Signals / lifecycle
    # ======================================================================
    def _on_sigterm(self, *_a) -> None:
        log("  shutdown — all LEDs off")
        self._stop = True
        self.shutdown_leds()
        if self.ipc:
            self.ipc.stop()
        sys.exit(0)

    def _on_sighup(self, *_a) -> None:
        log("  SIGHUP -> reload")
        self._reload_event.set()

    # ======================================================================
    # Start
    # ======================================================================
    def run(self) -> None:
        signal.signal(signal.SIGTERM, self._on_sigterm)
        signal.signal(signal.SIGINT, self._on_sigterm)
        signal.signal(signal.SIGHUP, self._on_sighup)

        # load config (file > defaults)
        self.apply_config(load_config(self.config_path))

        # MIDI output (LEDs)
        out_name = _find_output_port()
        if out_name:
            try:
                self.out_port = mido.open_output(out_name)
                log(f"led-output: {out_name}")
            except Exception as e:  # noqa: BLE001
                log(f"led-output error: {e} (LEDs disabled)")
        else:
            log("no nanoKONTROL2 output — LEDs disabled")

        # IPC server
        self.ipc = IpcServer(
            default_socket_path(),
            Handlers(
                on_reload=self.on_reload,
                on_learn=self.on_learn,
                on_learn_cancel=self.on_learn_cancel,
                on_get_state=self.on_get_state,
                hello_info=self.hello_info,
            ),
        )
        try:
            self.ipc.start()
            log(f"ipc: {default_socket_path()}")
        except Exception as e:  # noqa: BLE001
            log(f"ipc error: {e}")
            self.ipc = None

        # threads
        threading.Thread(target=self.watcher_loop, daemon=True).start()
        threading.Thread(target=self._reload_watcher, daemon=True).start()
        if self.out_port is not None:
            self.startup_animation()
            threading.Thread(target=self.led_blinker, daemon=True).start()
            threading.Thread(target=self.player_status_watcher, daemon=True).start()

        in_name = _find_input_port()
        log(f"listening: {in_name}  (nanomixer {__version__})")
        with mido.open_input(in_name) as p:
            for msg in p:
                if self._stop:
                    break
                if msg.type == "control_change":
                    self.dispatch(msg)


# ---------------------------------------------------------------------------
# Port detection (like the old script)
# ---------------------------------------------------------------------------
def _is_nk2(name: str) -> bool:
    up = name.upper().replace("0X0", "0X")
    return "NANOKONTROL" in up or "0X944:0X117" in up


def _find_input_port() -> str:
    for name in mido.get_input_names():
        if _is_nk2(name):
            return name
    raise RuntimeError("nanoKONTROL2 input not found")


def _find_output_port() -> Optional[str]:
    for name in mido.get_output_names():
        if _is_nk2(name):
            return name
    return None


def main() -> None:
    mixer = Mixer()
    try:
        mixer.run()
    except KeyboardInterrupt:
        mixer._on_sigterm()
    except Exception as e:  # noqa: BLE001
        log(f"fatal: {e}")
        mixer.shutdown_leds()
        sys.exit(1)


if __name__ == "__main__":
    main()
