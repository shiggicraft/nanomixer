"""Main window of the configurator."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import (
    CONFIG_PATH,
    Config,
    build_default_config,
    export_profile,
    import_profile,
    load_config,
    save_config,
)
from ..config.schema import Profile
from ..ipc import protocol as P
from ..ipc.client import IpcClient, is_server_running
from .device_widget import DeviceWidget
from .element_dialog import ElementDialog
from .theme import apply_app_style, derive_palette

SERVICE = "nanokontrol-mixer.service"
DESKTOP_NAME = "nanomixer-config"  # must match the .desktop file name


def app_icon() -> QIcon:
    """App/window icon. From the theme after install, otherwise from resources/."""
    themed = QIcon.fromTheme("nanomixer")
    if not themed.isNull():
        return themed
    res = Path(__file__).resolve().parents[2] / "resources"
    icon = QIcon()
    for name in ("nanomixer.svg", "nanomixer.png"):
        p = res / name
        if p.exists():
            icon.addFile(str(p))
    return icon


class _Bridge(QObject):
    """Marshals IPC events from the reader thread into the GUI thread."""

    event = pyqtSignal(dict)
    disconnected = pyqtSignal()


class MainWindow(QMainWindow):
    def __init__(self, config_path: Optional[Path] = None):
        super().__init__()
        self.config_path = Path(config_path) if config_path else CONFIG_PATH
        self.cfg: Config = self._load()
        self._dirty = False
        self._active_dialog: Optional[ElementDialog] = None

        self.setWindowTitle("nanoKONTROL2 Mixer — Configurator")
        self.setWindowIcon(app_icon())
        self._build_ui()
        self._refresh_palette()
        self._refresh_device()

        # IPC
        self._bridge = _Bridge()
        self._bridge.event.connect(self._on_ipc_event)
        self._bridge.disconnected.connect(self._on_ipc_disconnected)
        self.client: Optional[IpcClient] = None
        self._connect_ipc()
        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setInterval(3000)
        self._reconnect_timer.timeout.connect(self._connect_ipc)
        self._reconnect_timer.start()

    # ------------------------------------------------------------------
    def _load(self) -> Config:
        try:
            return load_config(self.config_path)
        except Exception:
            return build_default_config()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # header: profile + actions
        head = QHBoxLayout()
        head.addWidget(QLabel("Profile:"))
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(160)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        head.addWidget(self.profile_combo)
        for text, slot in (
            ("New", self._new_profile), ("Rename", self._rename_profile),
            ("Delete", self._delete_profile),
            ("Import", self._import_profile), ("Export", self._export_profile),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            head.addWidget(b)
        head.addStretch(1)
        root.addLayout(head)

        # device image
        self.device = DeviceWidget()
        self.device.elementClicked.connect(self._open_element)
        root.addWidget(self.device, alignment=Qt.AlignmentFlag.AlignHCenter)

        # footer: status + apply
        foot = QHBoxLayout()
        self.status = QLabel("")
        foot.addWidget(self.status, 1)
        self.save_btn = QPushButton("Save")
        self.save_btn.clicked.connect(self._save_only)
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self._apply)
        foot.addWidget(self.save_btn)
        foot.addWidget(self.apply_btn)
        root.addLayout(foot)

        self._reload_profiles_combo()

    def _refresh_palette(self) -> None:
        self._pal = derive_palette(self)
        self.device.set_palette(self._pal)

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------
    def _reload_profiles_combo(self) -> None:
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        for name, prof in self.cfg.profiles.items():
            self.profile_combo.addItem(prof.label or name, name)
        idx = self.profile_combo.findData(self.cfg.active_profile)
        if idx >= 0:
            self.profile_combo.setCurrentIndex(idx)
        self.profile_combo.blockSignals(False)

    def _on_profile_changed(self) -> None:
        name = self.profile_combo.currentData()
        if name and name != self.cfg.active_profile:
            self.cfg.active_profile = name
            self._mark_dirty()
            self._refresh_device()

    def _new_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "New profile", "Name:")
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self.cfg.profiles:
            QMessageBox.warning(self, "Profile", "Name already exists.")
            return
        # copy of the current profile
        src = self.cfg.active()
        self.cfg.profiles[name] = Profile.from_dict(src.to_dict())
        self.cfg.profiles[name].label = name
        self.cfg.active_profile = name
        self._mark_dirty()
        self._reload_profiles_combo()
        self._refresh_device()

    def _rename_profile(self) -> None:
        old = self.cfg.active_profile
        name, ok = QInputDialog.getText(self, "Rename profile", "New name:", text=old)
        if not ok or not name.strip() or name == old:
            return
        name = name.strip()
        if name in self.cfg.profiles:
            QMessageBox.warning(self, "Profile", "Name already exists.")
            return
        self.cfg.profiles[name] = self.cfg.profiles.pop(old)
        self.cfg.profiles[name].label = name
        self.cfg.active_profile = name
        self._mark_dirty()
        self._reload_profiles_combo()

    def _delete_profile(self) -> None:
        if len(self.cfg.profiles) <= 1:
            QMessageBox.information(self, "Profile", "The last profile cannot be deleted.")
            return
        name = self.cfg.active_profile
        if QMessageBox.question(self, "Delete profile", f"Delete profile '{name}'?") \
                != QMessageBox.StandardButton.Yes:
            return
        del self.cfg.profiles[name]
        self.cfg.active_profile = next(iter(self.cfg.profiles))
        self._mark_dirty()
        self._reload_profiles_combo()
        self._refresh_device()

    def _import_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import profile", "", "TOML (*.toml)")
        if not path:
            return
        try:
            name, prof = import_profile(Path(path))
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Import", f"Error: {e}")
            return
        while name in self.cfg.profiles:
            name += "_import"
        self.cfg.profiles[name] = prof
        self.cfg.active_profile = name
        self._mark_dirty()
        self._reload_profiles_combo()
        self._refresh_device()

    def _export_profile(self) -> None:
        name = self.cfg.active_profile
        path, _ = QFileDialog.getSaveFileName(
            self, "Export profile", f"{name}.toml", "TOML (*.toml)"
        )
        if not path:
            return
        try:
            export_profile(self.cfg, name, Path(path))
            self._set_status(f"Profile '{name}' exported -> {path}")
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Export", f"Error: {e}")

    # ------------------------------------------------------------------
    # Element assignment
    # ------------------------------------------------------------------
    def _refresh_device(self) -> None:
        self.device.set_assignments(self.cfg.active(), self.cfg.device)

    def _open_element(self, element_id: str) -> None:
        dlg = ElementDialog(
            element_id,
            self.cfg.active(),
            self.cfg.device,
            ipc_connected=self.client is not None and self.client.connected,
            request_learn=self._request_learn,
            parent=self,
        )
        self._active_dialog = dlg
        try:
            if dlg.exec():
                self._commit_element(element_id, dlg)
        finally:
            self._active_dialog = None
            if self.client and self.client.connected:
                self.client.send(P.cmd_learn_cancel())

    def _commit_element(self, element_id: str, dlg: ElementDialog) -> None:
        prof = self.cfg.active()
        assign = dlg.result_assignment()
        if element_id.startswith("slider"):
            prof.sliders[int(element_id[6:])] = assign
        elif element_id.startswith("knob"):
            prof.knobs[int(element_id[4:])] = assign
        else:
            prof.buttons[element_id] = assign
        if dlg.learned_cc is not None:
            self.cfg.device.set_cc(element_id, dlg.learned_cc)
        self._mark_dirty()
        self._refresh_device()

    def _request_learn(self, element_id: str) -> None:
        if self.client and self.client.connected:
            self.client.send(P.cmd_learn(element_id))

    # ------------------------------------------------------------------
    # Save / apply
    # ------------------------------------------------------------------
    def _save_only(self) -> bool:
        if not self._confirm_problems():
            return False
        try:
            save_config(self.cfg, self.config_path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Save", f"Error: {e}")
            return False
        self._clear_dirty()
        self._set_status(f"Saved -> {self.config_path}")
        return True

    def _apply(self) -> None:
        if not self._save_only():
            return
        # 1) preferred: hot-reload over IPC (MIDI stays open)
        if self.client and self.client.connected:
            self.client.send(P.cmd_reload())
            self._set_status("Applied — runtime reloading (IPC).")
            return
        # 2) fallback: systemd
        try:
            r = subprocess.run(
                ["systemctl", "--user", "reload-or-restart", SERVICE],
                capture_output=True, text=True, timeout=10,
            )
            if r.returncode == 0:
                self._set_status("Applied — service reloaded (systemd).")
            else:
                self._set_status(f"Saved, but systemctl error: {r.stderr.strip()}")
        except Exception as e:  # noqa: BLE001
            self._set_status(f"Saved. Runtime unreachable ({e}).")

    def _confirm_problems(self) -> bool:
        problems = self.cfg.validate()
        if not problems:
            return True
        msg = "There are notes about the configuration:\n\n• " + "\n• ".join(problems)
        msg += "\n\nSave anyway?"
        return QMessageBox.warning(
            self, "Check configuration", msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    # ------------------------------------------------------------------
    # IPC
    # ------------------------------------------------------------------
    def _connect_ipc(self) -> None:
        if self.client and self.client.connected:
            return
        if not is_server_running():
            self._set_conn(False)
            return
        client = IpcClient(
            on_event=lambda obj: self._bridge.event.emit(obj),
            on_disconnect=lambda: self._bridge.disconnected.emit(),
        )
        if client.connect():
            self.client = client
            client.send(P.cmd_subscribe())
            self._set_conn(True)
        else:
            self._set_conn(False)

    def _on_ipc_disconnected(self) -> None:
        self.client = None
        self._set_conn(False)

    def _on_ipc_event(self, obj: dict) -> None:
        ev = obj.get("event")
        if ev == P.EV_MIDI:
            el = obj.get("element")
            if el:
                self.device.pulse(el, int(obj.get("value", 0)))
        elif ev == P.EV_LEARNED:
            if self._active_dialog and obj.get("element") == self._active_dialog.element_id:
                self._active_dialog.set_learned(int(obj["number"]), obj.get("conflict"))
        elif ev == P.EV_RELOADED:
            ok = obj.get("ok")
            self._set_status("Runtime reloaded." if ok else f"Reload error: {obj.get('error')}")

    # ------------------------------------------------------------------
    # Status line / dirty
    # ------------------------------------------------------------------
    def _set_conn(self, connected: bool) -> None:
        self._connected = connected
        self._update_title()

    def _set_status(self, text: str) -> None:
        self.status.setText(text)

    def _mark_dirty(self) -> None:
        self._dirty = True
        self._update_title()

    def _clear_dirty(self) -> None:
        self._dirty = False
        self._update_title()

    def _update_title(self) -> None:
        conn = "● connected" if getattr(self, "_connected", False) else "○ runtime offline"
        star = "*" if self._dirty else ""
        self.setWindowTitle(f"nanoKONTROL2 Mixer — Configurator {star}  [{conn}]")

    def closeEvent(self, e) -> None:
        if self._dirty:
            r = QMessageBox.question(
                self, "Quit",
                "Unsaved changes. Save before quitting?",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
            )
            if r == QMessageBox.StandardButton.Cancel:
                e.ignore()
                return
            if r == QMessageBox.StandardButton.Save and not self._save_only():
                e.ignore()
                return
        if self.client:
            self.client.close()
        e.accept()


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("nanoKONTROL2 Mixer")
    app.setApplicationVersion(__version__)
    # Links the window to the .desktop file -> correct taskbar icon
    # (especially Wayland/KWin) instead of the generic placeholder.
    app.setDesktopFileName(DESKTOP_NAME)
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    apply_app_style(app)
    win = MainWindow()
    win.resize(880, 460)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
