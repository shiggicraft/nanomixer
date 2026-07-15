#!/usr/bin/env python3
"""
nanokontrol_mixer.py — per-app stream-volume mixer für PipeWire/KDE Wayland.
v5: echo-filter, schneller watcher, startup-animation.

VORAUSSETZUNG für LEDs: nanoKONTROL2 muss im "External LED Mode" sein.

slider → target syntax:
    "focused"        aktuell fokussierte fenster
    "master"         default audio sink (kopfhörer)
    "mic"            default audio source (mikrofon)
    "binary:NAME"    alle streams wo application.process.binary == NAME
    None             leer (slider macht nichts)
"""

import json
import signal
import subprocess
import sys
import threading
import time

import mido

# ============================================================================
# KONFIGURATION
# ============================================================================
SLIDER_TARGETS = {
    0: "focused",
    1: "binary:Discord",
    2: "binary:feishin",
    3: "binary:firefox",
    4: None,
    5: None,
    6: "master",
    7: "mic",
}

DEFAULT_VOLUMES = {
    "focused":        0.80,
    "binary:Discord": 0.80,
    "binary:feishin": 0.70,
    "binary:firefox": 0.70,
    "master":         0.80,
    "mic":            0.85,
}

# nanoKONTROL2 factory CC-mapping
SLIDER_CC = [0, 1, 2, 3, 4, 5, 6, 7]
KNOB_CC   = [16, 17, 18, 19, 20, 21, 22, 23]
S_CC      = [32, 33, 34, 35, 36, 37, 38, 39]
M_CC      = [48, 49, 50, 51, 52, 53, 54, 55]
R_CC      = [64, 65, 66, 67, 68, 69, 70, 71]

TRANSPORT_CC = {
    41: ("play",     ["playerctl", "play-pause"]),
    42: ("stop",     ["playerctl", "stop"]),
    43: ("previous", ["playerctl", "previous"]),
    44: ("next",     ["playerctl", "next"]),
    46: ("cycle",    ["playerctl", "shuffle", "Toggle"]),
}
PLAY_CC = 41

WATCH_INTERVAL     = 0.1   # neue-streams-scan (war 0.5 — schneller fängt YT-spike ab)
THROTTLE_MS        = 30
LED_BLINK_HALF     = 0.4
PLAYER_POLL_SEC    = 0.6
TRANSPORT_DEBOUNCE = 0.3
ECHO_WINDOW        = 0.15  # CC-input innerhalb X sek nach eigenem output → echo, ignorieren

# ============================================================================
# STATE
# ============================================================================
slider_values:   dict[int, float] = {}
slider_mutes:    dict[int, bool]  = {}
_known_streams:  set[int]         = set()
_throttle:       dict             = {}
_transport_last: dict[int, float] = {}

# LED-state und echo-filter
led_states: dict[int, str] = {}
led_lock = threading.Lock()
_blink_phase = False
_recent_sends: dict[int, float] = {}  # cc → timestamp letzter send
_send_lock = threading.Lock()

out_port = None

# alle CCs mit LED, in spalten-reihenfolge (links nach rechts)
ALL_LED_CCS = []
for i in range(8):
    ALL_LED_CCS.extend([S_CC[i], M_CC[i], R_CC[i]])
# transport
TRANSPORT_LED_CCS = [41, 42, 43, 44, 45, 46]  # play, stop, prev, next, record, cycle
ALL_LED_CCS_ALL = ALL_LED_CCS + TRANSPORT_LED_CCS

# ============================================================================
# SUBPROCESS HELPER
# ============================================================================
def run(cmd, capture=False, timeout=3):
    try:
        if capture:
            return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=timeout).decode().strip()
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
    except Exception:
        return None if capture else None

# ============================================================================
# LED CONTROL (mit echo-tracking)
# ============================================================================
def send_led_raw(cc: int, on: bool):
    """sendet LED-CC. timestamp wird für echo-filter gemerkt."""
    if out_port is None:
        return
    with _send_lock:
        _recent_sends[cc] = time.monotonic()
    try:
        msg = mido.Message('control_change', control=cc, value=127 if on else 0)
        out_port.send(msg)
    except Exception:
        pass

def is_echo(cc: int) -> bool:
    """input-CC ist wahrscheinlich echo unseres outputs."""
    with _send_lock:
        last = _recent_sends.get(cc, 0.0)
    return (time.monotonic() - last) < ECHO_WINDOW

def set_led(cc: int, state: str):
    """state: 'on', 'off', 'blink'."""
    with led_lock:
        old = led_states.get(cc)
        led_states[cc] = state
        if state == old:
            return
        if state == 'on':
            send_led_raw(cc, True)
        elif state == 'off':
            send_led_raw(cc, False)

def led_blinker():
    global _blink_phase
    while True:
        time.sleep(LED_BLINK_HALF)
        _blink_phase = not _blink_phase
        with led_lock:
            blinking = [cc for cc, st in led_states.items() if st == 'blink']
        for cc in blinking:
            send_led_raw(cc, _blink_phase)

def player_status_watcher():
    while True:
        time.sleep(PLAYER_POLL_SEC)
        status = run(["playerctl", "status"], capture=True)
        if status == "Paused":
            set_led(PLAY_CC, 'blink')
        else:
            set_led(PLAY_CC, 'on')

# ============================================================================
# STARTUP ANIMATION
# ============================================================================
def startup_animation():
    """welle links→rechts an, alle kurz an, alle aus, dann belegte an."""
    if out_port is None:
        return

    # welle links nach rechts: spalte für spalte
    column_groups = []
    for i in range(8):
        column_groups.append([S_CC[i], M_CC[i], R_CC[i]])

    # phase 1: welle durch slider-spalten
    for col in column_groups:
        for cc in col:
            send_led_raw(cc, True)
        time.sleep(0.06)

    # phase 2: transport-LEDs nacheinander dazu
    for cc in TRANSPORT_LED_CCS:
        send_led_raw(cc, True)
        time.sleep(0.06)

    # phase 3: alle kurz halten (highlight)
    time.sleep(0.4)

    # phase 4: alle aus
    for cc in ALL_LED_CCS_ALL:
        send_led_raw(cc, False)
        with led_lock:
            led_states[cc] = 'off'
    time.sleep(0.25)

    # phase 5: nur belegte LEDs zurück an
    for idx, target in SLIDER_TARGETS.items():
        if target is not None:
            set_led(S_CC[idx], 'on')
            set_led(M_CC[idx], 'on')
            set_led(R_CC[idx], 'on')
    for cc in TRANSPORT_CC.keys():
        set_led(cc, 'on')

def update_mute_led(idx: int):
    target = SLIDER_TARGETS.get(idx)
    if target is None:
        set_led(M_CC[idx], 'off')
    elif slider_mutes.get(idx, False):
        set_led(M_CC[idx], 'blink')
    else:
        set_led(M_CC[idx], 'on')

def shutdown_leds():
    if out_port is None:
        return
    for cc in ALL_LED_CCS_ALL:
        send_led_raw(cc, False)

# ============================================================================
# PIPEWIRE STREAMS
# ============================================================================
def get_streams() -> list:
    out = run(["pw-dump"], capture=True)
    if not out:
        return []
    try:
        nodes = json.loads(out)
    except json.JSONDecodeError:
        return []
    streams = []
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
        # channelVolumes kann in props ODER info.params.Props stehen — beide checken
        cv = props.get("channelVolumes")
        if not cv:
            params = info.get("params", {})
            props_params = params.get("Props", [])
            if props_params and isinstance(props_params, list):
                cv = props_params[0].get("channelVolumes") if isinstance(props_params[0], dict) else None
        streams.append({
            "id":     n["id"],
            "binary": props.get("application.process.binary", ""),
            "name":   props.get("application.name", ""),
            "pid":    pid,
            "state":  info.get("state", "unknown"),
            "cv":     cv if cv else [],
        })
    return streams

def get_focused_pid():
    out = run(["kdotool", "getactivewindow", "getwindowpid"], capture=True)
    try:
        return int(out) if out else None
    except (ValueError, TypeError):
        return None

def resolve_nodes(target) -> list:
    if target is None:
        return []
    if target == "master":
        return ["@DEFAULT_AUDIO_SINK@"]
    if target == "mic":
        return ["@DEFAULT_AUDIO_SOURCE@"]
    if target == "focused":
        pid = get_focused_pid()
        if pid is None:
            return []
        return [str(s["id"]) for s in get_streams() if s["pid"] == pid]
    if target.startswith("binary:"):
        name = target[len("binary:"):]
        return [str(s["id"]) for s in get_streams() if s["binary"] == name]
    return []

def _set_vol_id(node_id: str, fraction: float):
    fraction = max(0.0, min(1.0, fraction))
    run(["wpctl", "set-volume", node_id, f"{fraction:.3f}"])

def _set_mute_id(node_id: str, muted: bool):
    run(["wpctl", "set-mute", node_id, "1" if muted else "0"])

def set_volume(target, fraction):
    for tid in resolve_nodes(target):
        _set_vol_id(tid, fraction)

# ============================================================================
# THROTTLED SLIDER WRITES
# ============================================================================
def throttled_set(target, fraction):
    state = _throttle.setdefault(target, {
        "pending": None, "last_apply": 0.0,
        "lock": threading.Lock(), "timer": None,
    })
    with state["lock"]:
        state["pending"] = fraction
        if state["timer"] is not None:
            return
        now = time.monotonic()
        wait = THROTTLE_MS / 1000.0 - (now - state["last_apply"])
        if wait <= 0:
            threading.Thread(target=_apply, args=(target, state), daemon=True).start()
        else:
            state["timer"] = threading.Timer(wait, _apply, args=(target, state))
            state["timer"].daemon = True
            state["timer"].start()

def _apply(target, state):
    with state["lock"]:
        val = state["pending"]
        state["pending"] = None
        state["timer"] = None
        state["last_apply"] = time.monotonic()
    if val is not None:
        set_volume(target, val)

# ============================================================================
# WATCHER — drift-detection für neue, resumed UND seek-streams
# ============================================================================
_stream_states: dict[int, str] = {}
VOL_TOLERANCE = 0.05  # 5% drift triggert fix

def _apply_slider_to_stream(stream_id: int, binary: str, reason: str):
    for idx, target in SLIDER_TARGETS.items():
        if not target or not target.startswith("binary:"):
            continue
        if binary != target[len("binary:"):]:
            continue
        fraction = slider_values.get(idx, DEFAULT_VOLUMES.get(target, 0.80))
        _set_vol_id(str(stream_id), fraction)
        if slider_mutes.get(idx, False):
            _set_mute_id(str(stream_id), True)
        print(f"  watcher: {reason} {binary} ({stream_id}) → {fraction:.0%}",
              file=sys.stderr)
        return

def _matches_expected(actual_cv: list, expected: float) -> bool:
    """check ob channelVolumes zum erwarteten slider-wert passen (linear oder cubic scale)."""
    if not actual_cv:
        return False  # unknown → treat as drift
    a = max(actual_cv)
    # wpctl set-volume nutzt cubic scale per default, channelVolumes ist linear
    cubic = expected ** 3
    return abs(a - expected) <= VOL_TOLERANCE or abs(a - cubic) <= VOL_TOLERANCE

def watcher_loop():
    global _known_streams, _stream_states
    while True:
        time.sleep(WATCH_INTERVAL)
        try:
            streams = get_streams()
        except Exception:
            continue

        current_ids = set()
        for s in streams:
            sid = s["id"]
            current_ids.add(sid)
            current_state = s["state"]
            prev_state = _stream_states.get(sid)

            # match slider für diese binary
            slider_idx = None
            slider_target = None
            for idx, target in SLIDER_TARGETS.items():
                if target and target.startswith("binary:") and s["binary"] == target[len("binary:"):]:
                    slider_idx = idx
                    slider_target = target
                    break

            if slider_idx is None:
                _stream_states[sid] = current_state
                continue

            expected = slider_values.get(slider_idx, DEFAULT_VOLUMES.get(slider_target, 0.80))

            is_new = sid not in _known_streams
            became_running = (current_state == "running" and prev_state not in ("running", None))
            drifted = not _matches_expected(s["cv"], expected) if s["cv"] else False

            if is_new:
                _apply_slider_to_stream(sid, s["binary"], "neu:")
            elif became_running:
                _apply_slider_to_stream(sid, s["binary"], "resume:")
            elif drifted:
                _apply_slider_to_stream(sid, s["binary"], "drift:")

            _stream_states[sid] = current_state

        # cleanup
        for sid in list(_stream_states.keys()):
            if sid not in current_ids:
                del _stream_states[sid]

        _known_streams = current_ids

# ============================================================================
# EVENT HANDLERS
# ============================================================================
def handle_slider(idx, val):
    target = SLIDER_TARGETS.get(idx)
    if target is None:
        return
    fraction = val / 127.0
    slider_values[idx] = fraction
    throttled_set(target, fraction)

def handle_m(idx, val):
    if val < 64:
        return
    target = SLIDER_TARGETS.get(idx)
    if target is None:
        return
    new = not slider_mutes.get(idx, False)
    slider_mutes[idx] = new
    for tid in resolve_nodes(target):
        _set_mute_id(tid, new)
    update_mute_led(idx)
    print(f"  M{idx+1}: {target} {'MUTED' if new else 'unmuted'}", file=sys.stderr)

def handle_r(idx, val):
    if val < 64:
        return
    target = SLIDER_TARGETS.get(idx)
    if target is None:
        return
    default = DEFAULT_VOLUMES.get(target, 0.80)
    slider_values[idx] = default
    set_volume(target, default)
    print(f"  R{idx+1}: reset {target} → {default:.0%}", file=sys.stderr)

def handle_knob(idx, val):
    if idx == 7:
        boost = val / 127.0 * 1.5
        run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SOURCE@", f"{boost:.3f}"])

# ============================================================================
# DISPATCH (mit echo-filter)
# ============================================================================
def dispatch(cc, val):
    # echo-filter: wenn wir kürzlich auf diesem CC gesendet haben, war's wahrscheinlich
    # ein echo des output-ports (das nanoKONTROL2 spiegelt LED-control-messages zurück)
    if is_echo(cc):
        return

    if cc in SLIDER_CC:
        handle_slider(SLIDER_CC.index(cc), val)
    elif cc in M_CC:
        handle_m(M_CC.index(cc), val)
    elif cc in R_CC:
        handle_r(R_CC.index(cc), val)
    elif cc in KNOB_CC:
        handle_knob(KNOB_CC.index(cc), val)
    elif cc in TRANSPORT_CC and val >= 64:
        now = time.monotonic()
        last = _transport_last.get(cc, 0.0)
        if now - last < TRANSPORT_DEBOUNCE:
            return
        _transport_last[cc] = now
        name, cmd = TRANSPORT_CC[cc]
        print(f"  transport: {name}", file=sys.stderr)
        run(cmd)

# ============================================================================
# CLEANUP
# ============================================================================
def cleanup_handler(signum, frame):
    print("  shutdown — alle LEDs aus", file=sys.stderr)
    shutdown_leds()
    sys.exit(0)

# ============================================================================
# MAIN
# ============================================================================
# nanoKONTROL2 erkennung: klarname ODER rohe USB-ID (Korg 0x944, product 0x117),
# falls ALSA nach kaltstart den deskriptor-namen nicht aufloest
def _is_nk2(name: str) -> bool:
    up = name.upper().replace("0X0", "0X")  # 0x0944 -> 0x944 normalisieren
    return "NANOKONTROL" in up or "0X944:0X117" in up

def find_input_port():
    for name in mido.get_input_names():
        if _is_nk2(name):
            return name
    raise RuntimeError("nanoKONTROL2 input nicht gefunden")

def find_output_port():
    for name in mido.get_output_names():
        if _is_nk2(name):
            return name
    return None

def main():
    global out_port

    signal.signal(signal.SIGTERM, cleanup_handler)
    signal.signal(signal.SIGINT, cleanup_handler)

    out_name = find_output_port()
    if out_name:
        try:
            out_port = mido.open_output(out_name)
            print(f"led-output: {out_name}", file=sys.stderr)
        except Exception as e:
            print(f"led-output fehler: {e} (LEDs deaktiviert)", file=sys.stderr)
    else:
        print("kein nanoKONTROL2-output gefunden — LEDs deaktiviert", file=sys.stderr)

    threading.Thread(target=watcher_loop, daemon=True).start()
    if out_port is not None:
        startup_animation()
        threading.Thread(target=led_blinker, daemon=True).start()
        threading.Thread(target=player_status_watcher, daemon=True).start()

    in_name = find_input_port()
    print(f"listening: {in_name}", file=sys.stderr)
    print("mappings:", file=sys.stderr)
    for i, t in SLIDER_TARGETS.items():
        print(f"  slider {i+1}: {t}", file=sys.stderr)
    print(file=sys.stderr)

    with mido.open_input(in_name) as p:
        for msg in p:
            if msg.type == "control_change":
                dispatch(msg.control, msg.value)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        cleanup_handler(None, None)
    except Exception as e:
        print(f"fatal: {e}", file=sys.stderr)
        shutdown_leds()
        sys.exit(1)
