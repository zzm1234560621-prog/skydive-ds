"""Skydive-grade PyQt6 UI: fullscreen click-through glowing Overlay, floating Command Capsule, and Settings Dialog."""

from __future__ import annotations

import ctypes
import math
import sys
import time
from dataclasses import dataclass
from typing import Callable, Optional

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .config import PROVIDER_PRESETS, AppConfig, try_import_opencode_key
from .hardware import PROFILE_PRESETS, HardwareInfo

WDA_EXCLUDEFROMCAPTURE = 0x00000011


def exclude_window_from_capture(widget: QWidget) -> None:
    """
    Hide Skydive's own overlay/capsule/HUD from DXGI & mss screenshots (Windows 10 2004+ / 11)
    while keeping them 100% visible to human eyes, so our UI NEVER obscures apps seen by DeepSeek!
    """
    if sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        if hwnd:
            ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


@dataclass
class OverlayEffect:
    kind: str  # "click" | "highlight" | "drag"
    x: float  # logical widget x
    y: float  # logical widget y
    x2: float = 0.0
    y2: float = 0.0
    label: str = ""
    created_at: float = 0.0
    duration: float = 1.4


class SkydiveOverlayWindow(QWidget):
    """Fullscreen transparent, click-through overlay drawing edge glow, live cursor comet trail, click ripples, and annotations."""

    def __init__(self, accent_hex: str = "#38BDF8") -> None:
        super().__init__()
        self._accent = QColor(accent_hex)
        self._active = False
        self._phase = 0.0
        self._effects: list[OverlayEffect] = []
        self._trail: list[tuple[float, float, float]] = []  # (lx, ly, timestamp)
        self._cursor_label: str = "Skydive"
        self._app_banner: tuple[str, float] = ("", 0.0)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._sync_geometry()

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60fps smooth glow & ripples
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        exclude_window_from_capture(self)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        exclude_window_from_capture(self)

    def _sync_geometry(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen:
            self.setGeometry(screen.geometry())

    def _phys_to_logical(self, px: int, py: int) -> tuple[float, float]:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return float(px), float(py)
        dpr = screen.devicePixelRatio() or 1.0
        geo = screen.geometry()
        lx = (px / dpr) - geo.x()
        ly = (py / dpr) - geo.y()
        return lx, ly

    def set_accent(self, accent_hex: str) -> None:
        self._accent = QColor(accent_hex)
        self.update()

    def set_active(self, active: bool) -> None:
        self._active = active
        if active:
            self._sync_geometry()
            self.show()
        self.update()

    def add_click_ripple(self, px: int, py: int, label: str = "") -> None:
        lx, ly = self._phys_to_logical(px, py)
        self._effects.append(
            OverlayEffect(
                kind="click",
                x=lx,
                y=ly,
                label=label,
                created_at=time.perf_counter(),
                duration=1.15,
            )
        )
        self.show()
        self.update()

    def add_highlight(self, px: int, py: int, label: str = "") -> None:
        lx, ly = self._phys_to_logical(px, py)
        self._effects.append(
            OverlayEffect(
                kind="highlight",
                x=lx,
                y=ly,
                label=label,
                created_at=time.perf_counter(),
                duration=2.6,
            )
        )
        self.show()
        self.update()

    def add_drag_trail(self, x1: int, y1: int, x2: int, y2: int) -> None:
        lx1, ly1 = self._phys_to_logical(x1, y1)
        lx2, ly2 = self._phys_to_logical(x2, y2)
        self._effects.append(
            OverlayEffect(
                kind="drag",
                x=lx1,
                y=ly1,
                x2=lx2,
                y2=ly2,
                created_at=time.perf_counter(),
                duration=1.4,
            )
        )
        self.show()
        self.update()

    def set_cursor_label(self, label: str) -> None:
        self._cursor_label = (label or "Skydive")[:24]

    def add_cursor_point(self, px: int, py: int) -> None:
        lx, ly = self._phys_to_logical(px, py)
        now = time.perf_counter()
        self._trail.append((lx, ly, now))
        if len(self._trail) > 54:
            self._trail = self._trail[-54:]
        self.show()

    def show_app_banner(self, text: str) -> None:
        self._app_banner = (text, time.perf_counter())
        self.show()
        self.update()

    def clear_effects(self) -> None:
        self._effects.clear()
        self._trail.clear()
        self.update()

    def _tick(self) -> None:
        now = time.perf_counter()
        self._effects = [e for e in self._effects if (now - e.created_at) < e.duration]
        self._trail = [pt for pt in self._trail if (now - pt[2]) < 1.1]
        banner_alive = bool(self._app_banner[0]) and (now - self._app_banner[1]) < 3.0
        if self._active or self._effects or self._trail or banner_alive:
            self._phase = (self._phase + 0.055) % (2.0 * math.pi)
            self.update()
        elif self.isVisible():
            self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802
        now = time.perf_counter()
        banner_alive = bool(self._app_banner[0]) and (now - self._app_banner[1]) < 3.0
        if not self._active and not self._effects and not self._trail and not banner_alive:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width()
        h = self.height()

        # 0) Live glowing mouse comet trail so the user sees exactly how the cursor moves
        if len(self._trail) >= 2:
            for i in range(1, len(self._trail)):
                x0, y0, t0 = self._trail[i - 1]
                x1, y1, t1 = self._trail[i]
                age = now - t1
                fade = max(0.0, 1.0 - age / 1.1)
                if fade <= 0.01:
                    continue
                c = QColor("#38BDF8")
                c.setAlpha(int(220 * fade))
                pen = QPen(c, 2.0 + 4.0 * fade, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))
            # Bright glowing AI cursor head + Skydive-style floating action pill right next to the pointer
            hx, hy, ht = self._trail[-1]
            hfade = max(0.0, 1.0 - (now - ht) / 1.1)
            if hfade > 0.05:
                rg = QRadialGradient(QPointF(hx, hy), 20.0)
                c_in = QColor("#38BDF8")
                c_in.setAlpha(int(170 * hfade))
                c_out = QColor("#38BDF8")
                c_out.setAlpha(0)
                rg.setColorAt(0.0, c_in)
                rg.setColorAt(1.0, c_out)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(rg))
                painter.drawEllipse(QPointF(hx, hy), 20.0, 20.0)

                hc = QColor("#FFFFFF")
                hc.setAlpha(int(250 * hfade))
                painter.setPen(QPen(QColor(56, 189, 248, int(245 * hfade)), 3.0))
                painter.setBrush(hc)
                painter.drawEllipse(QPointF(hx, hy), 7.5, 7.5)
                if self._cursor_label:
                    self._draw_pill_label(painter, hx + 18, hy + 14, f"✦ {self._cursor_label}", hfade)

        # 0.5) Top-center active/launched app banner
        if banner_alive:
            bfade = max(0.0, 1.0 - max(0.0, (now - self._app_banner[1]) - 2.0))
            self._draw_pill_label(painter, w / 2.0 - 110, 22, self._app_banner[0], bfade)

        # 1) Skydive-style breathing glowing screen edge aura when active
        if self._active:
            pulse = 0.55 + 0.45 * math.sin(self._phase)
            c1 = QColor(self._accent)
            c1.setAlpha(int(120 + 70 * pulse))
            c2 = QColor("#818CF8")
            c2.setAlpha(int(100 + 60 * pulse))

            grad = QLinearGradient(0, 0, w, h)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(0.5, c2)
            grad.setColorAt(1.0, c1)

            # Soft outer glow + crisp inner rim
            for pen_w, alpha_mul in ((14, 0.22), (7, 0.45), (3, 0.95)):
                g = QLinearGradient(0, 0, w, h)
                gc1 = QColor(c1)
                gc1.setAlpha(int(c1.alpha() * alpha_mul))
                gc2 = QColor(c2)
                gc2.setAlpha(int(c2.alpha() * alpha_mul))
                g.setColorAt(0.0, gc1)
                g.setColorAt(0.5, gc2)
                g.setColorAt(1.0, gc1)
                painter.setPen(QPen(QBrush(g), pen_w))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(QRectF(2, 2, w - 4, h - 4), 10, 10)

        # 2) Render active click ripples, highlights, and drag trails
        now = time.perf_counter()
        for eff in self._effects:
            progress = min(1.0, (now - eff.created_at) / eff.duration)
            fade = max(0.0, 1.0 - progress**1.6)

            if eff.kind == "click":
                radius = 10.0 + 38.0 * (1.0 - (1.0 - progress) ** 3)
                ring_c = QColor(self._accent)
                ring_c.setAlpha(int(230 * fade))
                painter.setPen(QPen(ring_c, 3.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(eff.x, eff.y), radius, radius)

                dot_c = QColor("#FFFFFF")
                dot_c.setAlpha(int(240 * fade))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(dot_c)
                painter.drawEllipse(QPointF(eff.x, eff.y), 5.0 * fade + 1.5, 5.0 * fade + 1.5)

                if eff.label:
                    self._draw_pill_label(painter, eff.x + 16, eff.y - 24, eff.label, fade)

            elif eff.kind == "highlight":
                pulse = 1.0 + 0.14 * math.sin(self._phase * 2.5)
                rad = 26.0 * pulse
                rg = QRadialGradient(QPointF(eff.x, eff.y), rad * 1.4)
                inner = QColor(self._accent)
                inner.setAlpha(int(95 * fade))
                outer = QColor(self._accent)
                outer.setAlpha(0)
                rg.setColorAt(0.0, inner)
                rg.setColorAt(1.0, outer)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(rg))
                painter.drawEllipse(QPointF(eff.x, eff.y), rad * 1.4, rad * 1.4)

                ring = QColor("#38BDF8")
                ring.setAlpha(int(245 * fade))
                painter.setPen(QPen(ring, 2.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(eff.x, eff.y), rad, rad)

                if eff.label:
                    self._draw_pill_label(painter, eff.x + 28, eff.y - 16, eff.label, fade)

            elif eff.kind == "drag":
                line_c = QColor("#A78BFA")
                line_c.setAlpha(int(220 * fade))
                pen = QPen(line_c, 3.0, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(QPointF(eff.x, eff.y), QPointF(eff.x2, eff.y2))
                painter.setBrush(line_c)
                painter.drawEllipse(QPointF(eff.x2, eff.y2), 6, 6)

    def _draw_pill_label(
        self, painter: QPainter, x: float, y: float, text: str, fade: float
    ) -> None:
        font = QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(text) + 20
        th = fm.height() + 10
        x = max(12.0, min(self.width() - tw - 12.0, x))
        y = max(12.0, min(self.height() - th - 12.0, y))

        bg = QColor(15, 23, 42, int(225 * fade))
        border = QColor(self._accent)
        border.setAlpha(int(210 * fade))
        painter.setPen(QPen(border, 1.4))
        painter.setBrush(bg)
        painter.drawRoundedRect(QRectF(x, y, tw, th), th / 2.0, th / 2.0)

        fg = QColor(248, 250, 252, int(255 * fade))
        painter.setPen(fg)
        painter.drawText(QRectF(x, y, tw, th), Qt.AlignmentFlag.AlignCenter, text)


class MicWaveIndicator(QWidget):
    """Compact animated audio waveform bar inside the Skydive Command Capsule."""

    def __init__(self) -> None:
        super().__init__()
        self._level = 0.0
        self._active = False
        self.setFixedSize(36, 22)

    def set_state(self, active: bool, level: float = 0.0) -> None:
        self._active = active
        self._level = max(0.0, min(1.0, level))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bars = 5
        bw = 3.5
        gap = 3.5
        total_w = bars * bw + (bars - 1) * gap
        start_x = (self.width() - total_w) / 2.0
        mid_y = self.height() / 2.0
        weights = (0.45, 0.8, 1.0, 0.75, 0.5)
        color = QColor("#38BDF8") if self._active else QColor("#64748B")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for i in range(bars):
            h = 4.0 + (15.0 * self._level * weights[i] if self._active else 0.0)
            x = start_x + i * (bw + gap)
            p.drawRoundedRect(QRectF(x, mid_y - h / 2.0, bw, h), 1.8, 1.8)


class SkydiveCapsuleWindow(QWidget):
    """Floating frosted-glass Skydive Command Capsule with voice toggle, text input, and live latency HUD."""

    submit_requested = pyqtSignal(str)
    resume_requested = pyqtSignal()
    new_task_requested = pyqtSignal()
    stop_requested = pyqtSignal()
    mic_toggled = pyqtSignal()
    shortcuts_toggled = pyqtSignal()
    hud_toggled = pyqtSignal()
    settings_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._drag_offset: Optional[QPoint] = None
        self._busy = False
        self._mic_on = False
        self._saved_idle_pos: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(720)

        self._build_ui()
        self._position_bottom_center()
        exclude_window_from_capture(self)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        exclude_window_from_capture(self)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)

        card = QFrame()
        card.setObjectName("CapsuleCard")
        card.setStyleSheet(
            """
            QFrame#CapsuleCard {
                background-color: rgba(15, 23, 42, 236);
                border: 1px solid rgba(56, 189, 248, 125);
                border-radius: 18px;
            }
            QLabel {
                color: #E2E8F0;
                font-family: "Microsoft YaHei UI";
            }
            QLineEdit {
                background-color: rgba(30, 41, 59, 190);
                color: #F8FAFC;
                border: 1px solid rgba(148, 163, 184, 70);
                border-radius: 11px;
                padding: 8px 12px;
                font-size: 13px;
                font-family: "Microsoft YaHei UI";
            }
            QLineEdit:focus {
                border: 1px solid rgba(56, 189, 248, 220);
            }
            QPushButton {
                background-color: rgba(30, 41, 59, 210);
                color: #E2E8F0;
                border: 1px solid rgba(148, 163, 184, 75);
                border-radius: 10px;
                padding: 6px 12px;
                font-size: 12px;
                font-family: "Microsoft YaHei UI";
            }
            QPushButton:hover {
                background-color: rgba(51, 65, 85, 230);
                border-color: rgba(56, 189, 248, 180);
            }
            QPushButton#PrimaryBtn {
                background-color: #0284C7;
                color: #FFFFFF;
                border: none;
                font-weight: 600;
            }
            QPushButton#PrimaryBtn:hover {
                background-color: #0EA5E9;
            }
            QPushButton#DangerBtn {
                background-color: rgba(220, 38, 38, 210);
                color: #FFFFFF;
                border: none;
                font-weight: 600;
            }
            QPushButton#MicOnBtn {
                background-color: rgba(14, 165, 233, 215);
                color: #FFFFFF;
                border: 1px solid #7DD3FC;
                font-weight: 600;
            }
            """
        )

        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(8)

        # Header row: status dot + title + profile + latency HUD + settings + hide
        header = QHBoxLayout()
        header.setSpacing(8)

        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #22C55E; font-size: 11px;")
        header.addWidget(self.status_dot)

        self.title_lbl = QLabel("Skydive-DS")
        self.title_lbl.setStyleSheet("font-weight: 700; font-size: 12px; color: #F8FAFC;")
        header.addWidget(self.title_lbl)

        self.profile_badge = QLabel("Cloud-First")
        self.profile_badge.setStyleSheet(
            "background: rgba(56,189,248,45); color: #7DD3FC; border-radius: 7px; padding: 2px 7px; font-size: 11px;"
        )
        header.addWidget(self.profile_badge)

        self.latency_lbl = QLabel("就绪 · Alt+Space 呼出/暂停 · Ctrl+Shift+Space 语音 · 双击Esc急停")
        self.latency_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")
        header.addWidget(self.latency_lbl, 1)

        self.resume_btn = QPushButton("▶ 继续")
        self.resume_btn.setFixedHeight(26)
        self.resume_btn.setToolTip("带着完整上下文和清单，从上次暂停处继续执行 (Ctrl+Alt+R)")
        self.resume_btn.setStyleSheet(
            "QPushButton { background-color: rgba(22, 163, 74, 210); color: #FFFFFF; "
            "border: none; border-radius: 8px; padding: 2px 10px; font-weight: 600; }"
            "QPushButton:hover { background-color: #22C55E; }"
        )
        self.resume_btn.clicked.connect(self.resume_requested.emit)
        self.resume_btn.hide()
        header.addWidget(self.resume_btn)

        self.new_task_btn = QPushButton("+ 新任务")
        self.new_task_btn.setFixedHeight(26)
        self.new_task_btn.setToolTip("清空当前上下文与清单，开始全新任务 (Ctrl+Alt+N)")
        self.new_task_btn.clicked.connect(self.new_task_requested.emit)
        header.addWidget(self.new_task_btn)

        self.shortcuts_btn = QPushButton("⌨ 快捷键:开")
        self.shortcuts_btn.setFixedHeight(26)
        self.shortcuts_btn.setToolTip("开关 AI 模型优先使用 Windows 快捷键（开=极速连招，关=纯鼠标直观操作）")
        self.shortcuts_btn.clicked.connect(self.shortcuts_toggled.emit)
        header.addWidget(self.shortcuts_btn)

        self.hud_btn = QPushButton("📋 日志")
        self.hud_btn.setFixedHeight(26)
        self.hud_btn.setToolTip("显示 / 隐藏左下角实时监控日志窗口 (Ctrl+Alt+H)")
        self.hud_btn.clicked.connect(self.hud_toggled.emit)
        header.addWidget(self.hud_btn)

        self.settings_btn = QPushButton("设置")
        self.settings_btn.setFixedHeight(26)
        self.settings_btn.clicked.connect(self.settings_requested.emit)
        header.addWidget(self.settings_btn)

        self.hide_btn = QPushButton("—")
        self.hide_btn.setToolTip("最小化到系统托盘 (Alt+Space 呼出)")
        self.hide_btn.setFixedSize(26, 26)
        self.hide_btn.clicked.connect(self.hide)
        header.addWidget(self.hide_btn)

        self.close_btn = QPushButton("✕")
        self.close_btn.setToolTip("彻底退出 Skydive-DS")
        self.close_btn.setFixedSize(26, 26)
        self.close_btn.setStyleSheet(
            "QPushButton { background-color: rgba(127, 29, 29, 170); color: #FECACA; "
            "border: 1px solid rgba(248, 113, 113, 120); border-radius: 8px; font-weight: 700; }"
            "QPushButton:hover { background-color: #DC2626; color: #FFFFFF; }"
        )
        self.close_btn.clicked.connect(self.quit_requested.emit)
        header.addWidget(self.close_btn)

        layout.addLayout(header)

        # Input row: Mic button + wave + command edit + run/stop button
        self._input_row_widget = QWidget()
        row = QHBoxLayout(self._input_row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        self.mic_btn = QPushButton("🎤 语音")
        self.mic_btn.setFixedHeight(36)
        self.mic_btn.setToolTip("开关 0.1s 离线实时语音监听 (Ctrl+Shift+Space)")
        self.mic_btn.clicked.connect(self.mic_toggled.emit)
        row.addWidget(self.mic_btn)

        self.wave = MicWaveIndicator()
        row.addWidget(self.wave)

        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("直接说话或输入指令，例如：打开记事本写一段今天的工作总结…")
        self.input_edit.returnPressed.connect(self._on_submit)
        row.addWidget(self.input_edit, 1)

        self.action_btn = QPushButton("执行")
        self.action_btn.setObjectName("PrimaryBtn")
        self.action_btn.setFixedSize(72, 36)
        self.action_btn.clicked.connect(self._on_primary_click)
        row.addWidget(self.action_btn)

        layout.addWidget(self._input_row_widget)

        # Compact stop button shown in header ONLY while auto-tucked during execution
        self.compact_stop_btn = QPushButton("⏹ 急停")
        self.compact_stop_btn.setObjectName("DangerBtn")
        self.compact_stop_btn.setFixedHeight(24)
        self.compact_stop_btn.clicked.connect(self.stop_requested.emit)
        self.compact_stop_btn.hide()
        header.addWidget(self.compact_stop_btn)

        # Live subtitle / feedback bar
        self.subtitle_lbl = QLabel("提示：首次使用请点右上角「设置」填入或导入 OpenCode API Key。")
        self.subtitle_lbl.setWordWrap(True)
        self.subtitle_lbl.setStyleSheet("color: #CBD5E1; font-size: 12px; padding: 0 2px;")
        layout.addWidget(self.subtitle_lbl)

        outer.addWidget(card)

    def _position_bottom_center(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        avail = screen.availableGeometry()
        self.adjustSize()
        # Dock near bottom-center (above taskbar) so it NEVER blocks browser tabs, address bars, or app search bars!
        x = avail.x() + (avail.width() - self.width()) // 2
        y = avail.y() + avail.height() - self.height() - 16
        self.move(x, y)

    def _position_compact_corner(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        avail = screen.availableGeometry()
        self.adjustSize()
        # Tuck tiny status pill cleanly at bottom-right corner above taskbar during active AI execution
        x = avail.x() + avail.width() - self.width() - 14
        y = avail.y() + avail.height() - self.height() - 14
        self.move(x, y)

    def _on_submit(self) -> None:
        text = self.input_edit.text().strip()
        if not text:
            return
        self.input_edit.clear()
        self.submit_requested.emit(text)

    def _on_primary_click(self) -> None:
        if self._busy:
            self.stop_requested.emit()
        else:
            self._on_submit()

    def set_profile_text(self, text: str) -> None:
        self.profile_badge.setText(text)

    def set_latency_text(self, text: str) -> None:
        self.latency_lbl.setText(text)

    def set_subtitle(self, text: str) -> None:
        self.subtitle_lbl.setText(text)

    def set_can_resume(self, can_resume: bool) -> None:
        self.resume_btn.setVisible(can_resume and not self._busy)

    def set_model_shortcuts_state(self, enabled: bool) -> None:
        if enabled:
            self.shortcuts_btn.setText("⌨ 快捷键:开")
            self.shortcuts_btn.setStyleSheet(
                "QPushButton { background-color: rgba(14, 165, 233, 165); color: #F0F9FF; "
                "border: 1px solid rgba(56, 189, 248, 200); border-radius: 8px; padding: 2px 8px; font-weight: 600; }"
                "QPushButton:hover { background-color: rgba(14, 165, 233, 215); }"
            )
        else:
            self.shortcuts_btn.setText("⌨ 快捷键:关")
            self.shortcuts_btn.setStyleSheet(
                "QPushButton { background-color: rgba(30, 41, 59, 190); color: #94A3B8; "
                "border: 1px solid rgba(148, 163, 184, 70); border-radius: 8px; padding: 2px 8px; }"
                "QPushButton:hover { background-color: rgba(51, 65, 85, 220); color: #E2E8F0; }"
            )

    def set_busy(self, busy: bool) -> None:
        was_busy = self._busy
        self._busy = busy
        # Prevent AI keystrokes/paste from accidentally typing into Skydive's own input box!
        self.input_edit.setEnabled(not busy)
        if busy:
            if not was_busy:
                self._saved_idle_pos = self.pos()
            self.resume_btn.hide()
            self.new_task_btn.hide()
            self.shortcuts_btn.hide()
            self.hud_btn.hide()
            self.settings_btn.hide()
            self.hide_btn.hide()
            self.profile_badge.hide()
            self.latency_lbl.hide()
            self._input_row_widget.hide()
            self.compact_stop_btn.show()
            self.input_edit.clearFocus()
            self.clearFocus()
            self.status_dot.setStyleSheet("color: #38BDF8; font-size: 11px;")
            self.setFixedWidth(330)
            self._position_compact_corner()
        else:
            self.compact_stop_btn.hide()
            self.new_task_btn.show()
            self.shortcuts_btn.show()
            self.hud_btn.show()
            self.settings_btn.show()
            self.hide_btn.show()
            self.profile_badge.show()
            self.latency_lbl.show()
            self._input_row_widget.show()
            self.status_dot.setStyleSheet("color: #22C55E; font-size: 11px;")
            self.action_btn.setText("执行")
            self.action_btn.setObjectName("PrimaryBtn")
            self.setFixedWidth(720)
            self.adjustSize()
            if self._saved_idle_pos is not None:
                self.move(self._saved_idle_pos)
            else:
                self._position_bottom_center()
        self.action_btn.style().unpolish(self.action_btn)
        self.action_btn.style().polish(self.action_btn)

    def set_mic_state(self, on: bool, level: float = 0.0) -> None:
        self._mic_on = on
        self.wave.set_state(on, level)
        self.mic_btn.setText("🔴 监听中" if on else "🎤 语音")
        self.mic_btn.setObjectName("MicOnBtn" if on else "")
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)

    def update_mic_level(self, level: float) -> None:
        self.wave.set_state(self._mic_on, level)

    def toggle_and_focus(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()
            self.input_edit.setFocus()

    # Allow dragging the frameless capsule smoothly
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None


class SkydiveLogHudWindow(QWidget):
    """Bottom-left always-on-top live backend monitor with close button & drag support (excluded from capture)."""

    closed_by_user = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._task_start_ts: Optional[float] = None
        self._running = False
        self._user_hidden = False
        self._drag_offset: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(440, 320)

        self._build_ui()
        self._position_bottom_left()
        exclude_window_from_capture(self)

        self._clock = QTimer(self)
        self._clock.setInterval(100)
        self._clock.timeout.connect(self._tick_timer)
        self._clock.start()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        exclude_window_from_capture(self)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)

        card = QFrame()
        card.setObjectName("HudCard")
        card.setStyleSheet(
            """
            QFrame#HudCard {
                background-color: rgba(10, 15, 28, 224);
                border: 1px solid rgba(56, 189, 248, 130);
                border-radius: 14px;
            }
            QLabel {
                color: #E2E8F0;
                font-family: "Microsoft YaHei UI", "Consolas";
            }
            QPlainTextEdit {
                background-color: rgba(15, 23, 42, 165);
                color: #CBD5E1;
                border: 1px solid rgba(148, 163, 184, 45);
                border-radius: 8px;
                font-family: "Consolas", "Microsoft YaHei UI";
                font-size: 11px;
                padding: 4px 6px;
            }
            """
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(5)

        top = QHBoxLayout()
        self.title_lbl = QLabel("⚡ Skydive-DS 后台实时监控")
        self.title_lbl.setStyleSheet("font-weight: 700; font-size: 12px; color: #38BDF8;")
        top.addWidget(self.title_lbl)

        self.timer_lbl = QLabel("⏱ 00:00.0")
        self.timer_lbl.setStyleSheet(
            "background: rgba(56,189,248,40); color: #F8FAFC; border-radius: 6px; padding: 1px 7px; font-weight: 700; font-size: 11px;"
        )
        top.addWidget(self.timer_lbl)
        top.addStretch(1)

        self.close_hud_btn = QPushButton("✕")
        self.close_hud_btn.setFixedSize(22, 22)
        self.close_hud_btn.setToolTip("关闭日志监控窗口（可随时点胶囊「📋 日志」或 Ctrl+Alt+H 重新打开）")
        self.close_hud_btn.setStyleSheet(
            "QPushButton { background-color: rgba(51, 65, 85, 180); color: #CBD5E1; border: none; border-radius: 6px; font-weight: 700; font-size: 11px; }"
            "QPushButton:hover { background-color: #DC2626; color: #FFFFFF; }"
        )
        self.close_hud_btn.clicked.connect(self.hide_by_user)
        top.addWidget(self.close_hud_btn)
        layout.addLayout(top)

        self.meta_lbl = QLabel("🪟 窗口: 等待任务 | 🖱 鼠标: (-, -)")
        self.meta_lbl.setStyleSheet("color: #93C5FD; font-size: 11px;")
        layout.addWidget(self.meta_lbl)

        self.checklist_lbl = QLabel("")
        self.checklist_lbl.setWordWrap(True)
        self.checklist_lbl.setStyleSheet(
            "background-color: rgba(30, 41, 59, 175); color: #E0F2FE; "
            "border: 1px solid rgba(56, 189, 248, 75); border-radius: 8px; "
            "padding: 5px 8px; font-size: 11px; font-family: 'Microsoft YaHei UI', 'Consolas';"
        )
        self.checklist_lbl.hide()
        layout.addWidget(self.checklist_lbl)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(140)
        layout.addWidget(self.log_box, 1)

        outer.addWidget(card)

    def _position_bottom_left(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        avail = screen.availableGeometry()
        x = avail.x() + 14
        y = avail.y() + avail.height() - self.height() - 14
        self.move(x, y)

    def hide_by_user(self) -> None:
        self._user_hidden = True
        self.hide()
        self.closed_by_user.emit()

    def show_by_user(self) -> None:
        self._user_hidden = False
        self.show()
        self.raise_()

    def toggle_by_user(self) -> bool:
        if self.isVisible():
            self.hide_by_user()
            return False
        self.show_by_user()
        return True

    def start_timer(self) -> None:
        self._task_start_ts = time.perf_counter()
        self._running = True
        if not self._user_hidden:
            self.show()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None

    def stop_timer(self) -> None:
        self._running = False

    def _tick_timer(self) -> None:
        if self._running and self._task_start_ts is not None:
            dt = time.perf_counter() - self._task_start_ts
            mins = int(dt // 60)
            secs = dt % 60.0
            self.timer_lbl.setText(f"⏱ {mins:02d}:{secs:04.1f}")

    def update_meta(self, window_info: str, cursor_xy: tuple[int, int]) -> None:
        short_w = window_info[:34] if window_info else "桌面"
        self.meta_lbl.setText(f"🪟 {short_w} | 🖱 ({cursor_xy[0]}, {cursor_xy[1]})")

    def set_checklist(self, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            self.checklist_lbl.hide()
            return
        self.checklist_lbl.setText(cleaned)
        self.checklist_lbl.show()
        self.show()

    def append_log(self, line: str) -> None:
        if self._task_start_ts is not None:
            dt = time.perf_counter() - self._task_start_ts
            prefix = f"[{dt:5.1f}s] "
        else:
            prefix = "[ 0.0s] "
        self.log_box.appendPlainText(prefix + line)
        sb = self.log_box.verticalScrollBar()
        sb.setValue(sb.maximum())
        self.show()


class SettingsDialog(QDialog):
    """Clean tabbed settings dialog for OpenCode Zen API, Hardware Profiles (Cloud/iGPU/NVIDIA), and Voice."""

    def __init__(
        self,
        cfg: AppConfig,
        hw: HardwareInfo,
        ping_fn: Callable[[AppConfig], tuple[bool, float, str]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.cfg = AppConfig.from_dict(cfg.to_dict())
        self.hw = hw
        self.ping_fn = ping_fn

        self.setWindowTitle("Skydive-DS 设置")
        self.setMinimumWidth(560)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        tabs = QTabWidget()

        # --- Tab 1: OpenCode / DeepSeek API ---
        api_tab = QWidget()
        api_form = QFormLayout(api_tab)

        self.provider_cb = QComboBox()
        for key, meta in PROVIDER_PRESETS.items():
            self.provider_cb.addItem(meta["label"], key)
        idx = self.provider_cb.findData(self.cfg.api.provider)
        if idx >= 0:
            self.provider_cb.setCurrentIndex(idx)
        self.provider_cb.currentIndexChanged.connect(self._on_provider_changed)
        api_form.addRow("API 提供商:", self.provider_cb)

        self.base_url_edit = QLineEdit(self.cfg.api.base_url)
        api_form.addRow("Base URL:", self.base_url_edit)

        key_row = QHBoxLayout()
        self.api_key_edit = QLineEdit(self.cfg.api.api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("填写 OpenCode Key（或留空读取环境变量 OPENCODE_API_KEY）")
        key_row.addWidget(self.api_key_edit, 1)

        import_btn = QPushButton("从本地 OpenCode 导入")
        import_btn.clicked.connect(self._import_local_key)
        key_row.addWidget(import_btn)
        api_form.addRow("API Key:", key_row)

        self.model_cb = QComboBox()
        self.model_cb.setEditable(True)
        self._populate_models(self.cfg.api.provider)
        self.model_cb.setCurrentText(self.cfg.api.model)
        api_form.addRow("主力模型:", self.model_cb)

        self.fallback_edit = QLineEdit(self.cfg.api.fallback_model)
        api_form.addRow("降级备用模型:", self.fallback_edit)

        self.reasoning_cb = QComboBox()
        self.reasoning_cb.addItems(["none", "low", "medium", "high"])
        self.reasoning_cb.setCurrentText(self.cfg.api.reasoning_effort)
        api_form.addRow("默认思考深度 (越低越快):", self.reasoning_cb)

        test_row = QHBoxLayout()
        self.test_btn = QPushButton("测试连接 & 测速 (TTFT)")
        self.test_btn.clicked.connect(self._on_test_api)
        self.test_result_lbl = QLabel("")
        test_row.addWidget(self.test_btn)
        test_row.addWidget(self.test_result_lbl, 1)
        api_form.addRow("连通性测速:", test_row)

        tabs.addTab(api_tab, "OpenCode / 模型")

        # --- Tab 2: Hardware Multi-Profile & Speed ---
        hw_tab = QWidget()
        hw_form = QFormLayout(hw_tab)

        gpu_str = ", ".join(self.hw.gpu_names) if self.hw.gpu_names else "未检测到独立显卡"
        hw_info = QLabel(
            f"本机 GPU: {gpu_str}\n"
            f"本地 Whisper: {'已安装' if self.hw.has_faster_whisper else '未安装'} | "
            f"本地 OCR: {'已安装' if self.hw.has_rapidocr else '未安装'}"
        )
        hw_info.setWordWrap(True)
        hw_form.addRow("硬件探测:", hw_info)

        self.profile_cb = QComboBox()
        self.profile_cb.addItem("自动选择 (推荐 · 云端优先)", "auto")
        for k, preset in PROFILE_PRESETS.items():
            self.profile_cb.addItem(preset.label, k)
        pidx = self.profile_cb.findData(self.cfg.hardware.profile)
        if pidx >= 0:
            self.profile_cb.setCurrentIndex(pidx)
        hw_form.addRow("运行档位:", self.profile_cb)

        self.prefer_cloud_chk = QCheckBox("云端优先（推理/视觉全走云端高速通道，本机零负担）")
        self.prefer_cloud_chk.setChecked(self.cfg.hardware.prefer_cloud)
        hw_form.addRow("", self.prefer_cloud_chk)

        self.roi_chk = QCheckBox("仅截取当前活动窗口（ROI 加速，适合单软件操作）")
        self.roi_chk.setChecked(self.cfg.capture.active_window_roi)
        hw_form.addRow("抓屏优化:", self.roi_chk)

        self.uia_chk = QCheckBox("启用 Windows UIA 毫秒控件速点")
        self.uia_chk.setChecked(self.cfg.execution.enable_uia_fastpath)
        hw_form.addRow("", self.uia_chk)

        self.cache_chk = QCheckBox("启用本地技能指纹缓存（重复操作 0ms 瞬发）")
        self.cache_chk.setChecked(self.cfg.execution.enable_skill_cache)
        hw_form.addRow("", self.cache_chk)

        self.bezier_chk = QCheckBox("启用 Skydive 平滑光标滑行动画")
        self.bezier_chk.setChecked(self.cfg.execution.bezier_cursor)
        hw_form.addRow("", self.bezier_chk)

        self.model_shortcuts_chk = QCheckBox("允许模型优先使用 Windows 快捷键（极速连招；关闭则偏纯鼠标直观点击）")
        self.model_shortcuts_chk.setChecked(self.cfg.execution.allow_model_shortcuts)
        hw_form.addRow("", self.model_shortcuts_chk)

        self.max_w_spin = QSpinBox()
        self.max_w_spin.setRange(800, 1920)
        self.max_w_spin.setSingleStep(128)
        self.max_w_spin.setValue(self.cfg.capture.max_width)
        hw_form.addRow("截屏最大宽度 (px):", self.max_w_spin)

        tabs.addTab(hw_tab, "多硬件档位 / 提速")

        # --- Tab 3: Voice & Barge-in ---
        voice_tab = QWidget()
        voice_form = QFormLayout(voice_tab)

        self.barge_in_chk = QCheckBox("启用实时语音插话打断（说话瞬间暂停当前动作与播报）")
        self.barge_in_chk.setChecked(self.cfg.voice.barge_in)
        voice_form.addRow("", self.barge_in_chk)

        self.bystander_filter_chk = QCheckBox("启用 AI 旁人聊天过滤（自动忽略周围人说话和闲聊，只提取给电脑的指令）")
        self.bystander_filter_chk.setChecked(self.cfg.voice.filter_bystander_speech)
        voice_form.addRow("", self.bystander_filter_chk)

        self.wake_word_chk = QCheckBox("启用严格唤醒词模式（多人嘈杂环境开启，需喊唤醒词才触发）")
        self.wake_word_chk.setChecked(self.cfg.voice.wake_word_enabled)
        voice_form.addRow("", self.wake_word_chk)

        self.wake_words_edit = QLineEdit(self.cfg.voice.wake_words)
        self.wake_words_edit.setPlaceholderText("小飞,助手,电脑,skydive")
        voice_form.addRow("唤醒词 (逗号分隔):", self.wake_words_edit)

        self.stt_mode_cb = QComboBox()
        self.stt_mode_cb.addItems(["auto", "cloud", "local_whisper", "off"])
        self.stt_mode_cb.setCurrentText(self.cfg.voice.stt_mode)
        voice_form.addRow("语音识别 (STT) 模式:", self.stt_mode_cb)

        self.cloud_stt_url = QLineEdit(self.cfg.voice.cloud_stt_url)
        self.cloud_stt_url.setPlaceholderText("可选：OpenAI 兼容 /v1/audio/transcriptions 地址")
        voice_form.addRow("云端 STT URL:", self.cloud_stt_url)

        self.cloud_stt_key = QLineEdit(self.cfg.voice.cloud_stt_api_key)
        self.cloud_stt_key.setEchoMode(QLineEdit.EchoMode.Password)
        voice_form.addRow("云端 STT Key:", self.cloud_stt_key)

        self.whisper_size_cb = QComboBox()
        self.whisper_size_cb.addItems(["tiny", "base", "small", "medium"])
        self.whisper_size_cb.setCurrentText(self.cfg.voice.local_whisper_model)
        voice_form.addRow("本地 Whisper 规格:", self.whisper_size_cb)

        self.tts_mode_cb = QComboBox()
        self.tts_mode_cb.addItems(["edge", "sapi", "off"])
        self.tts_mode_cb.setCurrentText(self.cfg.voice.tts_mode)
        voice_form.addRow("语音播报 (TTS):", self.tts_mode_cb)

        self.cues_chk = QCheckBox("播放极低延迟交互微音效（<15ms 听觉反馈）")
        self.cues_chk.setChecked(self.cfg.voice.play_ui_cues)
        voice_form.addRow("", self.cues_chk)

        tabs.addTab(voice_tab, "语音 / 打断")

        # Tab 4: Global Hotkeys (Skydive-style Windows Shortcuts)
        hk_tab = QWidget()
        hk_form = QFormLayout(hk_tab)
        hk_form.setSpacing(10)

        self.hotkey_edit = QLineEdit(self.cfg.ui.hotkey)
        self.hotkey_edit.setPlaceholderText("Alt+Space")
        hk_form.addRow("呼出 / 隐藏 / 运行中暂停:", self.hotkey_edit)

        self.mic_hotkey_edit = QLineEdit(self.cfg.ui.mic_hotkey)
        self.mic_hotkey_edit.setPlaceholderText("Ctrl+Shift+Space")
        hk_form.addRow("开关实时语音监听:", self.mic_hotkey_edit)

        self.resume_hotkey_edit = QLineEdit(self.cfg.ui.resume_hotkey)
        self.resume_hotkey_edit.setPlaceholderText("Ctrl+Alt+R")
        hk_form.addRow("人工接管后「▶ 继续」:", self.resume_hotkey_edit)

        self.new_hotkey_edit = QLineEdit(self.cfg.ui.new_task_hotkey)
        self.new_hotkey_edit.setPlaceholderText("Ctrl+Alt+N")
        hk_form.addRow("清空重置「+ 新任务」:", self.new_hotkey_edit)

        self.hud_hotkey_edit = QLineEdit(self.cfg.ui.hud_hotkey)
        self.hud_hotkey_edit.setPlaceholderText("Ctrl+Alt+H")
        hk_form.addRow("显示 / 隐藏左下 HUD:", self.hud_hotkey_edit)

        hk_note = QLabel("固定安全急停：0.9 秒内连按两下 Esc，或直接移动物理鼠标即可秒级接管。")
        hk_note.setWordWrap(True)
        hk_note.setStyleSheet("color: #64748B; font-size: 11px;")
        hk_form.addRow("", hk_note)

        tabs.addTab(hk_tab, "全局快捷键")

        root.addWidget(tabs)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _populate_models(self, provider: str) -> None:
        self.model_cb.clear()
        preset = PROVIDER_PRESETS.get(provider, PROVIDER_PRESETS["opencode_zen"])
        self.model_cb.addItems(preset["models"])

    def _on_provider_changed(self) -> None:
        provider = self.provider_cb.currentData()
        preset = PROVIDER_PRESETS.get(provider, {})
        if preset.get("base_url"):
            self.base_url_edit.setText(preset["base_url"])
        self._populate_models(provider)

    def _import_local_key(self) -> None:
        key, source = try_import_opencode_key()
        if key:
            self.api_key_edit.setText(key)
            QMessageBox.information(
                self, "导入成功", f"已从本地 OpenCode 配置导入 API Key:\n{source}"
            )
        else:
            QMessageBox.warning(
                self,
                "未找到 Key",
                "未在 ~/.local/share/opencode 或 ~/.config/opencode 中找到明文 API Key，请手动粘贴。",
            )

    def _collect_to_cfg(self) -> AppConfig:
        self.cfg.api.provider = self.provider_cb.currentData()
        self.cfg.api.base_url = self.base_url_edit.text().strip()
        self.cfg.api.api_key = self.api_key_edit.text().strip()
        self.cfg.api.model = self.model_cb.currentText().strip()
        self.cfg.api.fallback_model = self.fallback_edit.text().strip()
        self.cfg.api.reasoning_effort = self.reasoning_cb.currentText().strip()

        self.cfg.hardware.profile = self.profile_cb.currentData()
        self.cfg.hardware.prefer_cloud = self.prefer_cloud_chk.isChecked()
        self.cfg.capture.active_window_roi = self.roi_chk.isChecked()
        self.cfg.capture.max_width = self.max_w_spin.value()
        self.cfg.execution.enable_uia_fastpath = self.uia_chk.isChecked()
        self.cfg.execution.enable_skill_cache = self.cache_chk.isChecked()
        self.cfg.execution.bezier_cursor = self.bezier_chk.isChecked()
        self.cfg.execution.allow_model_shortcuts = self.model_shortcuts_chk.isChecked()

        self.cfg.voice.barge_in = self.barge_in_chk.isChecked()
        self.cfg.voice.filter_bystander_speech = self.bystander_filter_chk.isChecked()
        self.cfg.voice.wake_word_enabled = self.wake_word_chk.isChecked()
        self.cfg.voice.wake_words = self.wake_words_edit.text().strip() or "小飞,助手,电脑,skydive"
        self.cfg.voice.stt_mode = self.stt_mode_cb.currentText()
        self.cfg.voice.cloud_stt_url = self.cloud_stt_url.text().strip()
        self.cfg.voice.cloud_stt_api_key = self.cloud_stt_key.text().strip()
        self.cfg.voice.local_whisper_model = self.whisper_size_cb.currentText()
        self.cfg.voice.tts_mode = self.tts_mode_cb.currentText()
        self.cfg.voice.play_ui_cues = self.cues_chk.isChecked()
        self.cfg.ui.hotkey = self.hotkey_edit.text().strip() or "Alt+Space"
        self.cfg.ui.mic_hotkey = self.mic_hotkey_edit.text().strip() or "Ctrl+Shift+Space"
        self.cfg.ui.resume_hotkey = self.resume_hotkey_edit.text().strip() or "Ctrl+Alt+R"
        self.cfg.ui.new_task_hotkey = self.new_hotkey_edit.text().strip() or "Ctrl+Alt+N"
        self.cfg.ui.hud_hotkey = self.hud_hotkey_edit.text().strip() or "Ctrl+Alt+H"
        return self.cfg

    def _on_test_api(self) -> None:
        tmp_cfg = self._collect_to_cfg()
        self.test_result_lbl.setText("测速中…")
        ok, ms, msg = self.ping_fn(tmp_cfg)
        if ok:
            self.test_result_lbl.setStyleSheet("color: #16A34A; font-weight: 600;")
            self.test_result_lbl.setText(f"✓ {msg} · 首字 {ms:.0f} ms")
        else:
            self.test_result_lbl.setStyleSheet("color: #DC2626;")
            self.test_result_lbl.setText(f"✗ {msg}")

    def _on_accept(self) -> None:
        self._collect_to_cfg()
        self.accept()
