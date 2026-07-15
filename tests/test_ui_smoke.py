"""Headless UI smoke test (QT_QPA_PLATFORM=offscreen).
Builds the main window, opens element dialogs and fires live events.
Catches Qt API errors (wrong enums/methods) without a real display/hardware."""

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from nanomixer.config import build_default_config, save_config  # noqa: E402
from nanomixer.config.schema import ButtonAssign, ContinuousAssign  # noqa: E402
from nanomixer.ipc import protocol as P  # noqa: E402


def run():
    import tempfile

    tmp = Path(tempfile.mkdtemp())
    cfgpath = tmp / "config.toml"
    save_config(build_default_config(), cfgpath)

    app = QApplication.instance() or QApplication(sys.argv)
    from nanomixer.ui.theme import apply_app_style
    from nanomixer.ui.app import MainWindow

    apply_app_style(app)
    win = MainWindow(config_path=cfgpath)
    win.resize(880, 460)
    win.show()
    app.processEvents()

    # 1) all device elements exist
    els = win.device.elements
    expected = (
        [f"slider{i}" for i in range(1, 9)]
        + [f"knob{i}" for i in range(1, 9)]
        + [f"{p}{i}" for p in "smr" for i in range(1, 9)]
        + ["play", "stop", "rewind", "forward", "record", "cycle",
           "marker_set", "marker_prev", "marker_next", "track_prev", "track_next"]
    )
    missing = [e for e in expected if e not in els]
    assert not missing, f"missing elements: {missing}"
    print(f"OK device_widget: {len(els)} elements")

    # 2) assignments from the default config -> assigned elements highlighted
    assert els["slider1"]._assigned is True   # focused
    assert els["slider5"]._assigned is False  # none
    assert els["m1"]._assigned is True        # toggle_mute
    assert els["s1"]._assigned is False       # none
    print("OK assignment highlighting")

    # 3) live-feedback pulse (simulated MIDI event via the bridge)
    win._on_ipc_event(P.ev_midi("cc", 0, 100, "slider1"))
    app.processEvents()
    assert els["slider1"]._glow > 0.0 and els["slider1"]._has_value
    print("OK live pulse")

    # 4) continuous dialog: construct + read result
    from nanomixer.ui.element_dialog import ElementDialog
    dlg = ElementDialog("slider2", win.cfg.active(), win.cfg.device,
                        ipc_connected=False, request_learn=lambda e: None, parent=win)
    # slider2 = binary:Discord
    assert dlg.mode.currentData() == "binary"
    dlg.match_value.setText("Firefox")
    res = dlg.result_assignment()
    assert isinstance(res, ContinuousAssign) and res.match_value == "Firefox"
    dlg.set_learned(77, conflict="play")   # learn callback
    assert dlg.learned_cc == 77
    print("OK continuous dialog + learned")

    # 4b) running-programs list: mock, populate, select -> match value
    from nanomixer import pw
    pw.running_apps = lambda: [
        {"binary": "firefox", "app_name": "Firefox", "media_name": "YouTube"},
        {"binary": "Discord", "app_name": "Discord", "media_name": ""},
    ]
    dlg3 = ElementDialog("slider4", win.cfg.active(), win.cfg.device,
                         ipc_connected=False, request_learn=lambda e: None, parent=win)
    # 2 programs + placeholder entry
    assert dlg3.running_combo.count() == 3, dlg3.running_combo.count()
    # label contains app name, binary and title
    labels = [dlg3.running_combo.itemText(i) for i in range(dlg3.running_combo.count())]
    assert any("Firefox" in t and "YouTube" in t for t in labels), labels
    # match_by=binary -> selecting sets the binary as the match value
    fi = next(i for i in range(dlg3.running_combo.count())
              if (dlg3.running_combo.itemData(i) or ("",))[0] == "firefox")
    dlg3.running_combo.setCurrentIndex(fi)
    app.processEvents()
    assert dlg3.match_value.text() == "firefox", dlg3.match_value.text()
    # switch to app_name -> value follows
    dlg3.match_by.setCurrentIndex(dlg3.match_by.findData("app_name"))
    app.processEvents()
    assert dlg3.match_value.text() == "Firefox", dlg3.match_value.text()
    print("OK running-programs list")

    # 5) button dialog: switch action, visibility, result
    dlg2 = ElementDialog("s3", win.cfg.active(), win.cfg.device,
                         ipc_connected=True, request_learn=lambda e: None, parent=win)
    idx = dlg2.action.findData("shell")
    dlg2.action.setCurrentIndex(idx)
    app.processEvents()
    # isVisibleTo(): intended visibility, regardless of whether the (unshown)
    # dialog is mapped — in the real app flow it is shown via exec().
    assert dlg2.command.isVisibleTo(dlg2)
    assert not dlg2.media_key.isVisibleTo(dlg2)
    dlg2.command.setText("playerctl next")
    rb = dlg2.result_assignment()
    assert isinstance(rb, ButtonAssign) and rb.action == "shell" and rb.command == "playerctl next"
    print("OK button dialog dynamic fields")

    # 6) commit into the working config + device refresh
    win._commit_element("s3", dlg2)
    assert win.cfg.active().button("s3").action == "shell"
    assert win.device.elements["s3"]._assigned is True
    assert win._dirty is True
    print("OK commit element")

    # 7) create a profile (copy) + switch
    before = set(win.cfg.profiles)
    win.cfg.profiles["gaming"] = win.cfg.active().__class__.from_dict(win.cfg.active().to_dict())
    win.cfg.profiles["gaming"].label = "Gaming"
    win._reload_profiles_combo()
    assert set(win.cfg.profiles) - before == {"gaming"}
    print("OK profile add")

    # 8) save -> file exists + reloadable
    ok = win._save_only()
    assert ok and cfgpath.exists()
    from nanomixer.config import load_config
    cfg2 = load_config(cfgpath)
    assert cfg2.active().button("s3").action == "shell"
    print("OK save + reload roundtrip")

    win.close()
    print("\nUI smoke test passed.")


if __name__ == "__main__":
    run()
