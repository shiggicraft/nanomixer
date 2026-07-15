"""Dialog to assign a single element (fader/knob/button) + MIDI-Learn."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import pw
from ..config.schema import (
    ButtonAssign,
    ContinuousAssign,
    DeviceMap,
    Profile,
)

_MODE_ITEMS = [
    ("focused", "Focused program"),
    ("media", "Media volume (all media)"),
    ("binary", "Specific program"),
    ("master", "System volume (default sink)"),
    ("mic", "Microphone volume (default source)"),
    ("none", "Not assigned"),
]
_ACTION_ITEMS = [
    ("none", "No function"),
    ("toggle_mute", "Mute / Unmute"),
    ("solo", "Solo (mute everything else)"),
    ("set_default_sink", "Switch default sink"),
    ("shell", "Shell command"),
    ("reset_volume", "Reset volume"),
    ("media", "Media control (playerctl)"),
]
_MEDIA_ITEMS = [
    ("play_pause", "Play / Pause"), ("stop", "Stop"),
    ("next", "Next track"), ("previous", "Previous track"),
    ("shuffle", "Toggle shuffle"),
]
_LED_ITEMS = [("follow", "Follow state"), ("on", "Always on"), ("off", "Always off")]


def _fill(combo: QComboBox, items: list[tuple[str, str]], current: str) -> None:
    combo.clear()
    for value, label in items:
        combo.addItem(label, value)
    idx = combo.findData(current)
    if idx >= 0:
        combo.setCurrentIndex(idx)


class ElementDialog(QDialog):
    def __init__(
        self,
        element_id: str,
        profile: Profile,
        device: DeviceMap,
        ipc_connected: bool,
        request_learn,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.element_id = element_id
        self.device = device
        self._request_learn = request_learn
        self.learned_cc: Optional[int] = None
        self.setWindowTitle(f"Assignment: {element_id}")
        self.setMinimumWidth(440)

        self.kind = "continuous" if element_id.startswith(("slider", "knob")) else "button"

        root = QVBoxLayout(self)
        head = QLabel(self._headline())
        hf = head.font()
        hf.setPointSizeF(hf.pointSizeF() + 2)
        hf.setBold(True)
        head.setFont(hf)
        root.addWidget(head)

        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        root.addLayout(self.form)

        if self.kind == "continuous":
            self._build_continuous(profile)
        else:
            self._build_button(profile)

        # --- MIDI-Learn ---
        learn_row = QHBoxLayout()
        self.learn_btn = QPushButton("MIDI-Learn")
        self.learn_btn.setToolTip(
            "The next element you move on the device will be assigned to this row."
        )
        self.learn_btn.clicked.connect(self._on_learn)
        cc = device.cc_for(element_id)
        self.learn_label = QLabel(f"Current: CC {cc}" if cc is not None else "Current: —")
        if not ipc_connected:
            self.learn_btn.setEnabled(False)
            self.learn_btn.setToolTip("Runtime not connected — learn unavailable.")
        learn_row.addWidget(self.learn_btn)
        learn_row.addWidget(self.learn_label, 1)
        root.addLayout(learn_row)

        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)

    def _headline(self) -> str:
        eid = self.element_id
        if eid.startswith("slider"):
            return f"Fader {eid[6:]}"
        if eid.startswith("knob"):
            return f"Knob {eid[4:]}"
        return f"Button {eid}"

    # ================================================================
    # Continuous (fader/knob)
    # ================================================================
    def _build_continuous(self, profile: Profile) -> None:
        idx = int(self.element_id[6:] if self.element_id.startswith("slider") else self.element_id[4:])
        a = (profile.slider(idx) if self.element_id.startswith("slider") else profile.knob(idx))

        self.mode = QComboBox()
        _fill(self.mode, _MODE_ITEMS, a.mode)
        self.mode.currentIndexChanged.connect(self._sync_continuous)
        self.form.addRow("Mode:", self.mode)

        # program selection (only for binary)
        self.match_by = QComboBox()
        _fill(self.match_by, [("binary", "Binary (process.binary)"),
                              ("app_name", "App name (application.name)")], a.match_by)
        self.match_by.currentIndexChanged.connect(self._on_running_selected)

        # list of currently running programs (with an audio stream)
        self.running_row = QWidget()
        rrow = QHBoxLayout(self.running_row)
        rrow.setContentsMargins(0, 0, 0, 0)
        self.running_combo = QComboBox()
        self.running_combo.setToolTip("Programs that currently have an audio stream")
        self.running_combo.currentIndexChanged.connect(self._on_running_selected)
        refresh = QPushButton("↻")
        refresh.setFixedWidth(32)
        refresh.setToolTip("Reload running programs")
        refresh.clicked.connect(self._populate_programs)
        rrow.addWidget(self.running_combo, 1)
        rrow.addWidget(refresh)

        # saved match value (also for programs not currently running)
        self.match_value = QLineEdit(a.match_value)
        self.match_value.setPlaceholderText("e.g. firefox")
        self.match_value.setToolTip(
            "Saved and re-matched when the program restarts."
        )

        self.form.addRow("Match by:", self.match_by)
        self.form.addRow("Running now:", self.running_row)
        self.form.addRow("Program:", self.match_value)
        self._populate_programs(preselect=a.match_value)

        self.vmin = self._spin(a.min)
        self.vmax = self._spin(a.max)
        self.form.addRow("Minimum:", self.vmin)
        self.form.addRow("Maximum:", self.vmax)

        self.curve = QComboBox()
        _fill(self.curve, [("linear", "Linear"), ("log", "Logarithmic (dB taper)")], a.curve)
        self.form.addRow("Curve:", self.curve)

        self.invert = QCheckBox("Invert direction")
        self.invert.setChecked(a.invert)
        self.form.addRow("", self.invert)

        self.solo_exempt = QCheckBox("Exempt from Solo")
        self.solo_exempt.setToolTip(
            "This channel stays active when another channel is switched to Solo."
        )
        self.solo_exempt.setChecked(a.solo_exempt)
        self.form.addRow("", self.solo_exempt)

        self.vdefault = self._spin(a.default)
        self.form.addRow("Default value (reset):", self.vdefault)

        self._sync_continuous()

    def _spin(self, value: float) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(0.0, 1.0)
        s.setSingleStep(0.05)
        s.setDecimals(2)
        s.setValue(value)
        return s

    def _populate_programs(self, preselect: str = "") -> None:
        try:
            apps = pw.running_apps()
        except Exception:
            apps = []
        # sort by display name, avoid duplicates
        apps = sorted(apps, key=lambda a: (a["app_name"] or a["binary"] or "").lower())
        self.running_combo.blockSignals(True)
        self.running_combo.clear()
        if apps:
            self.running_combo.addItem("— select a running program —", None)
            for a in apps:
                name = a["app_name"] or a["binary"] or "?"
                parts = [name]
                if a["binary"] and a["binary"].lower() != name.lower():
                    parts.append(f"({a['binary']})")
                if a["media_name"]:
                    parts.append(f"· {a['media_name']}")
                self.running_combo.addItem("  ".join(parts), (a["binary"], a["app_name"]))
        else:
            self.running_combo.addItem("— no running audio programs —", None)
        self.running_combo.setEnabled(bool(apps))
        # preselect the already saved program if it is in the list
        if preselect:
            for i in range(self.running_combo.count()):
                data = self.running_combo.itemData(i)
                if data and preselect in data:
                    self.running_combo.setCurrentIndex(i)
                    break
        self.running_combo.blockSignals(False)

    def _on_running_selected(self) -> None:
        """Copy the selected running program into the match value."""
        data = self.running_combo.currentData()
        if not data:
            return
        binary, app_name = data
        by = self.match_by.currentData()
        value = binary if by == "binary" else app_name
        if value:
            self.match_value.setText(value)

    def _sync_continuous(self) -> None:
        is_binary = self.mode.currentData() == "binary"
        for w in (self.match_by, self.running_row, self.match_value):
            self._set_row_visible(w, is_binary)

    # ================================================================
    # Button
    # ================================================================
    def _build_button(self, profile: Profile) -> None:
        b = profile.button(self.element_id)

        self.action = QComboBox()
        _fill(self.action, _ACTION_ITEMS, b.action)
        self.action.currentIndexChanged.connect(self._sync_button)
        self.form.addRow("Function:", self.action)

        # target channel (mute/solo/reset)
        self.target = QComboBox()
        for i in range(1, 9):
            self.target.addItem(f"Channel {i}", f"slider:{i}")
        ti = self.target.findData(b.target or "slider:1")
        if ti >= 0:
            self.target.setCurrentIndex(ti)
        self.form.addRow("Target channel:", self.target)

        self.command = QLineEdit(b.command)
        self.command.setPlaceholderText("e.g. playerctl -p spotify next")
        self.form.addRow("Shell command:", self.command)

        self.media_key = QComboBox()
        _fill(self.media_key, _MEDIA_ITEMS, b.media_key)
        self.form.addRow("Media key:", self.media_key)

        self.sink = QComboBox()
        try:
            sinks = pw.list_sinks()
        except Exception:
            sinks = []
        for s in sinks:
            self.sink.addItem(s.get("description") or s["name"], s["name"])
        if b.sink:
            si = self.sink.findData(b.sink)
            if si >= 0:
                self.sink.setCurrentIndex(si)
            else:
                self.sink.addItem(b.sink, b.sink)
                self.sink.setCurrentIndex(self.sink.count() - 1)
        self.form.addRow("Sink:", self.sink)

        self.led = QComboBox()
        _fill(self.led, _LED_ITEMS, b.led)
        self.form.addRow("LED:", self.led)

        self._sync_button()

    def _sync_button(self) -> None:
        act = self.action.currentData()
        self._set_row_visible(self.target, act in ("toggle_mute", "solo", "reset_volume"))
        self._set_row_visible(self.command, act == "shell")
        self._set_row_visible(self.media_key, act == "media")
        self._set_row_visible(self.sink, act == "set_default_sink")
        self._set_row_visible(self.led, act != "none")

    # ================================================================
    # shared helpers
    # ================================================================
    def _set_row_visible(self, field: QWidget, visible: bool) -> None:
        field.setVisible(visible)
        label = self.form.labelForField(field)
        if label is not None:
            label.setVisible(visible)

    def _on_learn(self) -> None:
        self.learn_btn.setText("… move an element")
        self.learn_btn.setEnabled(False)
        self._request_learn(self.element_id)

    def set_learned(self, cc: int, conflict: Optional[str]) -> None:
        self.learned_cc = cc
        self.learn_btn.setText("MIDI-Learn")
        self.learn_btn.setEnabled(True)
        txt = f"New: CC {cc}"
        if conflict:
            txt += f"  ⚠ conflict with '{conflict}'"
        self.learn_label.setText(txt)

    # ================================================================
    # result
    # ================================================================
    def result_assignment(self):
        """Return a ContinuousAssign or ButtonAssign."""
        if self.kind == "continuous":
            return ContinuousAssign(
                mode=self.mode.currentData(),
                match_by=self.match_by.currentData(),
                match_value=self.match_value.text().strip(),
                min=self.vmin.value(),
                max=self.vmax.value(),
                curve=self.curve.currentData(),
                invert=self.invert.isChecked(),
                default=self.vdefault.value(),
                solo_exempt=self.solo_exempt.isChecked(),
            )
        return ButtonAssign(
            action=self.action.currentData(),
            target=self.target.currentData(),
            command=self.command.text(),
            media_key=self.media_key.currentData(),
            sink=self.sink.currentData() or self.sink.currentText(),
            led=self.led.currentData(),
        )
