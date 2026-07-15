"""Runtime logic tests without hardware: mido is stubbed, pw is mocked.
Checks curves, mute/solo/reset, learn conflict and hot-reload."""

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# --- stub mido before importing the runtime --------------------------------
_mido = types.ModuleType("mido")
_mido.get_input_names = lambda: []
_mido.get_output_names = lambda: []
_mido.open_input = lambda name: None
_mido.open_output = lambda name: None
_mido.Message = lambda *a, **k: None
sys.modules["mido"] = _mido

from nanomixer import pw  # noqa: E402
from nanomixer.config import build_default_config, save_config  # noqa: E402
from nanomixer.config.schema import ButtonAssign, ContinuousAssign  # noqa: E402
from nanomixer.runtime.mixer import Mixer  # noqa: E402


# --- mock pw -------------------------------------------------------------
CALLS = {"vol": [], "mute": [], "sink": [], "run": [], "shell": []}


def _reset_calls():
    for v in CALLS.values():
        v.clear()


def _patch_pw():
    # target -> fake node ids
    pw.resolve_target_nodes = lambda target, streams=None: [f"node:{target}"] if target else []
    pw.set_volume_id = lambda nid, frac: CALLS["vol"].append((nid, round(frac, 3)))
    pw.set_mute_id = lambda nid, muted: CALLS["mute"].append((nid, muted))
    pw.set_default_sink = lambda name: CALLS["sink"].append(name)
    pw.run = lambda cmd, capture=False, timeout=3.0: CALLS["run"].append(cmd) or (
        "Playing" if capture else None
    )
    pw.run_shell = lambda command, timeout=3.0: CALLS["shell"].append(command)


class FakeIpc:
    def __init__(self):
        self.midi = []
        self.learned = []

    def broadcast_midi(self, kind, number, value, element):
        self.midi.append((kind, number, value, element))

    def notify_learned(self, element, kind, number, conflict):
        self.learned.append((element, kind, number, conflict))


class Msg:
    def __init__(self, control, value, mtype="control_change"):
        self.type = mtype
        self.control = control
        self.value = value


def _fresh_mixer():
    _patch_pw()
    _reset_calls()
    m = Mixer()
    m.rp.transport_debounce = 0.0  # no debounce in the test
    m.ipc = FakeIpc()
    return m


# ==========================================================================
def test_curve_linear_log_invert():
    lin = ContinuousAssign(mode="master", curve="linear", min=0.0, max=1.0)
    assert Mixer.curve_value(lin, 127) == 1.0
    assert Mixer.curve_value(lin, 0) == 0.0
    assert abs(Mixer.curve_value(lin, 64) - 64 / 127) < 1e-6

    inv = ContinuousAssign(mode="master", curve="linear", invert=True)
    assert inv and Mixer.curve_value(inv, 0) == 1.0
    assert Mixer.curve_value(inv, 127) == 0.0

    logc = ContinuousAssign(mode="master", curve="log", min=0.0, max=1.0)
    assert Mixer.curve_value(logc, 127) == 1.0        # top == max
    assert Mixer.curve_value(logc, 0) == 0.0
    mid = Mixer.curve_value(logc, 64)
    assert mid < 64 / 127                              # log taper pushes the middle down

    scaled = ContinuousAssign(mode="master", curve="linear", min=0.2, max=0.8)
    assert abs(Mixer.curve_value(scaled, 127) - 0.8) < 1e-6
    assert abs(Mixer.curve_value(scaled, 0) - 0.2) < 1e-6
    print("OK curve_linear_log_invert")


def test_continuous_sets_target_frac():
    m = _fresh_mixer()
    # slider2 = binary:Discord (default config)
    m.route("slider2", 127)
    assert m.target_frac["binary:Discord"] == 1.0
    # set_volume may run delayed (throttle thread) — check directly:
    m.set_volume("binary:Discord", 0.5)
    assert ("node:binary:Discord", 0.5) in CALLS["vol"]
    print("OK continuous_sets_target_frac")


def test_toggle_mute_button():
    m = _fresh_mixer()
    # m2 -> toggle_mute of slider2 (binary:Discord)
    m.route("m2", 127)
    assert m.target_mute["binary:Discord"] is True
    assert ("node:binary:Discord", True) in CALLS["mute"]
    m._button_last.clear()
    m.route("m2", 127)
    assert m.target_mute["binary:Discord"] is False
    assert ("node:binary:Discord", False) in CALLS["mute"]
    print("OK toggle_mute_button")


def test_solo_mutes_others():
    m = _fresh_mixer()
    prof = m.profile
    prof.buttons["s1"] = ButtonAssign(action="solo", target="slider:1", led="follow")
    # recompute continuous_targets
    m.apply_config(m.cfg)
    m.ipc = FakeIpc()
    m.rp.transport_debounce = 0.0
    m.route("s1", 127)
    # slider1 = focused -> stays active, all other assigned targets muted
    assert m.solo_active == "focused"
    assert m.target_mute.get("binary:Discord") is True
    assert m.target_mute.get("focused") is False
    m._button_last.clear()
    m.route("s1", 127)  # solo off
    assert m.solo_active is None
    assert m.target_mute.get("binary:Discord") is False
    print("OK solo_mutes_others")


def test_solo_respects_exempt():
    m = _fresh_mixer()
    prof = m.profile
    # mark slider3 (binary:feishin) as solo-exempt
    prof.sliders[3] = ContinuousAssign(mode="binary", match_value="feishin",
                                       default=0.7, solo_exempt=True)
    prof.buttons["s1"] = ButtonAssign(action="solo", target="slider:1", led="follow")
    m.apply_config(m.cfg)
    m.ipc = FakeIpc()
    m.rp.transport_debounce = 0.0
    assert "binary:feishin" in m.solo_exempt_targets
    m.route("s1", 127)  # Solo on slider1 (focused)
    assert m.solo_active == "focused"
    assert m.target_mute.get("focused") is False       # the soloed channel: on
    assert m.target_mute.get("binary:Discord") is True  # a normal channel: muted
    assert "binary:feishin" not in m.target_mute        # exempt: untouched
    # solo off -> exempt stays untouched
    m._button_last.clear()
    m.route("s1", 127)
    assert m.solo_active is None
    assert m.target_mute.get("binary:Discord") is False
    assert "binary:feishin" not in m.target_mute
    print("OK solo_respects_exempt")


def test_reset_volume():
    m = _fresh_mixer()
    # r3 -> reset slider3 (binary:feishin, default 0.70)
    m.route("r3", 127)
    assert m.target_frac["binary:feishin"] == 0.70
    assert ("node:binary:feishin", 0.7) in CALLS["vol"]
    print("OK reset_volume")


def test_shell_and_media_and_sink():
    m = _fresh_mixer()
    prof = m.profile
    prof.buttons["s5"] = ButtonAssign(action="shell", command="echo hi", led="off")
    prof.buttons["s6"] = ButtonAssign(action="set_default_sink", sink="my_sink", led="off")
    m.route("s5", 127)
    assert "echo hi" in CALLS["shell"]
    m.route("s6", 127)
    assert "my_sink" in CALLS["sink"]
    # play -> media play_pause
    m.route("play", 127)
    assert ["playerctl", "play-pause"] in CALLS["run"]
    print("OK shell_and_media_and_sink")


def test_learn_conflict_detection():
    m = _fresh_mixer()
    # Learn for 'm3'; CC 41 is 'play' by factory default -> conflict expected
    m.on_learn("m3")
    m.dispatch(Msg(control=41, value=100))
    assert m.ipc.learned == [("m3", "cc", 41, "play")], m.ipc.learned
    # no conflict on a free CC 100
    m.on_learn("m4")
    m.dispatch(Msg(control=100, value=100))
    assert m.ipc.learned[-1] == ("m4", "cc", 100, None)
    print("OK learn_conflict_detection")


def test_button_press_only_on_high_value():
    m = _fresh_mixer()
    m.route("m2", 10)  # < 64 -> no press
    assert "binary:Discord" not in m.target_mute
    print("OK button_press_only_on_high_value")


def test_hot_reload_from_disk():
    import tempfile
    m = _fresh_mixer()
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "config.toml"
        cfg = build_default_config()
        cfg.profiles["default"].sliders[2] = ContinuousAssign(
            mode="binary", match_value="NewApp", default=0.5
        )
        save_config(cfg, p)
        m.config_path = p
        ok, err = m.reload_from_disk()
        assert ok, err
        assert m.profile.slider(2).match_value == "NewApp"
        assert "binary:NewApp" in m.persistent_targets
    print("OK hot_reload_from_disk")


if __name__ == "__main__":
    test_curve_linear_log_invert()
    test_continuous_sets_target_frac()
    test_toggle_mute_button()
    test_solo_mutes_others()
    test_solo_respects_exempt()
    test_reset_volume()
    test_shell_and_media_and_sink()
    test_learn_conflict_detection()
    test_button_press_only_on_high_value()
    test_hot_reload_from_disk()
    print("\nAll runtime tests passed.")
