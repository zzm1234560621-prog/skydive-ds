"""Ultra-fast screen capture, DPI coordinate mapping, and frame-diff stability detection."""

from __future__ import annotations

import base64
import ctypes
import io
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

import mss
import numpy as np
from PIL import Image, ImageDraw

from .config import CaptureConfig


def enable_dpi_awareness() -> None:
    """Ensure physical pixel coordinates match between mss, Win32 SendInput, and PyQt (Windows only)."""
    if sys.platform != "win32":
        return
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
    backend: str = "mss"  # "dxgi" | "mss"


def get_foreground_window_rect() -> Optional[FrameRect]:
    """Return physical rect of the active foreground window on Windows (None on macOS/Linux -> full screen)."""
    if sys.platform != "win32":
        return None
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
    """Thread-safe ultra-fast screen capturer: DXGI Desktop Duplication (GPU, <15ms / <1ms idle) with automatic mss fallback."""

    def __init__(self, cfg: CaptureConfig) -> None:
        self.cfg = cfg
        self._tls = threading.local()
        self._dxgi_lock = threading.Lock()
        self._dxgi_cam = None
        self._dxgi_disabled = False
        self._last_dxgi_bgra: Optional[np.ndarray] = None
        self._last_raw_bgra: Optional[np.ndarray] = None
        self._last_raw_rect: Optional[FrameRect] = None

    def _ensure_dxgi(self):
        if self._dxgi_disabled or sys.platform != "win32":
            self._dxgi_disabled = True
            return None
        with self._dxgi_lock:
            if self._dxgi_cam is not None:
                return self._dxgi_cam
            if self._dxgi_disabled:
                return None
            try:
                import dxcam  # type: ignore

                cam = dxcam.create(output_color="BGRA")
                if cam is None:
                    self._dxgi_disabled = True
                    return None
                self._dxgi_cam = cam
                return cam
            except Exception:
                self._dxgi_disabled = True
                return None

    def close(self) -> None:
        with self._dxgi_lock:
            if self._dxgi_cam is not None:
                try:
                    self._dxgi_cam.release()
                except Exception:
                    pass
                self._dxgi_cam = None

    def _grab_bgra(self, rect: FrameRect, primary: FrameRect) -> tuple[np.ndarray, str, bool]:
        """
        Grab raw (H, W, 4) BGRA numpy array for `rect`.
        Returns (bgra_array, backend_name, is_unchanged_dxgi_hint).
        """
        is_primary_full = (
            rect.left == primary.left
            and rect.top == primary.top
            and rect.width == primary.width
            and rect.height == primary.height
        )
        if is_primary_full:
            cam = self._ensure_dxgi()
            if cam is not None:
                try:
                    with self._dxgi_lock:
                        frame = cam.grab()
                    if frame is not None and frame.ndim == 3 and frame.shape[2] == 4:
                        self._last_dxgi_bgra = frame
                        return frame, "dxgi", False
                    if frame is None and self._last_dxgi_bgra is not None:
                        return self._last_dxgi_bgra, "dxgi", True
                except Exception:
                    pass

        sct = self._get_sct()
        shot = sct.grab(
            {
                "left": rect.left,
                "top": rect.top,
                "width": rect.width,
                "height": rect.height,
            }
        )
        arr = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
        return arr, "mss", False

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
        primary = self._primary_monitor_rect(sct)
        target = rect or self._resolve_rect(sct)
        arr, _backend, _unchanged = self._grab_bgra(target, primary)
        h, w = arr.shape[:2]
        step_y = max(1, h // 90)
        step_x = max(1, w // 160)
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
        cursor_phys: Optional[tuple[int, int]] = None,
    ) -> CapturedFrame:
        t0 = time.perf_counter()
        mw = max_width or self.cfg.max_width
        mh = max_height or self.cfg.max_height

        sct = self._get_sct()
        primary = self._primary_monitor_rect(sct)
        rect = self._resolve_rect(sct, use_roi=use_roi)
        arr, backend, _unchanged = self._grab_bgra(rect, primary)
        self._last_raw_bgra = arr
        self._last_raw_rect = rect
        h, w = arr.shape[:2]
        img = Image.frombuffer("RGB", (w, h), arr, "raw", "BGRX", 0, 1)

        # Compute small grayscale thumbnail for change detection
        step_y = max(1, h // 90)
        step_x = max(1, w // 160)
        sub = arr[::step_y, ::step_x, :3]
        thumb = (
            0.114 * sub[:, :, 0] + 0.587 * sub[:, :, 1] + 0.299 * sub[:, :, 2]
        ).astype(np.uint8)

        # Downscale keeping aspect ratio (resize() allocates a fresh small image without copying full 3K buffer!)
        if img.width > mw or img.height > mh:
            scale = min(mw / img.width, mh / img.height)
            nw = max(1, int(round(img.width * scale)))
            nh = max(1, int(round(img.height * scale)))
            img = img.resize((nw, nh), Image.Resampling.BILINEAR)
        else:
            img = img.copy()

        # Draw a crisp 4-edge native image-pixel coordinate ruler + interior 200px anchor ticks
        # (gives DeepSeek-V4.1-Flash an explicit coordinate anchor within <=100px of EVERY UI element!)
        # Bottom ruler sits at y = ih - 54 (just ABOVE the Windows 11 taskbar) so taskbar icons stay 100% unobstructed!
        draw = ImageDraw.Draw(img, "RGBA")
        iw, ih = img.size
        tb_y = max(40, ih - 54)
        for gx in range(100, iw, 100):
            draw.line([(gx, 0), (gx, ih)], fill=(56, 189, 248, 52), width=1)
            # Top edge ruler (every 100px!)
            draw.rectangle([gx - 15, 0, gx + 17, 13], fill=(15, 23, 42, 195))
            draw.text((gx - 13, 1), str(gx), fill=(125, 211, 252, 245))
            # Crisp 100px-spaced ticks right above the taskbar for pinpoint taskbar icon clicks
            draw.rectangle([gx - 15, tb_y, gx + 17, tb_y + 13], fill=(15, 23, 42, 205))
            draw.text((gx - 13, tb_y + 1), str(gx), fill=(125, 211, 252, 250))
        for gy in range(100, ih, 100):
            draw.line([(0, gy), (iw, gy)], fill=(56, 189, 248, 52), width=1)
            # Left edge ruler
            draw.rectangle([0, gy - 7, 28, gy + 7], fill=(15, 23, 42, 195))
            draw.text((2, gy - 6), str(gy), fill=(125, 211, 252, 245))
            # Right edge ruler (eliminates horizontal parallax drift on right-side buttons!)
            draw.rectangle([iw - 28, gy - 7, iw, gy + 7], fill=(15, 23, 42, 195))
            draw.text((iw - 26, gy - 6), str(gy), fill=(125, 211, 252, 245))

        # Subtle interior (x,y) coordinate anchors at every 200px intersection
        for gx in range(200, iw - 80, 200):
            for gy in range(200, tb_y - 40, 200):
                draw.rectangle([gx - 2, gy - 2, gx + 2, gy + 2], fill=(56, 189, 248, 120))
                draw.text((gx + 4, gy - 11), f"{gx},{gy}", fill=(56, 189, 248, 135))

        # Draw hollow closed-loop cursor crosshair at the REAL current cursor position so DeepSeek
        # can visually see where its last click landed and immediately correct any 10px offset!
        if cursor_phys is not None:
            cix, ciy = rect.phys_to_img(cursor_phys[0], cursor_phys[1], iw, ih)
            if 0 <= cix < iw and 0 <= ciy < ih:
                draw.ellipse([cix - 9, ciy - 9, cix + 9, ciy + 9], outline=(244, 63, 94, 235), width=2)
                draw.line([(cix - 14, ciy), (cix - 4, ciy)], fill=(250, 204, 21, 235), width=2)
                draw.line([(cix + 4, ciy), (cix + 14, ciy)], fill=(250, 204, 21, 235), width=2)
                draw.line([(cix, ciy - 14), (cix, ciy - 4)], fill=(250, 204, 21, 235), width=2)
                draw.line([(cix, ciy + 4), (cix, ciy + 14)], fill=(250, 204, 21, 235), width=2)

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
            backend=backend,
        )

    def capture_zoom_roi(
        self,
        center_x: int,
        center_y: int,
        global_size: tuple[int, int] = (1152, 720),
        radius: int = 140,
        rect: Optional[FrameRect] = None,
        source_bgra: Optional[np.ndarray] = None,
    ) -> tuple[str, str]:
        """
        Crop a razor-sharp local ROI directly from the full native 3K framebuffer centered on global
        image pixel (center_x, center_y), annotated with exact GLOBAL image pixel coordinate ticks
        so the VLM can pinpoint tiny icons (copy buttons, small checkboxes, etc.) with 1px accuracy.
        """
        iw, ih = max(1, int(global_size[0])), max(1, int(global_size[1]))
        rx = max(60, min(iw // 2, int(radius)))
        ry = max(45, min(ih // 2, int(round(rx * 0.72))))
        gx0 = max(0, min(iw - 2 * rx, int(center_x) - rx))
        gy0 = max(0, min(ih - 2 * ry, int(center_y) - ry))
        gx1 = min(iw, gx0 + 2 * rx)
        gy1 = min(ih, gy0 + 2 * ry)

        if source_bgra is not None:
            arr = source_bgra
        elif self._last_raw_bgra is not None and (rect is None or rect == self._last_raw_rect):
            arr = self._last_raw_bgra
        else:
            sct = self._get_sct()
            primary = self._primary_monitor_rect(sct)
            target = rect or primary
            arr, _backend, _unchanged = self._grab_bgra(target, primary)

        ph, pw = arr.shape[:2]
        px0 = max(0, min(pw - 2, int(round((gx0 / iw) * pw))))
        py0 = max(0, min(ph - 2, int(round((gy0 / ih) * ph))))
        px1 = max(px0 + 2, min(pw, int(round((gx1 / iw) * pw))))
        py1 = max(py0 + 2, min(ph, int(round((gy1 / ih) * ph))))

        crop_arr = np.ascontiguousarray(arr[py0:py1, px0:px1, :])
        crop_img = Image.frombuffer(
            "RGB", (crop_arr.shape[1], crop_arr.shape[0]), crop_arr, "raw", "BGRX", 0, 1
        ).copy()

        # Upscale/normalize to crisp 640x460 for easy visual reading
        target_w = 640
        target_h = max(240, int(round(target_w * (gy1 - gy0) / max(1, gx1 - gx0))))
        if target_h > 480:
            target_h = 480
            target_w = max(320, int(round(target_h * (gx1 - gx0) / max(1, gy1 - gy0))))
        crop_img = crop_img.resize((target_w, target_h), Image.Resampling.BILINEAR)

        # Draw exact GLOBAL pixel coordinate ticks on the zoomed crop!
        draw = ImageDraw.Draw(crop_img, "RGBA")
        span_x = max(1, gx1 - gx0)
        span_y = max(1, gy1 - gy0)
        step = 40 if span_x <= 320 else 50

        first_gx = ((gx0 + step - 1) // step) * step
        for gx in range(first_gx, gx1, step):
            lx = int(round(((gx - gx0) / span_x) * target_w))
            draw.line([(lx, 0), (lx, target_h)], fill=(56, 189, 248, 55), width=1)
            draw.rectangle([lx - 15, 0, lx + 17, 14], fill=(15, 23, 42, 210))
            draw.text((lx - 13, 1), str(gx), fill=(125, 211, 252, 250))

        first_gy = ((gy0 + step - 1) // step) * step
        for gy in range(first_gy, gy1, step):
            ly = int(round(((gy - gy0) / span_y) * target_h))
            draw.line([(0, ly), (target_w, ly)], fill=(56, 189, 248, 55), width=1)
            draw.rectangle([0, ly - 7, 28, ly + 7], fill=(15, 23, 42, 210))
            draw.text((2, ly - 6), str(gy), fill=(125, 211, 252, 250))

        # Subtle crosshair marking the previous/target center
        cx_loc = int(round(((center_x - gx0) / span_x) * target_w))
        cy_loc = int(round(((center_y - gy0) / span_y) * target_h))
        draw.ellipse([cx_loc - 6, cy_loc - 6, cx_loc + 6, cy_loc + 6], outline=(244, 63, 94, 220), width=2)

        buf = io.BytesIO()
        crop_img.save(buf, format="JPEG", quality=82, optimize=False)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        desc = (
            f"【局部高清放大精瞄图】覆盖全局像素区域 x∈[{gx0}..{gx1}], y∈[{gy0}..{gy1}]（红圈中心={center_x},{center_y}）。"
            "图中蓝字刻度直接是【全局坐标】，请看清小图标后直接输出全局 `C <x> <y>` 点击！"
        )
        return f"data:image/jpeg;base64,{b64}", desc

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
