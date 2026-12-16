"""Low-latency Windows SendInput executor, smooth Bezier cursor, clipboard CJK input, and human-takeover guard."""

from __future__ import annotations

import atexit
import ctypes
import math
import os
import shlex
import shutil
import subprocess
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Optional

from .config import ExecutionConfig

# Win32 SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

_EXTENDED_VKS = {
    0x21,  # pageup
    0x22,  # pagedown
    0x23,  # end
    0x24,  # home
    0x25,  # left
    0x26,  # up
    0x27,  # right
    0x28,  # down
    0x2C,  # printscreen
    0x2D,  # insert
    0x2E,  # delete
    0x5B,  # lwin
    0x5C,  # rwin
    0xA3,  # rctrl
    0xA5,  # ralt
}

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "del": 0x2E,
    "delete": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "cmd": 0x5B,
    "super": 0x5B,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
    "plus": 0xBB,
    "equal": 0xBB,
    "minus": 0xBD,
    "comma": 0xBC,
    "period": 0xBE,
    "slash": 0xBF,
    "semicolon": 0xBA,
    "apps": 0x5D,
    "menu": 0x5D,
}

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [("type", wintypes.DWORD), ("_u", _INPUT_UNION)]


def get_cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def can_control_desktop_input() -> bool:
    """Quick non-intrusive check whether SetCursorPos succeeds on the current desktop."""
    try:
        user32 = ctypes.windll.user32
        x0, y0 = get_cursor_pos()
        return bool(user32.SetCursorPos(x0, y0))
    except Exception:
        return True


def _send_inputs(inputs: list[INPUT]) -> None:
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _phys_to_abs(px: int, py: int) -> tuple[int, int]:
    user32 = ctypes.windll.user32
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    vh = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    ax = int(round(((px - vx) * 65535.0) / max(1, vw - 1)))
    ay = int(round(((py - vy) * 65535.0) / max(1, vh - 1)))
    return max(0, min(65535, ax)), max(0, min(65535, ay))


def get_clipboard_text(retries: int = 3, retry_delay_s: float = 0.018) -> str:
    """Safely read Unicode text from the Windows clipboard with brief retry on transient lock contention."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

    for attempt in range(max(1, retries)):
        try:
            if not user32.OpenClipboard(None):
                if attempt + 1 < retries:
                    time.sleep(retry_delay_s)
                continue
            try:
                h_data = user32.GetClipboardData(CF_UNICODETEXT)
                if not h_data:
                    return ""
                ptr = kernel32.GlobalLock(h_data)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(h_data)
            finally:
                user32.CloseClipboard()
        except Exception:
            if attempt + 1 < retries:
                time.sleep(retry_delay_s)
    return ""


def _get_clipboard_text() -> str:
    return get_clipboard_text()


def get_real_desktop_dir() -> Path:
    """Query Windows Shell for the actual Desktop path (handles OneDrive Desktop redirection cleanly)."""
    try:
        buf = ctypes.create_unicode_buffer(260)
        # CSIDL_DESKTOPDIRECTORY = 0x0010
        res = ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf)
        if res == 0 and buf.value:
            return Path(buf.value)
    except Exception:
        pass
    return Path.home() / "Desktop"


def _safe_desktop_path(filename: str) -> Path:
    """Resolve a safe file path inside the current user's real Windows Desktop folder."""
    desktop = get_real_desktop_dir()
    desktop.mkdir(parents=True, exist_ok=True)
    # Take only the basename so it never escapes Desktop
    clean_name = Path(filename.strip().strip('"').strip("'")).name
    if not clean_name:
        clean_name = "skydive_output.txt"
    return desktop / clean_name


def _configure_win32_window_apis() -> ctypes.WinDLL:
    u = ctypes.windll.user32
    u.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    u.AllowSetForegroundWindow.restype = wintypes.BOOL
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.ShowWindow.restype = wintypes.BOOL
    u.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    u.SetWindowPos.restype = wintypes.BOOL
    u.BringWindowToTop.argtypes = [wintypes.HWND]
    u.BringWindowToTop.restype = wintypes.BOOL
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.SetForegroundWindow.restype = wintypes.BOOL
    u.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    u.SwitchToThisWindow.restype = None
    u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    u.AttachThreadInput.restype = wintypes.BOOL
    return u


def _set_clipboard_text(text: str) -> bool:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p

    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        encoded = text.encode("utf-16-le") + b"\x00\x00"
        h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not h_mem:
            return False
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            return False
        ctypes.memmove(ptr, encoded, len(encoded))
        kernel32.GlobalUnlock(h_mem)
        user32.SetClipboardData(CF_UNICODETEXT, h_mem)
        return True
    finally:
        user32.CloseClipboard()


def _vk_to_scan(vk: int) -> int:
    try:
        return int(ctypes.windll.user32.MapVirtualKeyW(vk, 0)) & 0xFFFF
    except Exception:
        return 0


def release_all_modifiers() -> None:
    """Force-release Ctrl, Alt, Shift, and Win keys so no modifier can EVER remain stuck."""
    try:
        mod_vks = (0x10, 0xA0, 0xA1, 0x11, 0xA2, 0xA3, 0x12, 0xA4, 0xA5, 0x5B, 0x5C)
        inputs: list[INPUT] = []
        for vk in mod_vks:
            flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VKS else 0)
            inputs.append(
                INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, wScan=_vk_to_scan(vk), dwFlags=flags))
            )
        _send_inputs(inputs)
    except Exception:
        pass


atexit.register(release_all_modifiers)


def resolve_windows_app(target: str) -> tuple[str, str, list[str]]:
    """
    Resolve an app command (e.g. 'msedge', 'msedge https://...', 'chrome https://...', 'notepad foo.txt'),
    bare URL, or file path into (mode, resolved_path, extra_args).
    Fixes Windows where msedge.exe / chrome.exe are NOT in PATH and handles CLI args cleanly!
    """
    raw = target.strip()
    if not raw:
        return "shell", "", []

    # Direct URL or existing file path (including paths with spaces!)
    unquoted = raw.strip('"').strip("'")
    low_full = unquoted.lower()
    if low_full.startswith(("http://", "https://", "file://")) or Path(unquoted).exists():
        return "shell", unquoted, []

    # Split executable token + optional arguments (e.g. "msedge https://login.jupitered.com")
    try:
        tokens = shlex.split(raw, posix=False)
    except ValueError:
        tokens = raw.split()
    prog = tokens[0].strip('"').strip("'")
    extra_args = [t.strip('"').strip("'") for t in tokens[1:]]
    low = prog.lower()

    alias_map: dict[str, tuple[str, tuple[str, ...]]] = {
        "edge": (
            "msedge.exe",
            (
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            ),
        ),
        "msedge": (
            "msedge.exe",
            (
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            ),
        ),
        "msedge.exe": (
            "msedge.exe",
            (
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            ),
        ),
        "microsoft-edge": (
            "msedge.exe",
            (
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            ),
        ),
        "chrome": (
            "chrome.exe",
            (
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
            ),
        ),
        "chrome.exe": (
            "chrome.exe",
            (
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
            ),
        ),
        "notepad": ("notepad.exe", (r"C:\Windows\System32\notepad.exe",)),
        "记事本": ("notepad.exe", (r"C:\Windows\System32\notepad.exe",)),
        "word": (
            "WINWORD.EXE",
            (
                r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
                r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
            ),
        ),
        "winword": (
            "WINWORD.EXE",
            (
                r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
                r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
            ),
        ),
        "wps": (
            "wps.exe",
            (
                os.path.expandvars(r"%LOCALAPPDATA%\Kingsoft\WPS Office\ksolaunch.exe"),
            ),
        ),
    }

    exe_name = prog if low.endswith(".exe") else f"{prog}.exe"
    candidates: tuple[str, ...] = ()
    if low in alias_map:
        exe_name, candidates = alias_map[low]

    for cand in candidates:
        if cand and os.path.exists(cand):
            return "exe", cand, extra_args

    found = shutil.which(exe_name) or shutil.which(prog)
    if found:
        return "exe", found, extra_args

    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(
                hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
            ) as k:
                val, _ = winreg.QueryValueEx(k, None)
                if isinstance(val, str) and os.path.exists(val.strip('"')):
                    return "exe", val.strip('"'), extra_args
        except OSError:
            pass

    return "shell", unquoted, []


def _key_to_vk(key: str) -> Optional[int]:
    k = key.strip().lower()
    if k in VK_MAP:
        return VK_MAP[k]
    if len(k) == 1:
        ch = k.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch)
        vk = ctypes.windll.user32.VkKeyScanW(ord(k))
        if vk != -1:
            return vk & 0xFF
    return None


class TakeoverGuard:
    """
    Skydive-style human-in-the-loop safety guard:
    - Instantly yields control if physical mouse diverges from AI's expected position.
    - Instantly kills active session on Esc double-tap (or single Esc while AI is actively running).
    """

    def __init__(
        self,
        distance_px: int = 32,
        on_takeover: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.distance_px = distance_px
        self.on_takeover = on_takeover
        self._active = False
        self._ai_moving = False
        self._expected_pos: Optional[tuple[int, int]] = None
        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_esc_ts = 0.0
        self._esc_was_down = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="TakeoverGuard")
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()

    def arm(self) -> None:
        with self._lock:
            self._expected_pos = get_cursor_pos()
            self._active = True
            self._ai_moving = False

    def disarm(self) -> None:
        with self._lock:
            self._active = False
            self._ai_moving = False

    def begin_ai_move(self) -> None:
        with self._lock:
            self._ai_moving = True

    def end_ai_move(self, pos: tuple[int, int]) -> None:
        with self._lock:
            self._expected_pos = pos
            self._ai_moving = False

    def _trigger(self, reason: str) -> None:
        with self._lock:
            if not self._active:
                return
            self._active = False
            self._ai_moving = False
        if self.on_takeover:
            self.on_takeover(reason)

    def _loop(self) -> None:
        user32 = ctypes.windll.user32
        VK_ESCAPE = 0x1B
        while not self._stop_evt.is_set():
            time.sleep(0.016)  # ~60Hz, negligible CPU
            with self._lock:
                active = self._active
                ai_moving = self._ai_moving
                expected = self._expected_pos

            if not active:
                continue

            # 1) Check Escape key (double-tap Esc within 0.9s matches OpenAI Skydive emergency stop)
            esc_down = bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
            if esc_down and not self._esc_was_down:
                now = time.perf_counter()
                if now - self._last_esc_ts < 0.90:
                    self._trigger("双击 Esc 急停")
                    self._esc_was_down = True
                    continue
                self._last_esc_ts = now
            self._esc_was_down = esc_down

            # 2) Check physical mouse movement away from AI's cursor
            if not ai_moving and expected is not None:
                cx, cy = get_cursor_pos()
                dist = math.hypot(cx - expected[0], cy - expected[1])
                if dist >= self.distance_px:
                    self._trigger("检测到鼠标移动，已交还控制权")


class DesktopExecutor:
    """Executes mouse, keyboard, clipboard, and app actions with optional smooth Bezier cursor."""

    def __init__(
        self,
        cfg: ExecutionConfig,
        guard: TakeoverGuard,
        on_cursor_step: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        self.cfg = cfg
        self.guard = guard
        self.on_cursor_step = on_cursor_step

    def move_to(self, px: int, py: int, cancel_check=None) -> None:
        start_x, start_y = get_cursor_pos()
        dist = math.hypot(px - start_x, py - start_y)

        self.guard.begin_ai_move()
        try:
            if not self.cfg.bezier_cursor or dist < 18:
                ax, ay = _phys_to_abs(px, py)
                _send_inputs(
                    [
                        INPUT(
                            type=INPUT_MOUSE,
                            mi=MOUSEINPUT(
                                dx=ax,
                                dy=ay,
                                dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                            ),
                        )
                    ]
                )
                if self.on_cursor_step:
                    self.on_cursor_step(px, py)
                return

            duration = min(0.32, max(0.08, self.cfg.bezier_duration_ms / 1000.0))
            steps = max(8, int(duration * 60))
            # Subtle organic arc control point
            mid_x = (start_x + px) / 2.0
            mid_y = (start_y + py) / 2.0
            offset = min(42.0, dist * 0.09)
            ctrl_x = mid_x + offset * 0.4
            ctrl_y = mid_y - offset * 0.6

            if self.on_cursor_step:
                self.on_cursor_step(start_x, start_y)

            user32 = ctypes.windll.user32
            for i in range(1, steps + 1):
                if cancel_check and cancel_check():
                    break
                t = i / steps
                # Ease-out cubic
                u = 1.0 - (1.0 - t) ** 3
                bx = int(round((1 - u) ** 2 * start_x + 2 * (1 - u) * u * ctrl_x + u**2 * px))
                by = int(round((1 - u) ** 2 * start_y + 2 * (1 - u) * u * ctrl_y + u**2 * py))
                # Use direct SetCursorPos on every Bezier frame (immune to virtual-display scaling drift)
                user32.SetCursorPos(bx, by)
                if self.on_cursor_step:
                    self.on_cursor_step(bx, by)
                time.sleep(duration / steps)
            # Final exact physical pixel snap so virtual displays / 3K DPI scaling never drift even 1px
            ctypes.windll.user32.SetCursorPos(px, py)
            if self.on_cursor_step:
                self.on_cursor_step(px, py)
        finally:
            self.guard.end_ai_move(get_cursor_pos())

    def click(self, px: int, py: int, button: str = "left", clicks: int = 1, cancel_check=None) -> None:
        self.move_to(px, py, cancel_check=cancel_check)
        if cancel_check and cancel_check():
            return
        down_flag, up_flag = {
            "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        }.get(button, (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))

        # Hover settle + separate DOWN -> 28ms hold -> UP so Windows 11 taskbar & Chrome register clicks snappily
        self.guard.begin_ai_move()
        try:
            ctypes.windll.user32.SetCursorPos(px, py)
            time.sleep(0.018)
            for i in range(clicks):
                _send_inputs([INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=down_flag))])
                time.sleep(0.028)
                _send_inputs([INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=up_flag))])
                if i + 1 < clicks:
                    time.sleep(0.048)
            time.sleep(0.015)
        finally:
            self.guard.end_ai_move(get_cursor_pos())

    def drag(self, x1: int, y1: int, x2: int, y2: int, cancel_check=None) -> None:
        self.move_to(x1, y1, cancel_check=cancel_check)
        if cancel_check and cancel_check():
            return
        _send_inputs([INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=MOUSEEVENTF_LEFTDOWN))])
        time.sleep(0.04)
        self.move_to(x2, y2, cancel_check=cancel_check)
        _send_inputs([INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=MOUSEEVENTF_LEFTUP))])

    def scroll(
        self, dx: int, dy: int, px: Optional[int] = None, py: Optional[int] = None, cancel_check=None
    ) -> None:
        """Smooth incremental Windows wheel scrolling (120 units/notch) so Chrome/Edge/PDFs scroll reliably."""
        if px is not None and py is not None:
            self.move_to(px, py, cancel_check=cancel_check)
        if dy == 0 or (cancel_check and cancel_check()):
            return

        self.guard.begin_ai_move()
        try:
            # Break large deltas into smooth 120-unit notches (~1 notch per 22ms)
            sign = 1 if dy > 0 else -1
            remaining = abs(int(dy))
            notch = 120
            while remaining > 0:
                if cancel_check and cancel_check():
                    break
                step_val = min(notch, remaining) * sign
                remaining -= abs(step_val)
                _send_inputs(
                    [
                        INPUT(
                            type=INPUT_MOUSE,
                            mi=MOUSEINPUT(
                                mouseData=ctypes.c_uint32(step_val).value,
                                dwFlags=MOUSEEVENTF_WHEEL,
                            ),
                        )
                    ]
                )
                time.sleep(0.014)
        finally:
            self.guard.end_ai_move(get_cursor_pos())

    def hotkey(self, combo: str) -> None:
        raw = combo.strip()
        if not raw:
            return
        sep = "+" if "+" in raw else "-"
        parts = [p.strip() for p in raw.split(sep) if p.strip()]
        vks = [vk for p in parts if (vk := _key_to_vk(p)) is not None]
        if not vks:
            return
        # Always include KEYEVENTF_EXTENDEDKEY for Win/Arrow/Del keys & guarantee release in finally!
        downs = [
            INPUT(
                type=INPUT_KEYBOARD,
                ki=KEYBDINPUT(
                    wVk=vk,
                    wScan=_vk_to_scan(vk),
                    dwFlags=KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VKS else 0,
                ),
            )
            for vk in vks
        ]
        ups = [
            INPUT(
                type=INPUT_KEYBOARD,
                ki=KEYBDINPUT(
                    wVk=vk,
                    wScan=_vk_to_scan(vk),
                    dwFlags=KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VKS else 0),
                ),
            )
            for vk in reversed(vks)
        ]
        try:
            _send_inputs(downs)
            time.sleep(0.024)
        finally:
            _send_inputs(ups)
            time.sleep(0.015)

    def type_text(self, text: str, cancel_check=None) -> None:
        """
        Visibly stream text into the active window via Win32 KEYEVENTF_UNICODE:
        - Supports Chinese/Unicode natively without IME interference and WITHOUT overwriting the user's clipboard!
        - Streams smoothly at superhuman typing speed (~250-350 chars/sec) so code/text appears live like Skydive.
        - Checks `cancel_check` continuously so mouse takeover / voice barge-in halts typing within 15ms.
        """
        if not text:
            return
        # Normalize CRLF -> LF
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        total_len = len(normalized)
        # Adaptive burst size: short text types char-by-char; long code streams visibly at blazing speed
        burst = 1 if total_len <= 32 else (6 if total_len <= 400 else 12)
        delay = 0.007 if total_len <= 32 else (0.009 if total_len <= 400 else 0.008)

        buf_inputs: list[INPUT] = []
        pending_chars = 0

        def _flush() -> None:
            nonlocal buf_inputs, pending_chars
            if buf_inputs:
                _send_inputs(buf_inputs)
                buf_inputs = []
                pending_chars = 0
                time.sleep(delay)

        for ch in normalized:
            if cancel_check and cancel_check():
                break
            if ch == "\n":
                _flush()
                self.hotkey("enter")
                continue
            if ch == "\t":
                _flush()
                self.hotkey("tab")
                continue
            # Encode UTF-16 code units (handles BMP Chinese + surrogate pairs cleanly)
            utf16 = ch.encode("utf-16-le")
            for i in range(0, len(utf16), 2):
                unit = int.from_bytes(utf16[i : i + 2], "little")
                buf_inputs.append(
                    INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wScan=unit, dwFlags=KEYEVENTF_UNICODE))
                )
                buf_inputs.append(
                    INPUT(
                        type=INPUT_KEYBOARD,
                        ki=KEYBDINPUT(wScan=unit, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP),
                    )
                )
            pending_chars += 1
            if pending_chars >= burst:
                _flush()
        _flush()

    def list_open_windows(self) -> list[tuple[int, str, str]]:
        """Return visible top-level windows as [(hwnd, process_name, title), ...]."""
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        results: list[tuple[int, str, str]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            # Skip tool/owned helper windows without taskbar presence
            GWL_EXSTYLE = -20
            WS_EX_TOOLWINDOW = 0x00000080
            if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title or "skydive-ds" in title.lower():
                return True

            proc_name = ""
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value:
                hproc = kernel32.OpenProcess(0x1000, False, pid.value)
                if hproc:
                    try:
                        pbuf = ctypes.create_unicode_buffer(260)
                        size = ctypes.c_ulong(260)
                        if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(size)):
                            proc_name = pbuf.value.rsplit("\\", 1)[-1].lower()
                    finally:
                        kernel32.CloseHandle(hproc)

            results.append((int(hwnd), proc_name, title))
            return True

        try:
            user32.EnumWindows(enum_cb, 0)
        except Exception:
            pass
        return results

    def focus_window(self, keyword: str) -> tuple[bool, str]:
        """Reliably restore and foreground an existing window matching `keyword` via SwitchToThisWindow."""
        q = keyword.strip().lower()
        if not q:
            return False, "空关键词"
        # Helpful aliases so 'edge' matches 'msedge.exe' and '记事本' matches 'notepad.exe'
        aliases = {
            "edge": ("msedge", "edge"),
            "msedge": ("msedge", "edge"),
            "chrome": ("chrome", "google chrome"),
            "notepad": ("notepad", "记事本"),
            "记事本": ("notepad", "记事本"),
            "word": ("winword", "word", "wps"),
            "winword": ("winword", "word", "wps"),
            "jupiter": ("jupiter", "msedge"),
            "gemini": ("gemini", "chrome"),
        }
        terms = aliases.get(q, (q,))
        windows = self.list_open_windows()
        target: Optional[tuple[int, str, str]] = None
        # Prefer exact title match first, then process match
        for hwnd, proc, title in windows:
            tl = title.lower()
            if q in tl:
                target = (hwnd, proc, title)
                break
        if target is None:
            for hwnd, proc, title in windows:
                pl = proc.lower()
                tl = title.lower()
                if any(t in pl or t in tl for t in terms):
                    target = (hwnd, proc, title)
                    break

        if target is None:
            return False, f"未找到匹配窗口: {keyword}"

        hwnd, proc, title = target
        user32 = _configure_win32_window_apis()
        kernel32 = ctypes.windll.kernel32
        try:
            user32.AllowSetForegroundWindow(0xFFFFFFFF)
            # Strategy 1 (cleanest & proven on Windows 11): restore + SwitchToThisWindow + SetForegroundWindow
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            else:
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
            user32.SwitchToThisWindow(hwnd, True)
            time.sleep(0.08)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.12)
            if int(user32.GetForegroundWindow()) == hwnd:
                return True, f"{proc} ({title[:28]})"

            # Strategy 2 (fallback): AttachThreadInput + TopMost Z-order lift
            fg = user32.GetForegroundWindow()
            fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
            cur_tid = kernel32.GetCurrentThreadId()
            tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)

            attached_fg = bool(fg_tid and fg_tid != cur_tid and user32.AttachThreadInput(cur_tid, fg_tid, True))
            attached_tgt = bool(tgt_tid and tgt_tid != cur_tid and user32.AttachThreadInput(cur_tid, tgt_tid, True))
            try:
                SWP_FLAGS = 0x0001 | 0x0002 | 0x0040
                user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, SWP_FLAGS)
                user32.SetWindowPos(hwnd, wintypes.HWND(-2), 0, 0, 0, 0, SWP_FLAGS)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                if attached_tgt:
                    user32.AttachThreadInput(cur_tid, tgt_tid, False)
                if attached_fg:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)

            time.sleep(0.12)
            ok = int(user32.GetForegroundWindow()) == hwnd
            return ok, f"{proc} ({title[:28]})"
        except Exception as exc:
            return False, str(exc)

    def launch_app(self, target: str) -> tuple[bool, str]:
        cleaned = target.strip()
        if not cleaned:
            return False, "空目标"
        mode, resolved, extra_args = resolve_windows_app(cleaned)
        focus_key = cleaned.split()[0]
        is_url = resolved.lower().startswith(("http://", "https://"))
        try:
            user32 = _configure_win32_window_apis()
            user32.AllowSetForegroundWindow(0xFFFFFFFF)
            shell32 = ctypes.windll.shell32
            shell32.ShellExecuteW.argtypes = [
                wintypes.HWND,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                ctypes.c_int,
            ]
            shell32.ShellExecuteW.restype = ctypes.c_void_p

            # If target is a browser without a URL arg and already visibly open, just bring it to front
            if mode == "exe" and not extra_args and Path(resolved).name.lower() in ("msedge.exe", "chrome.exe"):
                ok_fg, detail_fg = self.focus_window(focus_key)
                if ok_fg:
                    return True, f"focused:{detail_fg}"

            if mode == "exe":
                args_list = list(extra_args)
                if Path(resolved).name.lower() in ("msedge.exe", "chrome.exe") and "--new-window" not in args_list:
                    args_list.insert(0, "--new-window")
                arg_str = subprocess.list2cmdline(args_list) if args_list else None
                rc = shell32.ShellExecuteW(None, "open", resolved, arg_str, None, 1)  # SW_SHOWNORMAL
                if not rc or int(rc) <= 32:
                    DETACHED = 0x00000008 | 0x00000200
                    subprocess.Popen(
                        [resolved, *args_list],
                        close_fds=True,
                        creationflags=DETACHED,
                    )
            else:
                rc = shell32.ShellExecuteW(None, "open", resolved, None, None, 1)
                if not rc or int(rc) <= 32:
                    os.startfile(resolved)

            # Poll up to 3.2s for the launched window to appear & foreground cleanly
            poll_keys = ("msedge", "chrome") if is_url else (focus_key,)
            deadline = time.perf_counter() + 3.2
            focused = False
            focused_detail = ""
            while time.perf_counter() < deadline:
                time.sleep(0.25)
                for pk in poll_keys:
                    ok_f, det = self.focus_window(pk)
                    if ok_f:
                        focused = True
                        focused_detail = det
                        break
                if focused:
                    break
            return True, f"{resolved} {' '.join(extra_args)} (focused={focused} {focused_detail})".strip()
        except Exception as exc:
            return False, str(exc)

    def save_clipboard_to_desktop(self, filename: str, open_in_notepad: bool = True) -> tuple[bool, str]:
        """Save current clipboard text cleanly as UTF-8 on Desktop and optionally open it in Notepad."""
        text = _get_clipboard_text()
        if not text.strip():
            return False, "剪贴板为空，请先复制内容"
        dest = _safe_desktop_path(filename)
        try:
            dest.write_text(text, encoding="utf-8")
            if open_in_notepad:
                self.launch_app(f'notepad "{dest}"')
            return True, f"{dest} ({len(text)} chars)"
        except Exception as exc:
            return False, str(exc)

    def write_desktop_file(self, filename: str, content: str) -> tuple[bool, str]:
        """Write UTF-8 text/HTML/code cleanly to Desktop (avoids Notepad Save-As .html.txt bugs)."""
        dest = _safe_desktop_path(filename)
        try:
            dest.write_text(content, encoding="utf-8")
            return True, f"{dest} ({len(content)} chars)"
        except Exception as exc:
            return False, str(exc)
