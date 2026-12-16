"""Unit tests for v0.3 upgrades: DXGI GPU capture, 3K ROI Zoom re-aiming, stdio MCP Server, and streaming STT."""

import numpy as np

from skydive_ds.capture import FrameRect, ScreenCapturer
from skydive_ds.config import CaptureConfig, VoiceConfig
from skydive_ds.dsl import parse_dsl_line
from skydive_ds.mcp_server import TOOL_DEFINITIONS, handle_mcp_request
from skydive_ds.voice import FRAME_SAMPLES, VoiceListener


class _FakeMcpRuntime:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def screenshot(self, include_uia: bool = True):
        self.calls.append(("screenshot", {"include_uia": include_uia}))
        return [{"type": "image", "data": "ZmFrZQ==", "mimeType": "image/jpeg"}, {"type": "text", "text": "ok"}]

    def zoom(self, x: int, y: int, radius: int = 140):
        self.calls.append(("zoom", {"x": x, "y": y, "radius": radius}))
        return [{"type": "image", "data": "em9vbQ==", "mimeType": "image/jpeg"}, {"type": "text", "text": "zoomed"}]

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1):
        self.calls.append(("click", {"x": x, "y": y, "button": button, "clicks": clicks}))
        return [{"type": "text", "text": "clicked"}]

    def type_text(self, text: str, press_enter: bool = False):
        self.calls.append(("type_text", {"text": text, "press_enter": press_enter}))
        return [{"type": "text", "text": "typed"}]

    def hotkey(self, combo: str):
        self.calls.append(("hotkey", {"combo": combo}))
        return [{"type": "text", "text": "hotkey"}]

    def scroll(self, delta: int, x=None, y=None):
        self.calls.append(("scroll", {"delta": delta, "x": x, "y": y}))
        return [{"type": "text", "text": "scrolled"}]

    def read_clipboard(self):
        self.calls.append(("read_clipboard", {}))
        return [{"type": "text", "text": '{"length": 5, "text": "hello"}'}]

    def list_windows(self):
        self.calls.append(("list_windows", {}))
        return [{"type": "text", "text": "Open Windows:\n- msedge.exe: Edge"}]


def test_zoom_dsl_parsing():
    act = parse_dsl_line("ZOOM 520 690")
    assert act is not None and act.kind == "ZOOM"
    assert act.args == {"x": 520, "y": 690, "radius": 140}

    act2 = parse_dsl_line("ZOOM 400 300 95")
    assert act2 is not None and act2.args == {"x": 400, "y": 300, "radius": 95}

    # Clamps overly tiny/huge radius safely
    act3 = parse_dsl_line("ZOOM 400 300 10")
    assert act3 is not None and act3.args["radius"] == 60


def test_roi_zoom_crop_annotates_global_coordinates():
    cap = ScreenCapturer(CaptureConfig(max_width=1152, max_height=720))
    # Synthetic 3K BGRA framebuffer (2880x1800)
    fake_3k = np.full((1800, 2880, 4), 240, dtype=np.uint8)
    data_uri, desc = cap.capture_zoom_roi(
        center_x=520,
        center_y=640,
        global_size=(1152, 720),
        radius=120,
        rect=FrameRect(0, 0, 2880, 1800),
        source_bgra=fake_3k,
    )
    assert data_uri.startswith("data:image/jpeg;base64,")
    assert len(data_uri) > 500
    assert "局部高清放大精瞄图" in desc
    assert "520,640" in desc


def test_mcp_server_protocol_and_all_tools():
    rt = _FakeMcpRuntime()

    init = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, rt)
    assert init is not None and init["result"]["serverInfo"]["name"] == "skydive-ds"

    assert handle_mcp_request({"jsonrpc": "2.0", "method": "notifications/initialized"}, rt) is None

    listed = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, rt)
    names = [t["name"] for t in listed["result"]["tools"]]
    assert len(names) == len(TOOL_DEFINITIONS) == 8
    assert "skydive_screenshot" in names and "skydive_zoom" in names and "skydive_click" in names

    r_shot = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "skydive_screenshot", "arguments": {}}},
        rt,
    )
    assert r_shot["result"]["isError"] is False
    assert r_shot["result"]["content"][0]["type"] == "image"

    r_zoom = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "skydive_zoom", "arguments": {"x": 500, "y": 600, "radius": 100}}},
        rt,
    )
    assert r_zoom["result"]["isError"] is False
    assert ("zoom", {"x": 500, "y": 600, "radius": 100}) in rt.calls

    r_click = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "skydive_click", "arguments": {"x": 620, "y": 778, "button": "left", "clicks": 1}}},
        rt,
    )
    assert r_click["result"]["isError"] is False

    r_err = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "nonexistent_tool", "arguments": {}}},
        rt,
    )
    assert "error" in r_err and r_err["error"]["code"] == -32601


def test_streaming_speculative_stt_emits_live_caption_and_reuses_result():
    class _CountingTx:
        def __init__(self) -> None:
            self.calls = 0

        def transcribe(self, audio_f32: np.ndarray):
            self.calls += 1
            return "去Edge帮我搜马斯克", 125.0, None

    tx = _CountingTx()
    statuses: list[str] = []
    finals: list[str] = []
    cfg = VoiceConfig(vad_energy_threshold=0.014, vad_silence_ms=1000)
    listener = VoiceListener(
        cfg=cfg,
        transcriber=tx,
        on_status=statuses.append,
        on_transcript=lambda t, _ms: finals.append(t),
    )

    # Calibrate ambient floor
    for _ in range(15):
        listener._process_audio_chunk(np.full(FRAME_SAMPLES, 0.005, dtype=np.float32), async_stt=False)

    # Speak 12 frames (360ms)
    for _ in range(12):
        listener._process_audio_chunk(np.full(FRAME_SAMPLES, 0.03, dtype=np.float32), async_stt=False)

    # Simulate speculative partial STT finishing during the 1s pause
    snap = np.concatenate(listener._speech_frames)
    listener._run_partial_stt(listener._utterance_id, snap, listener._speech_frame_count)
    assert tx.calls == 1
    assert any("实时识别: 「去Edge帮我搜马斯克」" in s for s in statuses)

    # Finish 1.05s silence -> MUST reuse speculative result with ZERO extra transcribe() calls!
    for _ in range(36):
        listener._process_audio_chunk(np.full(FRAME_SAMPLES, 0.005, dtype=np.float32), async_stt=False)

    assert tx.calls == 1
    assert finals == ["去Edge帮我搜马斯克"]


def test_global_hotkey_parsing_and_formatting():
    from skydive_ds.hotkeys import (
        MOD_ALT,
        MOD_CONTROL,
        MOD_SHIFT,
        format_hotkey_label,
        parse_hotkey_spec,
        to_pynput_spec,
    )

    assert parse_hotkey_spec("Alt+Space") == (MOD_ALT, 0x20)
    assert parse_hotkey_spec("<alt>+<space>") == (MOD_ALT, 0x20)
    assert parse_hotkey_spec("Ctrl+Shift+Space") == (MOD_CONTROL | MOD_SHIFT, 0x20)
    assert parse_hotkey_spec("Ctrl+Alt+R") == (MOD_CONTROL | MOD_ALT, ord("R"))
    assert parse_hotkey_spec("Ctrl+Alt+F12") == (MOD_CONTROL | MOD_ALT, 0x7B)
    assert parse_hotkey_spec("invalid+key+xyz") is None

    import sys

    assert to_pynput_spec("Ctrl+Shift+Space") == "<ctrl>+<shift>+<space>"
    alt_lbl = "Option" if sys.platform == "darwin" else "Alt"
    assert format_hotkey_label("<ctrl>+<alt>+r") == f"Ctrl+{alt_lbl}+R"
    assert format_hotkey_label("alt+space") == f"{alt_lbl}+Space"


def test_model_shortcut_vk_mapping_and_dsl_prompt():
    from skydive_ds.dsl import SYSTEM_PROMPT, build_system_prompt
    from skydive_ds.executor import _key_to_vk

    for key_name in ("f12", "f5", "f2", "pagedown", "end", "home", "win", "alt", "ctrl", "shift", "plus", "minus"):
        assert _key_to_vk(key_name) is not None, f"Missing VK for {key_name}"

    assert "K ctrl+l" in SYSTEM_PROMPT
    assert "K f12" in SYSTEM_PROMPT
    assert "K alt+left" in SYSTEM_PROMPT
    assert "K ctrl+shift+o" in SYSTEM_PROMPT
    assert "K win+up" in SYSTEM_PROMPT

    prompt_off = build_system_prompt(allow_model_shortcuts=False)
    assert "纯鼠标直观可见模式" in prompt_off
    assert "C 420 62" in prompt_off
    assert "高效快捷键优先法则" not in prompt_off


def test_uia_magnetic_micro_snap_precision_and_safety():
    from skydive_ds.uia import UiElementInfo, WindowSnapshot, snap_click_to_uia

    # 1280x800 screen:
    # - Small Copy button centered at (640, 640), bbox 624..656 x 624..656
    # - Large Canvas/Document container 100..1180 x 100..700 (must NEVER snap!)
    # - Taskbar Edge icon centered at (627, 778), bbox 614..640 x 760..796
    btn_copy = UiElementInfo("复制", "Button", 500, 800, (488, 780, 512, 820))
    big_doc = UiElementInfo("文档", "Document", 500, 500, (80, 125, 920, 875))
    tb_edge = UiElementInfo("Microsoft Edge", "TaskbarButton", 490, 972, (480, 950, 500, 995))
    snap = WindowSnapshot("Gemini", "chrome.exe", (btn_copy, big_doc), "fp", 2.0)

    # 1) Near miss 10px left of small Copy button -> magnetically snaps to exact center (640, 640)!
    sx, sy, name = snap_click_to_uia(614, 640, (1280, 800), snap, taskbar_items=(tb_edge,))
    assert (sx, sy) == (640, 640)
    assert name == "复制"

    # 2) Already inside Copy button -> untouched!
    sx2, sy2, name2 = snap_click_to_uia(635, 638, (1280, 800), snap, taskbar_items=(tb_edge,))
    assert (sx2, sy2) == (635, 638) and name2 is None

    # 3) Near miss 15px left of taskbar Edge icon -> magnetically snaps to exact center (627, 778)!
    sx3, sy3, name3 = snap_click_to_uia(599, 778, (1280, 800), snap, taskbar_items=(tb_edge,))
    assert (sx3, sy3) == (627, 778)
    assert name3 == "Microsoft Edge"

    # 4) Far click inside big document/canvas -> NEVER snaps!
    sx4, sy4, name4 = snap_click_to_uia(300, 300, (1280, 800), snap, taskbar_items=(tb_edge,))
    assert (sx4, sy4) == (300, 300) and name4 is None


def test_bystander_speech_gate_and_wake_word_and_self_correction_escalation():
    from skydive_ds.agent import choose_dynamic_reasoning_effort
    from skydive_ds.voice import check_wake_word, parse_speech_intent_gate_reply

    # Wake word helper
    ok, cmd = check_wake_word("小飞，帮我打开Edge搜马斯克", "小飞,助手,skydive")
    assert ok is True and cmd == "帮我打开Edge搜马斯克"
    ok2, _ = check_wake_word("你这不还得按吗，晚饭吃啥", "小飞,助手,skydive")
    assert ok2 is False

    # Bystander intent gate parser
    assert parse_speech_intent_gate_reply("IGNORE", "臭啊，你才是头皮嗯") is None
    assert parse_speech_intent_gate_reply("CMD: 打开微信搜索儿子丹尼并打开聊天框", "raw") == "打开微信搜索儿子丹尼并打开聊天框"

    # Error / clipboard self-correction reasoning escalation
    eff1, _ = choose_dynamic_reasoning_effort("none", plan_step_tier="none", stagnant_steps=1)
    assert eff1 == "low"
    eff2, _ = choose_dynamic_reasoning_effort("none", plan_step_tier="none", needs_clipboard_verify=True)
    assert eff2 == "low"
    # Normal smooth step stays fast 'none'
    eff3, _ = choose_dynamic_reasoning_effort("none", plan_step_tier="none", stagnant_steps=0)
    assert eff3 == "none"
