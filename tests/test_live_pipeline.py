"""Live end-to-end pipeline verification against real OpenCode Go DeepSeek V4.1 Flash."""

from __future__ import annotations

import time
from pathlib import Path

from skydive_ds.agent import choose_dynamic_reasoning_effort
from skydive_ds.capture import ScreenCapturer, enable_dpi_awareness
from skydive_ds.config import APP_DIR, AppConfig
from skydive_ds.executor import DesktopExecutor, TakeoverGuard, resolve_windows_app
from skydive_ds.llm_client import OpenCodeDeepSeekClient
from skydive_ds.uia import WindowsUiaInspector


def main() -> None:
    enable_dpi_awareness()
    cfg = AppConfig.load()
    cli = OpenCodeDeepSeekClient(cfg.api)
    cap = ScreenCapturer(cfg.capture)
    uia = WindowsUiaInspector(enable_local_ocr=False)
    ex = DesktopExecutor(cfg.execution, TakeoverGuard())

    goal = (APP_DIR / "benchmark_task.txt").read_text(encoding="utf-8").strip()
    open_wins = ex.list_open_windows()[:14]
    win_str = ", ".join(f"{p}({t[:22]})" for _h, p, t in open_wins)

    print("=== 1) Live Planner (low) ===")
    plan = cli.plan_task(goal, open_windows_str=win_str)
    print(f"planning_ms={plan.planning_ms:.0f}ms | steps={len(plan.steps)}")
    print(plan.format_for_hud())

    print("\n=== 2) Live Capture + Ruler + UIA ===")
    frame = cap.capture()
    snap = uia.inspect_foreground(frame.rect)
    print(
        f"capture={frame.capture_ms:.1f}ms size={frame.encoded_size} "
        f"bytes={frame.raw_bytes_len/1024:.1f}KB | uia={snap.elapsed_ms:.1f}ms ({len(snap.elements)} elems)"
    )

    print("\n=== 3) Live Actor Step 1 ([fast] -> effort=none) ===")
    cur1 = plan.current_step()
    eff1, reason1 = choose_dynamic_reasoning_effort(
        cfg.api.reasoning_effort,
        goal,
        snap.process_name,
        snap.title,
        0,
        step_index=0,
        plan_step_tier=cur1.tier if cur1 else "fast",
    )
    msg1 = [
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"{plan.format_for_actor_prompt()}\n"
                        f"步骤: 第 1 轮\n"
                        f"当前已打开窗口: {win_str}\n"
                        f"{snap.to_compact_prompt()}\n"
                        "请直接输出极简 DSL 指令行："
                    ),
                },
                {"type": "image_url", "image_url": {"url": frame.data_uri}},
            ],
        }
    ]
    acts1 = []
    tel1 = None
    for act, tel in cli.stream_actions(msg1, reasoning_effort=eff1):
        tel1 = tel
        if act is not None:
            acts1.append(act.raw)
    print(
        f"effort={eff1}({reason1}) ttft={tel1.ttft_ms:.0f}ms total={tel1.total_ms:.0f}ms "
        f"reasoning_chars={tel1.reasoning_chars} actions={acts1}"
    )

    print("\n=== 4) Live Actor Game Coding Step ([deep] -> effort=high) ===")
    deep_step = next((s for s in plan.steps if s.tier == "deep"), None)
    assert deep_step is not None, "Expected a [deep] step in plan!"
    for s in plan.steps:
        if s.index < deep_step.index:
            s.status = "done"
        elif s.index == deep_step.index:
            s.status = "active"
        else:
            s.status = "pending"

    eff_deep, reason_deep = choose_dynamic_reasoning_effort(
        cfg.api.reasoning_effort,
        goal,
        "chrome.exe",
        "Google Chrome",
        0,
        step_index=4,
        plan_step_tier=deep_step.tier,
    )
    msg_game = [
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        f"{plan.format_for_actor_prompt()}\n"
                        "步骤: 第 5 轮\n"
                        "请使用 `WRITE_DESKTOP skydive_game.html <完整单文件HTML5游戏代码，换行用\\n>` "
                        "写出一个精美、可玩、带开始按钮和计分板的 HTML5 Canvas 小游戏，然后输出 `STEP_DONE 已生成桌面小游戏`。"
                    ),
                },
                {"type": "image_url", "image_url": {"url": frame.data_uri}},
            ],
        }
    ]
    acts_game = []
    tel_game = None
    game_html = ""
    for act, tel in cli.stream_actions(msg_game, reasoning_effort=eff_deep):
        tel_game = tel
        if act is not None:
            acts_game.append(act.kind)
            if act.kind == "WRITE_DESKTOP":
                game_html = act.args.get("content", "")
    print(
        f"effort={eff_deep}({reason_deep}) ttft={tel_game.ttft_ms:.0f}ms total={tel_game.total_ms:.0f}ms "
        f"reasoning_chars={tel_game.reasoning_chars} actions={acts_game} html_len={len(game_html)}"
    )
    if game_html:
        out_path = APP_DIR / ".tmp" / "preview_skydive_game.html"
        out_path.write_text(game_html, encoding="utf-8")
        has_canvas = "<canvas" in game_html.lower()
        has_script = "<script" in game_html.lower()
        has_end = "</html>" in game_html.lower()
        print(
            f"Saved preview HTML: {out_path} | canvas={has_canvas} script={has_script} complete_html={has_end}"
        )
    else:
        print("RAW_GAME_TEXT_PREVIEW:", (tel_game.raw_text if tel_game else "")[:400])

    print("\n=== 5) App Resolution & Chrome Focus Check ===")
    for target in ("edge", "msedge https://login.jupitered.com", "chrome https://gemini.google.com/app", "notepad"):
        print(f"  {target} -> {resolve_windows_app(target)}")
    print("  focus chrome ->", ex.focus_window("chrome"))
    cli.close()


if __name__ == "__main__":
    main()
