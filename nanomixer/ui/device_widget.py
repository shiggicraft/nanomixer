"""Scale, clickable image of the nanoKONTROL2.

Layout (as on the device): the transport/marker/track cluster on the left, the
8 channel strips on the right (knob on top, S/M/R buttons, long fader at the bottom).
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ..config.schema import ContinuousAssign, Profile
from ..config.schema import DeviceMap
from .theme import Palette
from .widgets import DeviceElement

# labels of the transport elements
_TRANSPORT_LABELS = {
    "track_prev": "TRK ◀", "track_next": "TRK ▶",
    "cycle": "CYCLE",
    "marker_set": "SET", "marker_prev": "MK ◀", "marker_next": "MK ▶",
    "rewind": "◀◀", "forward": "▶▶", "stop": "■", "play": "▶", "record": "●",
}

_MODE_LABEL = {
    "focused": "Focused window", "media": "Media (all)", "binary": "Program",
    "master": "System sink", "mic": "Microphone", "none": "—",
}
_ACTION_LABEL = {
    "none": "—", "toggle_mute": "Mute", "solo": "Solo",
    "set_default_sink": "Default sink", "shell": "Shell", "reset_volume": "Reset",
    "media": "Media",
}


class DeviceWidget(QFrame):
    elementClicked = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("deviceFrame")
        self.elements: dict[str, DeviceElement] = {}
        self._pal: Palette | None = None
        self._build()

    # -- construction -----------------------------------------------------
    def _make(self, eid: str, kind: str, label: str, w: int, h: int) -> DeviceElement:
        el = DeviceElement(eid, kind, label, self)
        el.setFixedSize(w, h)
        el.clicked.connect(self.elementClicked)
        self.elements[eid] = el
        return el

    def _build(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(16)
        root.addWidget(self._build_transport())
        root.addWidget(self._vline())
        root.addLayout(self._build_channels())

    def _vline(self) -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.Shape.VLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        return line

    def _build_transport(self) -> QWidget:
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        v.addWidget(self._section_label("TRANSPORT"))

        # Track + Cycle
        top = QGridLayout()
        top.setSpacing(4)
        top.addWidget(self._make("track_prev", "button", _TRANSPORT_LABELS["track_prev"], 52, 24), 0, 0)
        top.addWidget(self._make("track_next", "button", _TRANSPORT_LABELS["track_next"], 52, 24), 0, 1)
        top.addWidget(self._make("cycle", "button", _TRANSPORT_LABELS["cycle"], 52, 24), 1, 0, 1, 2)
        v.addLayout(top)

        # Marker
        v.addWidget(self._section_label("MARKER"))
        mk = QHBoxLayout()
        mk.setSpacing(4)
        for eid in ("marker_set", "marker_prev", "marker_next"):
            mk.addWidget(self._make(eid, "button", _TRANSPORT_LABELS[eid], 44, 24))
        v.addLayout(mk)

        # Transport buttons
        tr = QHBoxLayout()
        tr.setSpacing(4)
        for eid in ("rewind", "forward", "stop", "play", "record"):
            tr.addWidget(self._make(eid, "button", _TRANSPORT_LABELS[eid], 30, 30))
        v.addLayout(tr)
        v.addStretch(1)
        return panel

    def _build_channels(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        for i in range(1, 9):
            row.addWidget(self._build_channel(i))
        return row

    def _build_channel(self, i: int) -> QWidget:
        col = QWidget()
        v = QVBoxLayout(col)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(5)
        v.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        v.addWidget(self._make(f"knob{i}", "knob", f"Knob {i}", 46, 46),
                    alignment=Qt.AlignmentFlag.AlignHCenter)
        for prefix, letter in (("s", "S"), ("m", "M"), ("r", "R")):
            v.addWidget(self._make(f"{prefix}{i}", "button", letter, 54, 20),
                        alignment=Qt.AlignmentFlag.AlignHCenter)
        v.addWidget(self._make(f"slider{i}", "fader", f"Fader {i}", 46, 150),
                    alignment=Qt.AlignmentFlag.AlignHCenter)
        num = QLabel(str(i))
        num.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        f = num.font()
        f.setBold(True)
        num.setFont(f)
        v.addWidget(num)
        return col

    def _section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        f = lbl.font()
        f.setPointSizeF(max(7.0, f.pointSizeF() - 2))
        f.setBold(True)
        lbl.setFont(f)
        return lbl

    # -- state ------------------------------------------------------------
    def set_palette(self, pal: Palette) -> None:
        self._pal = pal
        for el in self.elements.values():
            el.set_palette(pal)
        self.setStyleSheet(
            f"#deviceFrame {{ background: {pal.panel.name()}; border: 1px solid "
            f"{pal.panel_line.name()}; border-radius: 10px; }}"
        )

    def set_assignments(self, profile: Profile, device: DeviceMap) -> None:
        for i in range(1, 9):
            self._apply_continuous(f"slider{i}", profile.slider(i))
            self._apply_continuous(f"knob{i}", profile.knob(i))
        for eid in self.elements:
            if eid.startswith(("slider", "knob")):
                continue
            b = profile.button(eid)
            summary = _ACTION_LABEL.get(b.action, b.action)
            if b.action == "shell" and b.command:
                summary = f"Shell: {b.command}"
            elif b.action == "media":
                summary = f"Media: {b.media_key}"
            elif b.action == "set_default_sink" and b.sink:
                summary = f"Sink: {b.sink}"
            elif b.action in ("toggle_mute", "solo", "reset_volume") and b.target:
                summary = f"{_ACTION_LABEL[b.action]} -> {b.target}"
            self.elements[eid].set_assigned(b.is_assigned, summary)

    def _apply_continuous(self, eid: str, a: ContinuousAssign) -> None:
        el = self.elements.get(eid)
        if el is None:
            return
        if a.mode == "binary" and a.match_value:
            summary = f"Program: {a.match_value}"
        else:
            summary = _MODE_LABEL.get(a.mode, a.mode)
        el.set_assigned(a.is_assigned, summary)

    def pulse(self, element_id: str, value: int) -> None:
        el = self.elements.get(element_id)
        if el is not None:
            el.pulse(value)
