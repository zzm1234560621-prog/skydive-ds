"""Ultra-fast screen capture, DPI coordinate mapping, and frame-diff stability detection."""

from __future__ import annotations

import base64
import ctypes
import io
import threading
import time
from dataclasses import dataclass
from typing import Optional

import mss
import numpy as np
from PIL import Image, ImageDraw

from .config import CaptureConfig


def enable_dpi_awareness() -> None:
    """Ensure physical pixel coordinates match between mss, Win32 SendInput, and PyQt."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


@dataclass(frozen=True)
class FrameRect:
    left: int
    top: int
    width: int
    height: int

    def img_to_phys(self, ix: float, iy: float, img_w: int, img_h: int) -> tuple[int, int]:
        """Map exact image pixel coordinates (0..img_w, 0..img_h) to physical screen pixels."""
        if img_w <= 0 or img_h <= 0:
            return self.norm_to_phys(ix, iy)
        cx = max(0.0, min(float(img_w), float(ix)))
        cy = max(0.0, min(float(img_h), float(iy)))
        px = int(round(self.left + (cx / img_w) * self.width))
        py = int(round(self.top + (cy / img_h) * self.height))
        return px, py

    def phys_to_img(self, px: float, py: float, img_w: int, img_h: int) -> tuple[int, int]:
        """Map physical screen pixels to image pixel coordinates (0..img_w, 0..img_h)."""
        if self.width <= 0 or self.height <= 0:
            return 0, 0
        ix = int(round(max(0.0, min(float(img_w), ((px - self.left) / self.width) * img_w))))
        iy = int(round(max(0.0, min(float(img_h), ((py - self.top) / self.height) * img_h))))
        return ix, iy

    def norm_to_phys(self, nx: float, ny: float) -> tuple[int, int]:
        """Map normalized 0..1000 coordinates to physical screen pixels."""
        cx = max(0.0, min(1000.0, float(nx)))
        cy = max(0.0, min(1000.0, float(ny)))
        px = int(round(self.left + (cx / 1000.0) * self.width))
        py = int(round(self.top + (cy / 1000.0) * self.height))
        return px, py

    def phys_to_norm(self, px: float, py: float) -> tuple[int, int]:
        """Map physical screen pixels to normalized 0..1000 coordinates."""
        if self.width <= 0 or self.height <= 0:
            return 0, 0
        nx = int(round(max(0.0, min(1000.0, ((px - self.left) / self.width) * 1000.0))))
        ny = int(round(max(0.0, min(1000.0, ((py - self.top) / self.height) * 1000.0))))
        return nx, ny


@dataclass
class CapturedFrame:
    data_uri: str
    raw_bytes_len: int
    rect: FrameRect
    encoded_size: tuple[int, int]
    capture_ms: float
    thumbnail: np.ndarray  # small grayscale array for fast frame-diff
    timestamp: float


def get_foreground_window_rect() -> Optional[FrameRect]:
    """Return physical rect of the active foreground window on Windows."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        rect = RECT()
        # Prefer DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS=9) to exclude invisible shadows
        try:
            dwmapi = ctypes.windll.dwmapi
            res = dwmapi.DwmGetWindowAttribute(
                hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)
            )
            if res != 0:
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
        except Exception:
            user32.GetWindowRect(hwnd, ctypes.byref(rect))

        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 120 or h < 80:
            return None
        return FrameRect(left=rect.left, top=rect.top, width=w, height=h)
    except Exception:
        return None


def compute_frame_diff(prev_thumb: np.ndarray, curr_thumb: np.ndarray) -> float:
    """Mean absolute pixel difference (0..255 scale) between two thumbnails."""
    if prev_thumb.shape != curr_thumb.shape:
        return 255.0
    return float(np.mean(np.abs(prev_thumb.astype(np.float32) - curr_thumb.astype(np.float32))))


def compute_dirty_box(
    prev_thumb: np.ndarray,
    curr_thumb: np.ndarray,
    pixel_threshold: float = 14.0,
) -> Optional[tuple[float, float, float, float]]:
    """Return normalized (x0, y0, x1, y1) in 0..1000 of changed screen region, or None if unchanged."""
    if prev_thumb.shape != curr_thumb.shape:
        return (0.0, 0.0, 1000.0, 1000.0)
    diff = np.abs(prev_thumb.astype(np.float32) - curr_thumb.astype(np.float32))
    mask = diff > pixel_threshold
    if not np.any(mask):
        return None
    ys, xs = np.where(mask)
    h, w = prev_thumb.shape[:2]
    x0 = max(0.0, (float(xs.min()) / w) * 1000.0 - 20.0)
    y0 = max(0.0, (float(ys.min()) / h) * 1000.0 - 20.0)
    x1 = min(1000.0, (float(xs.max() + 1) / w) * 1000.0 + 20.0)
    y1 = min(1000.0, (float(ys.max() + 1) / h) * 1000.0 + 20.0)
    return (x0, y0, x1, y1)


class ScreenCapturer:
    """Thread-safe fast screen capturer with reused mss handle, JPEG/WebP compression & frame stability detection."""

    def __init__(self, cfg: CaptureConfig) -> None:
        self.cfg = cfg
        self._tls = threading.local()

    def _get_sct(self) -> mss.mss:
        sct = getattr(self._tls, "sct", None)
        if sct is None:
            sct = mss.mss()
            self._tls.sct = sct
        return sct

    def _primary_monitor_rect(self, sct: mss.mss) -> FrameRect:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        return FrameRect(
            left=int(mon["left"]),
            top=int(mon["top"]),
            width=int(mon["width"]),
            height=int(mon["height"]),
        )

    def get_capture_rect(self, use_roi: Optional[bool] = None) -> FrameRect:
        """Fast (<0.1ms) resolution of the current capture rect so UIA can run concurrently with screen capture."""
        return self._resolve_rect(self._get_sct(), use_roi=use_roi)

    def _resolve_rect(self, sct: mss.mss, use_roi: Optional[bool] = None) -> FrameRect:
        primary = self._primary_monitor_rect(sct)
        want_roi = self.cfg.active_window_roi if use_roi is None else use_roi
        if not want_roi:
            return primary
        fg = get_foreground_window_rect()
        if not fg:
            return primary
        # Clamp to primary monitor bounds
        left = max(primary.left, fg.left)
        top = max(primary.top, fg.top)
        right = min(primary.left + primary.width, fg.left + fg.width)
        bottom = min(primary.top + primary.height, fg.top + fg.height)
        if right - left < 240 or bottom - top < 180:
            return primary
        return FrameRect(left=left, top=top, width=right - left, height=bottom - top)

    def grab_thumbnail(self, rect: Optional[FrameRect] = None) -> tuple[np.ndarray, FrameRect]:
        sct = self._get_sct()
        target = rect or self._resolve_rect(sct)
        shot = sct.grab(
            {
                "left": target.left,
                "top": target.top,
                "width": target.width,
                "height": target.height,
            }
        )
        # Fast stride subsample directly in numpy (avoids full PIL decode for diff loop)
        arr = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
        step_y = max(1, shot.height // 90)
        step_x = max(1, shot.width // 160)
        sub = arr[::step_y, ::step_x, :3]
        gray = (
            0.114 * sub[:, :, 0] + 0.587 * sub[:, :, 1] + 0.299 * sub[:, :, 2]
        ).astype(np.uint8)
        return gray, target

    def capture(
        self,
        use_roi: Optional[bool] = None,
        max_width: Optional[int] = None,
        max_height: Optional[int] = None,
    ) -> CapturedFrame:
        t0 = time.perf_counter()
        mw = max_width or self.cfg.max_width
        mh = max_height or self.cfg.max_height

        sct = self._get_sct()
        rect = self._resolve_rect(sct, use_roi=use_roi)
        shot = sct.grab(
            {
                "left": rect.left,
                "top": rect.top,
                "width": rect.width,
                "height": rect.height,
            }
        )
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

        # Compute small grayscale thumbnail for change detection
        arr = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
        step_y = max(1, shot.height // 90)
        step_x = max(1, shot.width // 160)
        sub = arr[::step_y, ::step_x, :3]
        thumb = (
            0.114 * sub[:, :, 0] + 0.587 * sub[:, :, 1] + 0.299 * sub[:, :, 2]
        ).astype(np.uint8)

        # Downscale keeping aspect ratio
        if img.width > mw or img.height > mh:
            img.thumbnail((mw, mh), Image.Resampling.BILINEAR)

        # Draw a subtle native image-pixel coordinate ruler (matching DeepSeek-V4.1-Flash native pixel grounding!)
        # Bottom ruler sits at y = ih - 52 (just ABOVE the Windows 11 taskbar) so taskbar icons stay 100% unobstructed!
        draw = ImageDraw.Draw(img, "RGBA")
        iw, ih = img.size
        tb_y = max(40, ih - 54)
        for gx in range(100, iw, 100):
            draw.line([(gx, 0), (gx, ih)], fill=(56, 189, 248, 28), width=1)
            if gx % 200 == 0:
                draw.rectangle([gx - 14, 0, gx + 16, 13], fill=(15, 23, 42, 180))
                draw.text((gx - 12, 1), str(gx), fill=(125, 211, 252, 235))
            # Crisp 100px-spaced ticks right above the taskbar for pinpoint taskbar icon clicks
            draw.rectangle([gx - 14, tb_y, gx + 16, tb_y + 13], fill=(15, 23, 42, 195))
            draw.text((gx - 12, tb_y + 1), str(gx), fill=(125, 211, 252, 245))
        for gy in range(100, ih, 100):
            draw.line([(0, gy), (iw, gy)], fill=(56, 189, 248, 28), width=1)
            draw.rectangle([0, gy - 7, 26, gy + 7], fill=(15, 23, 42, 180))
            draw.text((2, gy - 6), str(gy), fill=(125, 211, 252, 235))

        buf = io.BytesIO()
        fmt = self.cfg.image_format.lower()
        if fmt == "webp":
            img.save(buf, format="WEBP", quality=self.cfg.image_quality, method=1)
            mime = "image/webp"
        else:
            img.save(buf, format="JPEG", quality=self.cfg.image_quality, optimize=False)
            mime = "image/jpeg"

        raw = buf.getvalue()
        b64 = base64.b64encode(raw).decode("ascii")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return CapturedFrame(
            data_uri=f"data:{mime};base64,{b64}",
            raw_bytes_len=len(raw),
            rect=rect,
            encoded_size=img.size,
            capture_ms=elapsed_ms,
            thumbnail=thumb,
            timestamp=time.time(),
        )

    def wait_for_screen_stable(
        self,
        baseline_thumb: np.ndarray,
        rect: FrameRect,
        poll_fps: int = 20,
        cancel_check=None,
    ) -> float:
        """
        Event-driven wait: watch lightweight thumbnails after an action.
        Returns as soon as the UI finishes transitioning and settles for `stable_wait_ms`,
        instead of wasting fixed 1.5s sleeps.
        """
        t0 = time.perf_counter()
        interval = 1.0 / max(5, poll_fps)
        max_wait = self.cfg.max_wait_ms / 1000.0
        stable_needed = self.cfg.stable_wait_ms / 1000.0
        thresh = self.cfg.stable_diff_threshold

        prev = baseline_thumb
        saw_change = False
        stable_since: Optional[float] = None

        while True:
            if cancel_check and cancel_check():
                break
            now = time.perf_counter()
            if now - t0 >= max_wait:
                break

            curr, _ = self.grab_thumbnail(rect=rect)
            diff_from_prev = compute_frame_diff(prev, curr)
            diff_from_base = compute_frame_diff(baseline_thumb, curr)

            if diff_from_base > thresh:
                saw_change = True

            if diff_from_prev <= thresh:
                if stable_since is None:
                    stable_since = now
                # If we already saw a change, return promptly once settled;
                # if nothing changed yet, give the UI at least 180ms to react.
                min_quiet = stable_needed if saw_change else max(stable_needed, 0.18)
                if now - stable_since >= min_quiet:
                    break
            else:
                stable_since = None

            prev = curr
            time.sleep(interval)

        return (time.perf_counter() - t0) * 1000.0
