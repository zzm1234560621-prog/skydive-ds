"""Windows UI Automation (UIA) + optional local OCR fast-path for millisecond element resolution."""

from __future__ import annotations

import ctypes
import hashlib
import math
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Optional

from .capture import FrameRect


@dataclass(frozen=True)
class UiElementInfo:
    name: str
    control_type: str
    nx: int  # 0..1000 normalized center x
    ny: int  # 0..1000 normalized center y
    bbox_norm: tuple[int, int, int, int]  # (x0, y0, x1, y1) in 0..1000


@dataclass(frozen=True)
class WindowSnapshot:
    title: str
    process_name: str
    elements: tuple[UiElementInfo, ...]
    fingerprint: str
    elapsed_ms: float

    def to_compact_prompt(
        self, max_items: int = 24, img_size: tuple[int, int] = (1280, 800)
    ) -> str:
        """Render a concise token-efficient UIA summary in exact image pixel coordinates."""
        header = f"ActiveWindow: {self.title!r} ({self.process_name})"
        if not self.elements:
            return header
        iw, ih = img_size
        lines = [header, f"UIElements (name [type] @ x,y in {iw}x{ih}):"]
        for el in self.elements[:max_items]:
            short_name = el.name.replace("\n", " ").strip()[:36]
            ix = int(round(el.nx * iw / 1000.0))
            iy = int(round(el.ny * ih / 1000.0))
            lines.append(f"- {short_name} [{el.control_type}] @ {ix},{iy}")
        return "\n".join(lines)


def get_foreground_window_meta() -> tuple[int, str, str]:
    """Return (hwnd, window_title, process_name) across Windows (Win32), macOS (osascript), and Linux (xdotool)."""
    if sys.platform == "darwin":
        try:
            script = (
                'tell application "System Events"\n'
                '  set fp to first application process whose frontmost is true\n'
                '  set appName to name of fp\n'
                '  set winTitle to ""\n'
                '  try\n'
                '    set winTitle to name of front window of fp\n'
                '  end try\n'
                '  return appName & "\t" & winTitle\n'
                'end tell'
            )
            out = subprocess.check_output(
                ["osascript", "-e", script],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=0.35,
            ).strip()
            parts = out.split("\t", 1)
            proc = parts[0].strip().lower() if parts else ""
            title = parts[1].strip() if len(parts) > 1 and parts[1].strip() else proc
            return 0, title, proc
        except Exception:
            return 0, "", ""

    if sys.platform != "win32":
        if shutil.which("xdotool"):
            try:
                wid = subprocess.check_output(
                    ["xdotool", "getactivewindow"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=0.25,
                ).strip()
                title = subprocess.check_output(
                    ["xdotool", "getwindowname", wid],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=0.25,
                ).strip()
                return int(wid) if wid.isdigit() else 0, title, ""
            except Exception:
                return 0, "", ""
        return 0, "", ""

    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return 0, "", ""
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()

        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            hproc = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value
            )
            if hproc:
                try:
                    pbuf = ctypes.create_unicode_buffer(260)
                    size = ctypes.c_ulong(260)
                    if ctypes.windll.kernel32.QueryFullProcessImageNameW(
                        hproc, 0, pbuf, ctypes.byref(size)
                    ):
                        proc_name = pbuf.value.rsplit("\\", 1)[-1].lower()
                finally:
                    ctypes.windll.kernel32.CloseHandle(hproc)
        return int(hwnd), title, proc_name
    except Exception:
        return 0, "", ""


_CONTROL_TYPE_MAP = {
    50000: "Button",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Link",
    50007: "ListItem",
    50011: "MenuItem",
    50013: "Radio",
    50019: "TabItem",
    50020: "Text",
    50024: "TreeItem",
    50030: "Document",
}


def format_taskbar_prompt(
    items: tuple[UiElementInfo, ...] | list[UiElementInfo],
    img_size: tuple[int, int] = (1280, 800),
    max_items: int = 20,
) -> str:
    """Format exact taskbar icon pixel coordinates so the model NEVER clicks the wrong app icon."""
    if not items:
        return ""
    iw, ih = img_size
    parts: list[str] = []
    for el in items[:max_items]:
        ix = int(round(el.nx * iw / 1000.0))
        iy = int(round(el.ny * ih / 1000.0))
        name = (
            el.name.replace(" - 1 个正在运行的窗口", "(已开)")
            .replace(" - 2 个正在运行的窗口", "(已开)")
            .replace(" - 3 个正在运行的窗口", "(已开)")
            .replace(" - 1 running window", "(open)")
            .replace("\n", " ")
            .strip()[:22]
        )
        parts.append(f"{name}=({ix},{iy})")
    return (
        "【底部任务栏图标精准像素坐标（切换/打开软件直接点这里，严禁乱猜点成华硕管家或系统托盘！）】\n"
        + " | ".join(parts)
    )


_INTERACTIVE_SNAP_TYPES = {
    "Button",
    "TaskbarButton",
    "TabItem",
    "MenuItem",
    "Link",
    "CheckBox",
    "Radio",
    "ComboBox",
    "Edit",
}


def snap_click_to_uia(
    x: int,
    y: int,
    img_size: tuple[int, int],
    snapshot: Optional[WindowSnapshot],
    taskbar_items: tuple[UiElementInfo, ...] = (),
    max_snap_px: int = 18,
) -> tuple[int, int, Optional[str]]:
    """
    Precision magnetic micro-snap for near-miss clicks on small interactive UIA buttons / tabs / taskbar icons:
    - Never snaps inside large containers (canvases, documents, games: w > 260 or h > 88).
    - If (x, y) is already cleanly inside a control (not near miss), keeps exact coordinates unless it's a tiny icon edge.
    - If (x, y) missed a nearby small interactive button by <= 18px (<= 22px on taskbar), snaps cleanly to its center!
    """
    iw, ih = max(1, int(img_size[0])), max(1, int(img_size[1]))
    candidates: list[UiElementInfo] = []
    if snapshot is not None:
        candidates.extend(snapshot.elements)
    if taskbar_items:
        candidates.extend(taskbar_items)
    if not candidates:
        return x, y, None

    best_el: Optional[UiElementInfo] = None
    best_center: tuple[int, int] = (x, y)
    best_dist: float = 1e9

    for el in candidates:
        if el.control_type not in _INTERACTIVE_SNAP_TYPES:
            continue
        x0 = el.bbox_norm[0] * iw / 1000.0
        y0 = el.bbox_norm[1] * ih / 1000.0
        x1 = el.bbox_norm[2] * iw / 1000.0
        y1 = el.bbox_norm[3] * ih / 1000.0
        bw = x1 - x0
        bh = y1 - y0
        if bw < 6 or bh < 6 or bw > 260 or bh > 88:
            continue
        cx = int(round(el.nx * iw / 1000.0))
        cy = int(round(el.ny * ih / 1000.0))

        # Already inside this interactive control -> no need to snap away!
        if x0 <= x <= x1 and y0 <= y <= y1:
            return x, y, None

        dx = max(x0 - x, 0.0, x - x1)
        dy = max(y0 - y, 0.0, y - y1)
        edge_dist = math.hypot(dx, dy)
        limit = 22.0 if (el.control_type == "TaskbarButton" and y >= ih - 58) else float(max_snap_px)
        if edge_dist <= limit and edge_dist < best_dist:
            best_dist = edge_dist
            best_el = el
            best_center = (cx, cy)

    if best_el is not None and best_center != (x, y):
        return best_center[0], best_center[1], f"{best_el.name[:24]}"
    return x, y, None


class WindowsUiaInspector:
    """Fast foreground-window UIA inspector with optional RapidOCR fallback."""

    def __init__(self, enable_local_ocr: bool = False) -> None:
        self.enable_local_ocr = enable_local_ocr
        self._ocr_engine = None
        self._uia_ready = False
        self._uia_client = None

    def _ensure_uia(self):
        if sys.platform != "win32":
            return None
        if self._uia_client is not None:
            return self._uia_client
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
            self._uia_client = comtypes.client.CreateObject(
                "{ff48dba4-60ef-4201-aa87-54103eef594e}",
                interface=uia_mod.IUIAutomation,
            )
            self._uia_mod = uia_mod
            self._uia_ready = True
            return self._uia_client
        except Exception:
            self._uia_ready = False
            return None

    def _ensure_ocr(self):
        if not self.enable_local_ocr:
            return None
        if self._ocr_engine is not None:
            return self._ocr_engine
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            self._ocr_engine = RapidOCR()
            return self._ocr_engine
        except Exception:
            self.enable_local_ocr = False
            return None

    def inspect_foreground(
        self,
        frame_rect: FrameRect,
        max_elements: int = 36,
        time_budget_ms: float = 42.0,
    ) -> WindowSnapshot:
        """
        Inspect interactive controls of the focused window with bounded BFS traversal (depth up to 8)
        so tabs, buttons, and inputs inside Chrome/Edge/Word/Electron are accurately located
        without blocking the low-latency loop.
        """
        t0 = time.perf_counter()
        hwnd, title, proc_name = get_foreground_window_meta()
        elements: list[UiElementInfo] = []

        if hwnd:
            uia = self._ensure_uia()
            if uia is not None:
                try:
                    root = uia.ElementFromHandle(hwnd)
                    walker = uia.ControlViewWalker
                    seen_keys: set[tuple[str, int, int]] = set()
                    queue: list[tuple[object, int]] = [(root, 0)]
                    visited = 0

                    while queue and len(elements) < max_elements and visited < 220:
                        if (time.perf_counter() - t0) * 1000.0 > time_budget_ms:
                            break
                        node, depth = queue.pop(0)
                        visited += 1
                        if depth > 0:
                            try:
                                ctype_id = int(node.CurrentControlType)
                                if ctype_id in _CONTROL_TYPE_MAP and not node.CurrentIsOffscreen:
                                    name = (node.CurrentName or "").strip()
                                    if name and len(name) <= 64:
                                        br = node.CurrentBoundingRectangle
                                        if (br.right - br.left) >= 6 and (br.bottom - br.top) >= 6:
                                            cx = (br.left + br.right) / 2.0
                                            cy = (br.top + br.bottom) / 2.0
                                            nx, ny = frame_rect.phys_to_norm(cx, cy)
                                            x0, y0 = frame_rect.phys_to_norm(br.left, br.top)
                                            x1, y1 = frame_rect.phys_to_norm(br.right, br.bottom)
                                            dedup = (name.lower(), nx // 8, ny // 8)
                                            if dedup not in seen_keys:
                                                seen_keys.add(dedup)
                                                elements.append(
                                                    UiElementInfo(
                                                        name=name,
                                                        control_type=_CONTROL_TYPE_MAP[ctype_id],
                                                        nx=nx,
                                                        ny=ny,
                                                        bbox_norm=(x0, y0, x1, y1),
                                                    )
                                                )
                            except Exception:
                                pass

                        if depth < 8:
                            try:
                                child = walker.GetFirstChildElement(node)
                                sibling_cap = 0
                                while child and sibling_cap < 32:
                                    if (time.perf_counter() - t0) * 1000.0 > time_budget_ms:
                                        break
                                    queue.append((child, depth + 1))
                                    child = walker.GetNextSiblingElement(child)
                                    sibling_cap += 1
                            except Exception:
                                pass
                except Exception:
                    pass

        fp_src = f"{proc_name}|{title}|" + "|".join(
            f"{e.control_type}:{e.name[:20]}" for e in elements[:12]
        )
        fingerprint = hashlib.sha1(fp_src.encode("utf-8", errors="ignore")).hexdigest()[:16]
        elapsed = (time.perf_counter() - t0) * 1000.0
        return WindowSnapshot(
            title=title,
            process_name=proc_name,
            elements=tuple(elements),
            fingerprint=fingerprint,
            elapsed_ms=elapsed,
        )

    def inspect_taskbar(
        self,
        frame_rect: FrameRect,
        max_elements: int = 24,
        time_budget_ms: float = 28.0,
    ) -> tuple[UiElementInfo, ...]:
        """
        Inspect Windows 10/11 taskbar (`Shell_TrayWnd`) buttons to obtain exact pixel coordinates
        of every pinned/running app icon (Edge, Chrome, Word, MyASUS, etc.).
        """
        if sys.platform != "win32":
            return ()
        t0 = time.perf_counter()
        try:
            hwnd = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None)
        except Exception:
            hwnd = 0
        if not hwnd:
            return ()

        uia = self._ensure_uia()
        if uia is None:
            return ()

        items: list[UiElementInfo] = []
        seen: set[tuple[str, int]] = set()
        min_taskbar_y = frame_rect.top + frame_rect.height * 0.85

        try:
            root = uia.ElementFromHandle(hwnd)
            walker = uia.ControlViewWalker
            queue: list[tuple[object, int]] = [(root, 0)]
            visited = 0

            while queue and len(items) < max_elements and visited < 180:
                if (time.perf_counter() - t0) * 1000.0 > time_budget_ms:
                    break
                node, depth = queue.pop(0)
                visited += 1

                if depth > 0:
                    try:
                        ctype_id = int(node.CurrentControlType)
                        if ctype_id in (50000, 50007, 50011) and not node.CurrentIsOffscreen:
                            name = (node.CurrentName or "").strip()
                            if name and len(name) <= 80:
                                br = node.CurrentBoundingRectangle
                                bw = br.right - br.left
                                bh = br.bottom - br.top
                                if bw >= 12 and bh >= 12 and bw <= 260 and br.top >= min_taskbar_y:
                                    cx = (br.left + br.right) / 2.0
                                    cy = (br.top + br.bottom) / 2.0
                                    nx, ny = frame_rect.phys_to_norm(cx, cy)
                                    x0, y0 = frame_rect.phys_to_norm(br.left, br.top)
                                    x1, y1 = frame_rect.phys_to_norm(br.right, br.bottom)
                                    dedup = (name.lower(), nx // 12)
                                    if dedup not in seen:
                                        seen.add(dedup)
                                        items.append(
                                            UiElementInfo(
                                                name=name,
                                                control_type="TaskbarButton",
                                                nx=nx,
                                                ny=ny,
                                                bbox_norm=(x0, y0, x1, y1),
                                            )
                                        )
                    except Exception:
                        pass

                if depth < 8:
                    try:
                        child = walker.GetFirstChildElement(node)
                        sibling_cap = 0
                        while child and sibling_cap < 40:
                            if (time.perf_counter() - t0) * 1000.0 > time_budget_ms:
                                break
                            queue.append((child, depth + 1))
                            child = walker.GetNextSiblingElement(child)
                            sibling_cap += 1
                    except Exception:
                        pass
        except Exception:
            return ()

        items.sort(key=lambda e: e.nx)
        return tuple(items)

    def resolve_semantic_target(
        self,
        query: str,
        snapshot: WindowSnapshot,
        screenshot_pil=None,
        taskbar_items: tuple[UiElementInfo, ...] = (),
    ) -> Optional[tuple[int, int, str]]:
        """
        Resolve a semantic label like '发送' or 'Edge' into normalized (nx, ny)
        via UIA (foreground + taskbar) first (~0ms on cached snapshot), then optional local OCR.
        """
        q = query.strip().lower()
        if not q:
            return None

        all_elements = list(snapshot.elements) + list(taskbar_items)

        # 1) Exact match in UIA
        for el in all_elements:
            if el.name.strip().lower() == q:
                return el.nx, el.ny, f"UIA:{el.name}"

        # 2) Substring match in UIA (prefer interactive buttons/edits/links over static text)
        best: Optional[UiElementInfo] = None
        for el in all_elements:
            if q in el.name.strip().lower():
                if best is None or (
                    best.control_type == "Text" and el.control_type != "Text"
                ):
                    best = el
        if best is not None:
            return best.nx, best.ny, f"UIA:{best.name}"

        # 3) Optional local RapidOCR (igpu / nvidia profiles)
        if screenshot_pil is not None and self.enable_local_ocr:
            ocr = self._ensure_ocr()
            if ocr is not None:
                try:
                    import numpy as np

                    result, _ = ocr(np.array(screenshot_pil))
                    if result:
                        w, h = screenshot_pil.size
                        for box, text, _score in result:
                            if q in str(text).lower():
                                xs = [p[0] for p in box]
                                ys = [p[1] for p in box]
                                cx = (min(xs) + max(xs)) / 2.0
                                cy = (min(ys) + max(ys)) / 2.0
                                nx = int(round((cx / w) * 1000.0))
                                ny = int(round((cy / h) * 1000.0))
                                return nx, ny, f"OCR:{text}"
                except Exception:
                    pass
        return None
