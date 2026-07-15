"""Clickable device elements with live feedback (fader, knob, button).

Each element is a QWidget that:
  * emits ``clicked(element_id)`` on click,
  * distinguishes assigned/unassigned visually,
  * briefly lights up on ``pulse(value)`` (real MIDI from the device).
"""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from .theme import Palette, _mix


class DeviceElement(QWidget):
    clicked = pyqtSignal(str)

    def __init__(self, element_id: str, kind: str, label: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.element_id = element_id
        self.kind = kind          # 'button' | 'fader' | 'knob'
        self.label = label
        self._assigned = False
        self._summary = ""
        self._value = 0.0
        self._has_value = False
        self._glow = 0.0
        self._pal: Palette | None = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._decay)

    # -- state ------------------------------------------------------------
    def set_palette(self, pal: Palette) -> None:
        self._pal = pal
        self.update()

    def set_assigned(self, assigned: bool, summary: str = "") -> None:
        self._assigned = assigned
        self._summary = summary
        self.setToolTip(f"<b>{self.label}</b><br>{summary or 'not assigned'}"
                        f"<br><i>{self.element_id}</i>")
        self.update()

    def pulse(self, value: int) -> None:
        self._value = max(0.0, min(1.0, value / 127.0))
        self._has_value = True
        self._glow = 1.0
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def _decay(self) -> None:
        self._glow -= 0.06
        if self._glow <= 0.0:
            self._glow = 0.0
            self._timer.stop()
        self.update()

    # -- interaction ------------------------------------------------------
    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.element_id)

    # -- painting ---------------------------------------------------------
    def paintEvent(self, _e) -> None:
        if self._pal is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.kind == "button":
            self._paint_button(p)
        elif self.kind == "fader":
            self._paint_fader(p)
        else:
            self._paint_knob(p)
        p.end()

    def _base_color(self) -> QColor:
        assert self._pal is not None
        return self._pal.accent if self._assigned else self._pal.unassigned

    def _glowed(self, base: QColor) -> QColor:
        if self._glow <= 0 or self._pal is None:
            return base
        return _mix(base, self._pal.live, min(1.0, self._glow))

    def _paint_button(self, p: QPainter) -> None:
        pal = self._pal
        assert pal is not None
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        base = self._glowed(self._base_color())
        path = QPainterPath()
        path.addRoundedRect(r, 4, 4)
        if self._assigned:
            fill = _mix(pal.accent_soft, pal.live, self._glow) if self._glow else pal.accent_soft
            p.fillPath(path, fill)
        elif self._glow:
            p.fillPath(path, _mix(pal.panel, pal.live, self._glow * 0.5))
        pen = QPen(base, 2.0 if (self._assigned or self._glow) else 1.2)
        p.setPen(pen)
        p.drawPath(path)
        # label
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        font.setBold(self._assigned)
        p.setFont(font)
        p.setPen(pal.text if (self._assigned or self._glow) else pal.text_dim)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.label)

    def _paint_fader(self, p: QPainter) -> None:
        pal = self._pal
        assert pal is not None
        w = self.width()
        h = self.height()
        track_w = 8.0
        cx = w / 2.0
        top, bottom = 8.0, h - 8.0
        track = QRectF(cx - track_w / 2, top, track_w, bottom - top)
        tpath = QPainterPath()
        tpath.addRoundedRect(track, track_w / 2, track_w / 2)
        p.fillPath(tpath, pal.panel_line)
        # fill from bottom up to value
        if self._has_value:
            fill_top = bottom - (bottom - top) * self._value
            fill = QRectF(cx - track_w / 2, fill_top, track_w, bottom - fill_top)
            fpath = QPainterPath()
            fpath.addRoundedRect(fill, track_w / 2, track_w / 2)
            p.fillPath(fpath, self._glowed(self._base_color()))
        # handle
        yv = self._value if self._has_value else 0.5
        y = bottom - (bottom - top) * yv
        cap = QRectF(cx - 15, y - 6, 30, 12)
        cpath = QPainterPath()
        cpath.addRoundedRect(cap, 3, 3)
        cap_col = self._glowed(pal.accent if self._assigned else pal.text_dim)
        p.fillPath(cpath, _mix(pal.panel, cap_col, 0.85))
        p.setPen(QPen(cap_col, 1.5))
        p.drawPath(cpath)
        p.setPen(QPen(pal.bg, 1.0))
        p.drawLine(int(cx - 10), int(y), int(cx + 10), int(y))

    def _paint_knob(self, p: QPainter) -> None:
        import math
        pal = self._pal
        assert pal is not None
        w, h = self.width(), self.height()
        d = min(w, h) - 6
        cx, cy = w / 2.0, h / 2.0
        rad = d / 2.0
        ring = self._glowed(self._base_color())
        p.setPen(QPen(pal.panel_line, 3.0))
        p.drawEllipse(QRectF(cx - rad, cy - rad, d, d))
        # value indicator
        val = self._value if self._has_value else 0.5
        ang = math.radians(-135 + 270 * val)
        p.setPen(QPen(ring, 3.0))
        x2 = cx + math.sin(ang) * rad * 0.85
        y2 = cy - math.cos(ang) * rad * 0.85
        p.drawLine(int(cx), int(cy), int(x2), int(y2))
        p.setPen(QPen(ring, 2.0 if self._assigned else 1.2))
        p.drawArc(int(cx - rad), int(cy - rad), int(d), int(d), (90 + 135) * 16, -270 * 16)
