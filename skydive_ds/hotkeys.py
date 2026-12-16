"""Native Windows global hotkey manager (Win32 RegisterHotKey + WM_HOTKEY) with pynput fallback.

Using Win32 RegisterHotKey swallows registered combos like Alt+Space cleanly at the OS level
so they never pop up the foreground window's Windows System Menu.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from typing import Callable, Optional

IS_WINDOWS = sys.platform == "win32"
if IS_WINDOWS:
    from ctypes import wintypes

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

_MOD_ALIASES: dict[str, int] = {
    "alt": MOD_ALT,
    "option": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
    "cmd": MOD_WIN,
    "meta": MOD_WIN,
}

_VK_ALIASES: dict[str, int] = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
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
}


def _tokenize_hotkey(spec: str) -> list[str]:
    if not spec:
        return []
    tokens: list[str] = []
    for raw in spec.replace("-", "+").split("+"):
        tok = raw.strip().strip("<>").strip().lower()
        if tok:
            tokens.append(tok)
    return tokens


def parse_hotkey_spec(spec: str) -> Optional[tuple[int, int]]:
    """
    Parse either '<alt>+<space>' or 'Ctrl+Shift+Space' into (win32_mods, vk_code).
    Returns None if invalid or missing a main key.
    """
    tokens = _tokenize_hotkey(spec)
    if not tokens:
        return None
    mods = 0
    vk: Optional[int] = None
    for tok in tokens:
        if tok in _MOD_ALIASES:
            mods |= _MOD_ALIASES[tok]
        elif tok in _VK_ALIASES:
            vk = _VK_ALIASES[tok]
        elif len(tok) == 1 and ("a" <= tok <= "z" or "0" <= tok <= "9"):
            vk = ord(tok.upper())
        else:
            return None
    if vk is None:
        return None
    return mods, vk


def to_pynput_spec(spec: str) -> Optional[str]:
    """Convert 'Ctrl+Shift+Space' or '<alt>+<space>' into pynput GlobalHotKeys syntax."""
    tokens = _tokenize_hotkey(spec)
    if not tokens:
        return None
    out: list[str] = []
    for tok in tokens:
        if tok in ("ctrl", "control"):
            out.append("<ctrl>")
        elif tok in ("alt", "option"):
            out.append("<alt>")
        elif tok == "shift":
            out.append("<shift>")
        elif tok in ("win", "super", "cmd", "meta"):
            out.append("<cmd>")
        elif tok in _VK_ALIASES:
            out.append(f"<{tok}>")
        elif len(tok) == 1 and ("a" <= tok <= "z" or "0" <= tok <= "9"):
            out.append(tok)
        else:
            return None
    return "+".join(out)


def format_hotkey_label(spec: str) -> str:
    """Format '<ctrl>+<shift>+<space>' nicely as 'Ctrl+Shift+Space' for UI display."""
    tokens = _tokenize_hotkey(spec)
    if not tokens:
        return ""
    pretty_map = {
        "ctrl": "Ctrl",
        "control": "Ctrl",
        "alt": "Option" if sys.platform == "darwin" else "Alt",
        "option": "Option" if sys.platform == "darwin" else "Alt",
        "shift": "Shift",
        "win": "Cmd" if sys.platform == "darwin" else ("Super" if sys.platform.startswith("linux") else "Win"),
        "super": "Cmd" if sys.platform == "darwin" else ("Super" if sys.platform.startswith("linux") else "Win"),
        "cmd": "Cmd" if sys.platform == "darwin" else ("Super" if sys.platform.startswith("linux") else "Win"),
        "space": "Space",
        "esc": "Esc",
        "escape": "Esc",
        "enter": "Enter",
        "tab": "Tab",
    }
    return "+".join(pretty_map.get(t, t.upper() if len(t) <= 3 else t.capitalize()) for t in tokens)


class GlobalHotkeyManager:
    """
    Registers a table of named global hotkeys via Win32 RegisterHotKey (suppressing OS default
    menus like Alt+Space) with automatic pynput fallback for any combo claimed by another app.
    """

    def __init__(self) -> None:
        self._thread: Optional[threading.Thread] = None
        self._thread_id: int = 0
        self._ready_evt = threading.Event()
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._specs: dict[str, tuple[str, Callable[[], None]]] = {}
        self._pynput_fallback = None
        self.registered_native: list[str] = []
        self.registered_fallback: list[str] = []

    def start(self, bindings: dict[str, tuple[str, Callable[[], None]]]) -> None:
        """
        Start listening for `bindings`: {action_name: (hotkey_spec, callback)}.
        Callbacks run on the hotkey thread; use Qt signals to marshal onto the UI thread.
        """
        self.stop()
        self._specs = {k: v for k, v in bindings.items() if v[0].strip()}
        if not self._specs:
            return
        if not IS_WINDOWS:
            self._start_pynput_only()
            return
        self._ready_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="Win32Hotkeys")
        self._thread.start()
        self._ready_evt.wait(timeout=1.5)

    def _start_pynput_only(self) -> None:
        """Cross-platform global hotkeys via pynput on macOS and Linux (X11)."""
        self.registered_native = []
        self.registered_fallback = []
        fallback_map: dict[str, Callable[[], None]] = {}
        for name, (spec, cb) in self._specs.items():
            p_spec = to_pynput_spec(spec)
            if p_spec:
                fallback_map[p_spec] = cb
                self.registered_fallback.append(f"{name}={format_hotkey_label(spec)}")
        if not fallback_map:
            return
        try:
            from pynput import keyboard

            self._pynput_fallback = keyboard.GlobalHotKeys(fallback_map)
            self._pynput_fallback.start()
        except Exception:
            self._pynput_fallback = None

    def _run_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())

        # Ensure thread has a Win32 message queue before RegisterHotKey
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

        self._callbacks = {}
        self.registered_native = []
        self.registered_fallback = []
        fallback_map: dict[str, Callable[[], None]] = {}

        next_id = 100
        for name, (spec, cb) in self._specs.items():
            parsed = parse_hotkey_spec(spec)
            if parsed is None:
                continue
            mods, vk = parsed
            ok = bool(user32.RegisterHotKey(None, next_id, mods | MOD_NOREPEAT, vk))
            if ok:
                self._callbacks[next_id] = cb
                self.registered_native.append(f"{name}={format_hotkey_label(spec)}")
                next_id += 1
            else:
                p_spec = to_pynput_spec(spec)
                if p_spec:
                    fallback_map[p_spec] = cb
                    self.registered_fallback.append(f"{name}={format_hotkey_label(spec)}")

        if fallback_map:
            try:
                from pynput import keyboard

                self._pynput_fallback = keyboard.GlobalHotKeys(fallback_map)
                self._pynput_fallback.start()
            except Exception:
                self._pynput_fallback = None

        self._ready_evt.set()

        if not self._callbacks:
            return

        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    cb = self._callbacks.get(int(msg.wParam))
                    if cb is not None:
                        try:
                            cb()
                        except Exception:
                            pass
        finally:
            for hk_id in list(self._callbacks.keys()):
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
            self._callbacks.clear()

    def stop(self) -> None:
        if self._pynput_fallback is not None:
            try:
                self._pynput_fallback.stop()
            except Exception:
                pass
            self._pynput_fallback = None
        if IS_WINDOWS and self._thread is not None and self._thread.is_alive() and self._thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
            self._thread.join(timeout=1.0)
        self._thread = None
        self._thread_id = 0
