"""Skydive-DS application entrypoint: DPI setup, PyQt6 overlay + bottom-left live HUD + capsule + tray + global hotkey."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .capture import enable_dpi_awareness
from .config import APP_DIR, AppConfig, resolve_resource_path


def _ensure_local_temp_env() -> None:
    """Ensure TEMP/TMP points to a writable directory inside the project if system temp is restricted."""
    local_tmp = APP_DIR / ".tmp"
    local_tmp.mkdir(parents=True, exist_ok=True)
    for var in ("TEMP", "TMP"):
        cur = os.environ.get(var, "")
        if not cur or not os.path.isdir(cur):
            os.environ[var] = str(local_tmp)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Skydive-DS Windows AI Desktop Copilot")
    p.add_argument("--task", type=str, default="", help="Auto-run a task on startup")
    p.add_argument("--task-file", type=str, default="", help="Read UTF-8 task prompt from file")
    p.add_argument("--report", type=str, default="", help="Write JSON timing report to this path")
    p.add_argument("--auto-exit", action="store_true", help="Exit automatically 2s after --task finishes")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    _ensure_local_temp_env()
    enable_dpi_awareness()
    args = _parse_args(sys.argv[1:] if argv is None else argv)

    from PyQt6.QtCore import QObject, QTimer, pyqtSignal
    from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
    from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

    from .agent import SkydiveOrchestrator
    from .hotkeys import GlobalHotkeyManager, format_hotkey_label
    from .overlay import (
        SettingsDialog,
        SkydiveCapsuleWindow,
        SkydiveLogHudWindow,
        SkydiveOverlayWindow,
    )

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Skydive-DS")

    icon_path = resolve_resource_path(
        "assets/skydive.ico" if sys.platform == "win32" else "assets/skydive.png"
    )
    if not icon_path.exists():
        icon_path = resolve_resource_path("assets/skydive.ico")
    if icon_path.exists():
        app_icon = QIcon(str(icon_path))
        app.setWindowIcon(app_icon)
    else:
        pix = QPixmap(32, 32)
        pix.fill(QColor(0, 0, 0, 0))
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(QColor("#0EA5E9"))
        p.setPen(QColor("#E0F2FE"))
        p.drawEllipse(3, 3, 26, 26)
        p.end()
        app_icon = QIcon(pix)

    cfg = AppConfig.load()
    report_path = Path(args.report) if args.report else None
    orchestrator = SkydiveOrchestrator(cfg, report_path=report_path)

    overlay = SkydiveOverlayWindow(accent_hex=cfg.ui.overlay_accent)
    hud = SkydiveLogHudWindow()
    capsule = SkydiveCapsuleWindow()
    capsule.set_profile_text(orchestrator.short_profile_badge())
    capsule.set_model_shortcuts_state(cfg.execution.allow_model_shortcuts)

    if cfg.api.resolved_api_key():
        hk_toggle_lbl = format_hotkey_label(cfg.ui.hotkey)
        hk_mic_lbl = format_hotkey_label(cfg.ui.mic_hotkey)
        capsule.set_subtitle(
            f"就绪 · {cfg.api.model} · {hk_toggle_lbl} 呼出/暂停 · {hk_mic_lbl} 语音 · 双击 Esc 急停"
        )
        hud.append_log(f"就绪 · {cfg.api.base_url} · 模型 {cfg.api.model}")

    # Wire UI <-> Orchestrator signals cleanly on Qt main thread
    capsule.submit_requested.connect(lambda text: orchestrator.submit_instruction(text, False))
    capsule.resume_requested.connect(orchestrator.resume_active_task)
    capsule.new_task_requested.connect(orchestrator.reset_context)
    capsule.stop_requested.connect(lambda: orchestrator.cancel_active("已手动急停"))
    capsule.mic_toggled.connect(orchestrator.toggle_mic)
    capsule.shortcuts_toggled.connect(orchestrator.toggle_model_shortcuts)

    def on_busy_changed(busy: bool) -> None:
        capsule.set_busy(busy)
        overlay.set_active(busy and orchestrator.cfg.ui.show_overlay)
        if busy:
            hud.start_timer()
        else:
            hud.stop_timer()

    orchestrator.sig_busy_changed.connect(on_busy_changed)
    orchestrator.sig_can_resume.connect(capsule.set_can_resume)
    orchestrator.sig_subtitle.connect(capsule.set_subtitle)
    orchestrator.sig_latency.connect(capsule.set_latency_text)
    orchestrator.sig_profile_label.connect(capsule.set_profile_text)
    orchestrator.sig_click_effect.connect(overlay.add_click_ripple)
    orchestrator.sig_highlight_effect.connect(overlay.add_highlight)
    orchestrator.sig_drag_effect.connect(overlay.add_drag_trail)
    orchestrator.sig_cursor_point.connect(overlay.add_cursor_point)
    orchestrator.sig_cursor_label.connect(overlay.set_cursor_label)
    orchestrator.sig_app_banner.connect(overlay.show_app_banner)
    orchestrator.sig_hud_log.connect(hud.append_log)
    orchestrator.sig_hud_checklist.connect(hud.set_checklist)
    orchestrator.sig_hud_meta.connect(lambda win, x, y: hud.update_meta(win, (x, y)))
    orchestrator.sig_mic_level.connect(capsule.update_mic_level)
    orchestrator.sig_mic_state.connect(lambda on: capsule.set_mic_state(on, 0.0))
    orchestrator.sig_model_shortcuts_changed.connect(capsule.set_model_shortcuts_state)

    def open_settings() -> None:
        dlg = SettingsDialog(
            orchestrator.cfg,
            orchestrator.hw,
            ping_fn=orchestrator.ping_config,
            parent=capsule,
        )
        if dlg.exec():
            orchestrator.reload_config(dlg.cfg)
            overlay.set_accent(dlg.cfg.ui.overlay_accent)
            register_all_hotkeys(dlg.cfg)
            capsule.set_subtitle(
                f"设置已保存 · 模型 {dlg.cfg.api.model} · 档位 {orchestrator.short_profile_badge()}"
            )

    capsule.settings_requested.connect(open_settings)

    # Native Win32 Global Hotkey Manager (Skydive-style shortcuts, swallows Alt+Space cleanly)
    class HotkeyBridge(QObject):
        toggle_capsule = pyqtSignal()
        toggle_mic = pyqtSignal()
        resume_task = pyqtSignal()
        new_task = pyqtSignal()
        toggle_hud = pyqtSignal()

    hotkey_bridge = HotkeyBridge()

    def _on_hotkey_toggle_capsule() -> None:
        # Match OpenAI Skydive: pressing primary shortcut while running immediately pauses & focuses input!
        if orchestrator._busy:
            orchestrator.cancel_active("快捷键暂停，请输入新指令或说「继续」")
            capsule.show()
            capsule.raise_()
            capsule.activateWindow()
            capsule.input_edit.setFocus()
        else:
            capsule.toggle_and_focus()

    def _on_hotkey_new_task() -> None:
        orchestrator.reset_context()
        capsule.show()
        capsule.raise_()
        capsule.activateWindow()
        capsule.input_edit.setFocus()

    def _on_hotkey_toggle_hud() -> None:
        visible = hud.toggle_by_user()
        orchestrator.cfg.ui.show_latency_hud = visible
        orchestrator.cfg.save()

    def _on_hud_closed_by_user() -> None:
        orchestrator.cfg.ui.show_latency_hud = False
        orchestrator.cfg.save()

    capsule.hud_toggled.connect(_on_hotkey_toggle_hud)
    hud.closed_by_user.connect(_on_hud_closed_by_user)

    hotkey_bridge.toggle_capsule.connect(_on_hotkey_toggle_capsule)
    hotkey_bridge.toggle_mic.connect(orchestrator.toggle_mic)
    hotkey_bridge.resume_task.connect(orchestrator.resume_active_task)
    hotkey_bridge.new_task.connect(_on_hotkey_new_task)
    hotkey_bridge.toggle_hud.connect(_on_hotkey_toggle_hud)

    hotkey_mgr = GlobalHotkeyManager()

    def register_all_hotkeys(active_cfg: AppConfig) -> None:
        hotkey_mgr.start(
            {
                "toggle": (active_cfg.ui.hotkey, hotkey_bridge.toggle_capsule.emit),
                "mic": (active_cfg.ui.mic_hotkey, hotkey_bridge.toggle_mic.emit),
                "resume": (active_cfg.ui.resume_hotkey, hotkey_bridge.resume_task.emit),
                "new_task": (active_cfg.ui.new_task_hotkey, hotkey_bridge.new_task.emit),
                "hud": (active_cfg.ui.hud_hotkey, hotkey_bridge.toggle_hud.emit),
            }
        )
        registered = hotkey_mgr.registered_native + hotkey_mgr.registered_fallback
        if registered:
            hud.append_log("⌨ 全局快捷键已就绪: " + " | ".join(registered))

    register_all_hotkeys(cfg)

    # System tray icon
    tray = QSystemTrayIcon(app_icon, app)
    tray.setToolTip("Skydive-DS · Windows 实时 AI 桌面副驾驶")
    menu = QMenu()

    act_toggle = QAction(f"显示 / 隐藏 / 暂停 ({format_hotkey_label(cfg.ui.hotkey)})", menu)
    act_toggle.triggered.connect(_on_hotkey_toggle_capsule)
    menu.addAction(act_toggle)

    act_mic = QAction(f"开关语音实时监听 ({format_hotkey_label(cfg.ui.mic_hotkey)})", menu)
    act_mic.triggered.connect(orchestrator.toggle_mic)
    menu.addAction(act_mic)

    act_resume = QAction(f"继续当前任务 ({format_hotkey_label(cfg.ui.resume_hotkey)})", menu)
    act_resume.triggered.connect(orchestrator.resume_active_task)
    menu.addAction(act_resume)

    act_new = QAction(f"新建空白任务 ({format_hotkey_label(cfg.ui.new_task_hotkey)})", menu)
    act_new.triggered.connect(_on_hotkey_new_task)
    menu.addAction(act_new)

    act_hud = QAction(f"显示 / 隐藏左下 HUD ({format_hotkey_label(cfg.ui.hud_hotkey)})", menu)
    act_hud.triggered.connect(_on_hotkey_toggle_hud)
    menu.addAction(act_hud)

    act_settings = QAction("设置 (API Key / 快捷键 / 硬件档位)", menu)
    act_settings.triggered.connect(open_settings)
    menu.addAction(act_settings)

    menu.addSeparator()

    def quit_app() -> None:
        hotkey_mgr.stop()
        orchestrator.shutdown()
        tray.hide()
        app.quit()

    act_quit = QAction("退出 Skydive-DS", menu)
    act_quit.triggered.connect(quit_app)
    menu.addAction(act_quit)
    capsule.quit_requested.connect(quit_app)

    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: capsule.toggle_and_focus()
        if reason == QSystemTrayIcon.ActivationReason.Trigger
        else None
    )
    tray.show()

    initial_task = args.task.strip()
    if not initial_task and args.task_file:
        tf = Path(args.task_file)
        if tf.exists():
            initial_task = tf.read_text(encoding="utf-8").strip()

    if cfg.ui.show_latency_hud:
        hud.show()
    else:
        hud._user_hidden = True
    capsule.show()
    if initial_task:
        # Don't steal foreground focus when auto-running a task so Edge/Chrome/Notepad can foreground cleanly
        QTimer.singleShot(
            600, lambda: orchestrator.submit_instruction(initial_task, False, force_new=True)
        )
    else:
        hud.set_checklist("")
        capsule.set_can_resume(False)
        capsule.raise_()
        capsule.activateWindow()
        capsule.input_edit.setFocus()

    if args.auto_exit:
        orchestrator.sig_task_finished.connect(lambda _rep: QTimer.singleShot(2200, quit_app))

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
