"""Lightweight stdio MCP Server exposing Skydive-DS Windows desktop control to external AI agents
(Claude Code, Cursor, Codex, Antigravity, Windsurf, etc.).

Implements Model Context Protocol (JSON-RPC 2.0 over newline-delimited stdio) with zero extra dependencies.
"""

from __future__ import annotations

import json
import sys
from typing import Any, Optional

from .capture import CapturedFrame, ScreenCapturer, enable_dpi_awareness
from .config import AppConfig
from .executor import DesktopExecutor, TakeoverGuard, get_clipboard_text, get_cursor_pos, release_all_modifiers
from .uia import UiElementInfo, WindowsUiaInspector, format_taskbar_prompt

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "skydive-ds", "version": "0.3.0"}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "skydive_screenshot",
        "description": (
            "Capture the Windows desktop (DXGI GPU fastpath with mss fallback) and return a JPEG screenshot "
            "with native pixel coordinate ruler, active window info, foreground UIA controls, and exact "
            "Windows taskbar icon pixel coordinates."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_uia": {
                    "type": "boolean",
                    "description": "Whether to inspect foreground UIA elements & taskbar icon coordinates.",
                    "default": True,
                }
            },
        },
    },
    {
        "name": "skydive_zoom",
        "description": (
            "Capture a high-resolution local zoomed crop around global image pixel (x, y) with global "
            "coordinate grid ticks so tiny icons (e.g., copy buttons, checkboxes) can be aimed with 1px accuracy."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer", "description": "Global image pixel X coordinate to center on."},
                "y": {"type": "integer", "description": "Global image pixel Y coordinate to center on."},
                "radius": {
                    "type": "integer",
                    "description": "Half-width in global image pixels (default 140).",
                    "default": 140,
                },
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "skydive_click",
        "description": "Visibly glide the Windows cursor along a smooth Bezier path and click at global image pixel (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer", "description": "Global image pixel X coordinate."},
                "y": {"type": "integer", "description": "Global image pixel Y coordinate."},
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "default": "left",
                },
                "clicks": {
                    "type": "integer",
                    "enum": [1, 2],
                    "default": 1,
                },
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "skydive_type",
        "description": (
            "Visibly stream-type text into the active Windows window using Win32 KEYEVENTF_UNICODE "
            "(supports Chinese/Unicode natively without IME interference or touching the clipboard)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to type."},
                "press_enter": {
                    "type": "boolean",
                    "description": "Press Enter after typing.",
                    "default": False,
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "skydive_hotkey",
        "description": "Execute a Windows keyboard shortcut (e.g. 'ctrl+c', 'ctrl+v', 'win+d', 'alt+tab') with guaranteed key release.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "combo": {"type": "string", "description": "Key combination like 'ctrl+s' or 'enter'."}
            },
            "required": ["combo"],
        },
    },
    {
        "name": "skydive_scroll",
        "description": "Smoothly scroll the mouse wheel at optional (x, y) coordinates (negative delta scrolls down).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "delta": {"type": "integer", "description": "Scroll wheel delta (e.g. -480 down, +480 up)."},
                "x": {"type": "integer", "description": "Optional global image pixel X."},
                "y": {"type": "integer", "description": "Optional global image pixel Y."},
            },
            "required": ["delta"],
        },
    },
    {
        "name": "skydive_read_clipboard",
        "description": "Read the current Windows clipboard text so you can verify copied content before pasting.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "skydive_list_windows",
        "description": "List open visible Windows applications and exact Windows taskbar icon pixel coordinates.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class McpDesktopRuntime:
    """Lazy-initialized Windows desktop runtime backing the Skydive-DS MCP tools."""

    def __init__(self, cfg: Optional[AppConfig] = None) -> None:
        self.cfg = cfg or AppConfig.load()
        self.capturer = ScreenCapturer(self.cfg.capture)
        self.uia = WindowsUiaInspector(enable_local_ocr=False)
        self.guard = TakeoverGuard(distance_px=self.cfg.execution.takeover_distance_px)
        self.executor = DesktopExecutor(self.cfg.execution, self.guard)
        self._last_frame: Optional[CapturedFrame] = None

    def _ensure_frame_meta(self) -> CapturedFrame:
        if self._last_frame is None:
            self._last_frame = self.capturer.capture()
        return self._last_frame

    def _img_to_phys(self, x: int, y: int) -> tuple[int, int]:
        frame = self._ensure_frame_meta()
        iw, ih = frame.encoded_size
        return frame.rect.img_to_phys(x, y, iw, ih)

    def screenshot(self, include_uia: bool = True) -> list[dict[str, Any]]:
        frame = self.capturer.capture(cursor_phys=get_cursor_pos())
        self._last_frame = frame
        iw, ih = frame.encoded_size
        meta_lines = [
            f"Resolution: {iw}x{ih} | Backend: {frame.backend} | Capture: {frame.capture_ms:.1f}ms ({frame.raw_bytes_len / 1024:.1f}KB)"
        ]
        if include_uia:
            snap = self.uia.inspect_foreground(frame.rect)
            tb_items = self.uia.inspect_taskbar(frame.rect)
            meta_lines.append(snap.to_compact_prompt(img_size=frame.encoded_size))
            tb_prompt = format_taskbar_prompt(tb_items, img_size=frame.encoded_size)
            if tb_prompt:
                meta_lines.append(tb_prompt)

        b64_data = frame.data_uri.split(",", 1)[1] if "," in frame.data_uri else frame.data_uri
        mime = "image/webp" if "image/webp" in frame.data_uri else "image/jpeg"
        return [
            {"type": "image", "data": b64_data, "mimeType": mime},
            {"type": "text", "text": "\n".join(meta_lines)},
        ]

    def zoom(self, x: int, y: int, radius: int = 140) -> list[dict[str, Any]]:
        frame = self._ensure_frame_meta()
        iw, ih = frame.encoded_size
        data_uri, crop_desc = self.capturer.capture_zoom_roi(
            center_x=x,
            center_y=y,
            global_size=(iw, ih),
            radius=max(60, min(320, int(radius))),
            rect=frame.rect,
        )
        b64_data = data_uri.split(",", 1)[1] if "," in data_uri else data_uri
        return [
            {"type": "image", "data": b64_data, "mimeType": "image/jpeg"},
            {"type": "text", "text": crop_desc},
        ]

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> list[dict[str, Any]]:
        px, py = self._img_to_phys(int(x), int(y))
        self.executor.click(px, py, button=button, clicks=int(clicks))
        return [{"type": "text", "text": f"Clicked ({x},{y}) [phys: {px},{py}] button={button} clicks={clicks}"}]

    def type_text(self, text: str, press_enter: bool = False) -> list[dict[str, Any]]:
        self.executor.type_text(str(text))
        if press_enter:
            self.executor.hotkey("enter")
        return [{"type": "text", "text": f"Typed {len(text)} chars (enter={press_enter})"}]

    def hotkey(self, combo: str) -> list[dict[str, Any]]:
        self.executor.hotkey(str(combo))
        return [{"type": "text", "text": f"Pressed hotkey: {combo}"}]

    def scroll(self, delta: int, x: Optional[int] = None, y: Optional[int] = None) -> list[dict[str, Any]]:
        px = py = None
        if x is not None and y is not None:
            px, py = self._img_to_phys(int(x), int(y))
        self.executor.scroll(0, int(delta), px=px, py=py)
        return [{"type": "text", "text": f"Scrolled delta={delta} at ({x},{y})"}]

    def read_clipboard(self) -> list[dict[str, Any]]:
        txt = get_clipboard_text()
        return [{"type": "text", "text": json.dumps({"length": len(txt), "text": txt[:4000]}, ensure_ascii=False)}]

    def list_windows(self) -> list[dict[str, Any]]:
        frame = self._ensure_frame_meta()
        wins = self.executor.list_open_windows()[:24]
        tb: tuple[UiElementInfo, ...] = self.uia.inspect_taskbar(frame.rect)
        lines = ["Open Windows:"]
        for _h, proc, title in wins:
            lines.append(f"- {proc}: {title}")
        tb_prompt = format_taskbar_prompt(tb, img_size=frame.encoded_size)
        if tb_prompt:
            lines.append("")
            lines.append(tb_prompt)
        return [{"type": "text", "text": "\n".join(lines)}]

    def close(self) -> None:
        release_all_modifiers()
        self.capturer.close()


def handle_mcp_request(
    req: dict[str, Any],
    runtime: Any,
) -> Optional[dict[str, Any]]:
    """Process one JSON-RPC 2.0 MCP message. Returns response dict or None for notifications."""
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        try:
            if name == "skydive_screenshot":
                content = runtime.screenshot(include_uia=bool(args.get("include_uia", True)))
            elif name == "skydive_zoom":
                content = runtime.zoom(
                    x=int(args["x"]),
                    y=int(args["y"]),
                    radius=int(args.get("radius", 140)),
                )
            elif name == "skydive_click":
                content = runtime.click(
                    x=int(args["x"]),
                    y=int(args["y"]),
                    button=str(args.get("button", "left")),
                    clicks=int(args.get("clicks", 1)),
                )
            elif name == "skydive_type":
                content = runtime.type_text(
                    text=str(args.get("text", "")),
                    press_enter=bool(args.get("press_enter", False)),
                )
            elif name == "skydive_hotkey":
                content = runtime.hotkey(combo=str(args.get("combo", "")))
            elif name == "skydive_scroll":
                content = runtime.scroll(
                    delta=int(args.get("delta", -480)),
                    x=args.get("x"),
                    y=args.get("y"),
                )
            elif name == "skydive_read_clipboard":
                content = runtime.read_clipboard()
            elif name == "skydive_list_windows":
                content = runtime.list_windows()
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": content, "isError": False},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error executing {name}: {exc}"}],
                    "isError": True,
                },
            }

    if req_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def run_stdio_server() -> int:
    enable_dpi_awareness()
    runtime = McpDesktopRuntime()
    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                sys.stdout.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue

            resp = handle_mcp_request(req, runtime)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        runtime.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(run_stdio_server())
