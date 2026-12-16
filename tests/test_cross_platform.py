"""Unit tests for cross-platform guards and helpers in skydive_ds."""

from __future__ import annotations

import sys

import pytest

from skydive_ds import capture, config, dsl, executor, hotkeys, uia
from skydive_ds.capture import FrameRect, ScreenCapturer
from skydive_ds.config import CaptureConfig


class _WindllGuard:
    """Fail loudly if any tested code path touches ctypes.windll on non-Windows."""

    def __init__(self) -> None:
        self.touched = False

    def __getattr__(self, name: str):
        self.touched = True
        raise AssertionError(f"ctypes.windll.{name} must not be accessed on non-Windows")


def _patch_home(monkeypatch: pytest.MonkeyPatch, home_dir):
    monkeypatch.setattr(config.Path, "home", classmethod(lambda cls: home_dir))


def test_resolve_app_dir_macos_frozen(tmp_path, monkeypatch):
    exe_dir = tmp_path / "Skydive-DS.app" / "Contents" / "MacOS"
    exe_dir.mkdir(parents=True)
    home_dir = tmp_path / "home"
    home_dir.mkdir()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "Skydive-DS"))
    monkeypatch.setattr(sys, "platform", "darwin")
    _patch_home(monkeypatch, home_dir)

    expected = home_dir / "Library" / "Application Support" / "Skydive-DS"
    result = config._resolve_app_dir()

    assert result == expected
    assert result.is_dir()


def test_resolve_app_dir_linux_xdg_frozen(tmp_path, monkeypatch):
    exe_dir = tmp_path / "skydive-ds"
    exe_dir.mkdir()
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    xdg_dir = tmp_path / "xdg-config"

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "skydive-ds"))
    monkeypatch.setattr(sys, "platform", "linux")
    _patch_home(monkeypatch, home_dir)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_dir))

    expected = xdg_dir / "skydive-ds"
    result = config._resolve_app_dir()

    assert result == expected
    assert result.is_dir()


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_resolve_app_dir_portable_flag_override(tmp_path, monkeypatch, platform):
    exe_dir = tmp_path / "portable"
    exe_dir.mkdir()
    (exe_dir / "portable.flag").write_text("", encoding="utf-8")
    home_dir = tmp_path / "home"
    home_dir.mkdir()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "Skydive-DS"))
    monkeypatch.setattr(sys, "platform", platform)
    _patch_home(monkeypatch, home_dir)

    assert config._resolve_app_dir() == exe_dir.resolve()


@pytest.mark.parametrize(
    ("platform", "spec", "expected"),
    [
        ("darwin", "Alt+Space", "Option+Space"),
        ("darwin", "Cmd+Shift+Space", "Cmd+Shift+Space"),
        ("linux", "Alt+Space", "Alt+Space"),
        ("linux", "Cmd+Shift+Space", "Super+Shift+Space"),
    ],
)
def test_format_hotkey_label_cross_platform(monkeypatch, platform, spec, expected):
    monkeypatch.setattr(hotkeys.sys, "platform", platform)
    assert hotkeys.format_hotkey_label(spec) == expected


@pytest.mark.parametrize("allow_model_shortcuts", [True, False])
def test_build_system_prompt_platform_guidance(monkeypatch, allow_model_shortcuts):
    monkeypatch.setattr(dsl.sys, "platform", "win32")
    win_prompt = dsl.build_system_prompt(allow_model_shortcuts=allow_model_shortcuts)
    assert "当前运行系统" not in win_prompt
    assert "macOS 快捷键" not in win_prompt
    assert "Linux 桌面环境" not in win_prompt

    monkeypatch.setattr(dsl.sys, "platform", "darwin")
    mac_prompt = dsl.build_system_prompt(allow_model_shortcuts=allow_model_shortcuts)
    assert mac_prompt.startswith(win_prompt)
    assert "【当前运行系统：macOS（实验性）】" in mac_prompt
    assert "cmd+l" in mac_prompt
    assert "Spotlight" in mac_prompt

    monkeypatch.setattr(dsl.sys, "platform", "linux")
    linux_prompt = dsl.build_system_prompt(allow_model_shortcuts=allow_model_shortcuts)
    assert linux_prompt.startswith(win_prompt)
    assert "【当前运行系统：Linux（实验性）】" in linux_prompt
    assert "标准 `ctrl+...`" in linux_prompt
    assert linux_prompt != mac_prompt


def test_resolve_pynput_key_mappings():
    from pynput.keyboard import Key

    assert executor._resolve_pynput_key("cmd") is Key.cmd
    assert executor._resolve_pynput_key("ctrl") is Key.ctrl
    assert executor._resolve_pynput_key("enter") is Key.enter
    assert executor._resolve_pynput_key("f12") is Key.f12
    assert executor._resolve_pynput_key("a") == "a"
    assert executor._resolve_pynput_key("A") == "a"
    assert executor._resolve_pynput_key("not-a-real-key") is None


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_capture_helpers_noop_without_touching_windll(monkeypatch, platform):
    monkeypatch.setattr(capture.sys, "platform", platform)
    guard = _WindllGuard()
    monkeypatch.setattr(capture.ctypes, "windll", guard, raising=False)

    assert capture.enable_dpi_awareness() is None
    assert capture.get_foreground_window_rect() is None
    assert guard.touched is False

    capturer = ScreenCapturer(CaptureConfig())
    assert capturer._ensure_dxgi() is None
    assert capturer._dxgi_disabled is True
    assert guard.touched is False


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_uia_inspect_taskbar_noop_without_touching_windll(monkeypatch, platform):
    monkeypatch.setattr(uia.sys, "platform", platform)
    guard = _WindllGuard()
    monkeypatch.setattr(uia.ctypes, "windll", guard, raising=False)

    inspector = uia.WindowsUiaInspector()
    assert inspector.inspect_taskbar(FrameRect(0, 0, 1280, 800)) == ()
    assert guard.touched is False


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_overlay_exclude_window_from_capture_noop_without_touching_windll(monkeypatch, platform):
    from skydive_ds import overlay

    monkeypatch.setattr(overlay.sys, "platform", platform)
    guard = _WindllGuard()
    monkeypatch.setattr(overlay.ctypes, "windll", guard, raising=False)

    class _FakeWidget:
        def winId(self):  # noqa: N802
            raise AssertionError("winId must not be called on non-Windows")

    assert overlay.exclude_window_from_capture(_FakeWidget()) is None
    assert guard.touched is False
