"""Color/theme derivation. Follows the Plasma system palette (Breeze), but picks
strong accents for assigned/active elements. No hard override of the system
colors — only complementary accent values + a subtle stylesheet.
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QWidget


@dataclass
class Palette:
    bg: QColor
    panel: QColor
    panel_line: QColor
    text: QColor
    text_dim: QColor
    accent: QColor        # assigned elements
    accent_soft: QColor   # assigned elements, fill
    unassigned: QColor    # greyed out
    live: QColor          # live feedback (device moved)
    is_dark: bool


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )


def derive_palette(widget: QWidget) -> Palette:
    pal = widget.palette()
    bg = pal.color(QPalette.ColorRole.Window)
    text = pal.color(QPalette.ColorRole.WindowText)
    accent = pal.color(QPalette.ColorRole.Highlight)
    is_dark = bg.lightness() < 128

    black = QColor(0, 0, 0)
    white = QColor(255, 255, 255)
    panel = _mix(bg, white if is_dark else black, 0.06)
    panel_line = _mix(bg, white if is_dark else black, 0.16)
    text_dim = _mix(text, bg, 0.55)
    unassigned = _mix(text, bg, 0.72)
    accent_soft = _mix(bg, accent, 0.35)
    # Live: warm, very bright accent, clearly distinct from the "assigned" state
    live = QColor(90, 220, 160) if is_dark else QColor(20, 160, 110)
    return Palette(
        bg=bg, panel=panel, panel_line=panel_line, text=text, text_dim=text_dim,
        accent=accent, accent_soft=accent_soft, unassigned=unassigned,
        live=live, is_dark=is_dark,
    )


def apply_app_style(app: QApplication) -> None:
    """Subtle stylesheet — the base palette stays the one from Plasma."""
    app.setStyle("Fusion") if app.style().name().lower() not in ("breeze",) else None
    app.setStyleSheet(
        """
        QToolTip { padding: 4px; }
        QGroupBox { font-weight: 600; margin-top: 10px; border: 1px solid palette(mid);
                    border-radius: 6px; }
        QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
        QPushButton { padding: 5px 12px; border-radius: 5px; }
        QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox { padding: 3px 6px; border-radius: 4px; }
        """
    )
