"""Config roundtrip and behaviour tests. Run with stdlib + tomli_w, without
mido/PyQt/host tools — so they run anywhere."""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nanomixer.config import (  # noqa: E402
    Config,
    build_default_config,
    export_profile,
    import_profile,
    load_config,
    save_config,
)
from nanomixer.config.schema import ButtonAssign, ContinuousAssign, DeviceMap  # noqa: E402


def test_defaults_match_old_script():
    cfg = build_default_config()
    prof = cfg.active()
    assert prof.slider(1).mode == "focused"
    assert prof.slider(2).mode == "binary" and prof.slider(2).match_value == "Discord"
    assert prof.slider(7).mode == "master"
    assert prof.slider(8).mode == "mic"
    assert prof.slider(5).mode == "none"
    # M button toggles mute of the channel
    assert prof.button("m2").action == "toggle_mute"
    assert prof.button("m2").target_slider_index() == 2
    # Transport
    assert prof.button("play").action == "media"
    assert prof.button("play").media_key == "play_pause"
    print("OK defaults_match_old_script")


def test_device_map_element_cc_roundtrip():
    dm = DeviceMap()
    assert dm.cc_for("slider1") == 0
    assert dm.cc_for("m1") == 48
    assert dm.cc_for("play") == 41
    assert dm.element_for_cc(48) == "m1"
    assert dm.element_for_cc(41) == "play"
    # MIDI-Learn: set a new CC
    dm.set_cc("s1", 99)
    assert dm.cc_for("s1") == 99
    assert dm.element_for_cc(99) == "s1"
    assert not dm.conflicts()
    print("OK device_map_element_cc_roundtrip")


def test_toml_roundtrip():
    cfg = build_default_config()
    # set some exotic values
    prof = cfg.active()
    prof.sliders[5] = ContinuousAssign(
        mode="binary", match_by="app_name", match_value="mpv",
        min=0.1, max=0.9, curve="log", invert=True, default=0.5, solo_exempt=True,
    )
    prof.buttons["s3"] = ButtonAssign(action="shell", command="echo hi", led="off")
    prof.buttons["s4"] = ButtonAssign(action="set_default_sink", sink="alsa_out.foo")

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "config.toml"
        save_config(cfg, p)
        text = p.read_text()
        assert "nanoKONTROL2 Mixer" in text  # header
        cfg2 = load_config(p)

    p2 = cfg2.active().slider(5)
    assert p2.mode == "binary" and p2.match_by == "app_name" and p2.match_value == "mpv"
    assert p2.curve == "log" and p2.invert is True and p2.min == 0.1 and p2.max == 0.9
    assert p2.solo_exempt is True
    assert cfg2.active().button("s3").command == "echo hi"
    assert cfg2.active().button("s4").sink == "alsa_out.foo"
    assert not cfg2.validate(), cfg2.validate()
    print("OK toml_roundtrip")


def test_resolve_target_syntax():
    # compatible with the old runtime syntax
    assert ContinuousAssign(mode="focused").resolve_target() == "focused"
    assert ContinuousAssign(mode="master").resolve_target() == "master"
    assert ContinuousAssign(mode="mic").resolve_target() == "mic"
    assert ContinuousAssign(mode="none").resolve_target() is None
    assert (
        ContinuousAssign(mode="binary", match_value="Discord").resolve_target()
        == "binary:Discord"
    )
    assert (
        ContinuousAssign(mode="binary", match_by="app_name", match_value="mpv").resolve_target()
        == "app:mpv"
    )
    print("OK resolve_target_syntax")


def test_missing_file_returns_defaults():
    cfg = load_config(Path("/nonexistent/does/not/exist.toml"))
    assert cfg.active().slider(1).mode == "focused"
    print("OK missing_file_returns_defaults")


def test_validate_catches_problems():
    cfg = build_default_config()
    cfg.active().sliders[1] = ContinuousAssign(mode="binary", match_value="")
    cfg.active().buttons["s1"] = ButtonAssign(action="shell", command="   ")
    probs = cfg.validate()
    assert any("binary mode without a program" in p for p in probs), probs
    assert any("shell action without a command" in p for p in probs), probs
    print("OK validate_catches_problems")


def test_profile_export_import():
    cfg = build_default_config()
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "standard.toml"
        export_profile(cfg, "default", p)
        name, prof = import_profile(p)
    assert name == "default"
    assert prof.slider(2).match_value == "Discord"
    print("OK profile_export_import")


if __name__ == "__main__":
    test_defaults_match_old_script()
    test_device_map_element_cc_roundtrip()
    test_toml_roundtrip()
    test_resolve_target_syntax()
    test_missing_file_returns_defaults()
    test_validate_catches_problems()
    test_profile_export_import()
    print("\nAll config tests passed.")
