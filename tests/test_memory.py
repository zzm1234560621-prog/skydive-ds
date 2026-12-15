"""Unit tests for the 4-layer Agent Context, persistent checkpointing, MEM DSL, and Resume/Steer routing."""

from pathlib import Path

from skydive_ds.dsl import parse_dsl_line
from skydive_ds.memory import SessionMemory, classify_user_utterance, compact_message_history
from skydive_ds.planner import PlanStep, TaskPlan


def test_utterance_classification():
    assert classify_user_utterance("继续", has_unfinished_session=True) == "resume"
    assert classify_user_utterance("我登录好了！", has_unfinished_session=True) == "resume"
    assert classify_user_utterance("Jupiter在Edge", has_unfinished_session=True) == "steer"
    assert classify_user_utterance("新任务：打开记事本", has_unfinished_session=True) == "reset_new"
    assert classify_user_utterance("关掉上一个任务，直接帮我搜马斯克", has_unfinished_session=True) == "reset_new"
    assert classify_user_utterance("算了，帮我搜一下马斯克", has_unfinished_session=True) == "reset_new"
    assert classify_user_utterance("继续", has_unfinished_session=False) == "reset_new"


def test_session_memory_checkpoint_roundtrip(tmp_path: Path):
    ckpt = tmp_path / "session_state.json"
    plan = TaskPlan(
        goal="先看英语作业再喂给Gemini最后写游戏",
        steps=[
            PlanStep(index=1, title="看Edge Jupiter作业", tier="fast", status="done", result_note="已读取"),
            PlanStep(index=2, title="发给Chrome Gemini", tier="fast", status="active"),
            PlanStep(index=3, title="桌面写HTML5小游戏", tier="deep", status="pending"),
        ],
    )
    mem = SessionMemory(root_goal=plan.goal, status="paused_for_human", plan=plan)
    mem.set_fact("英语作业", "Write 150 words about Great Gatsby Ch.4")
    mem.add_journal(1, "msedge.exe", "FOCUS(msedge) ; MEM(英语作业)")
    mem.add_user_note("用户已手动登录 Jupiter")
    mem.save(ckpt)

    reloaded = SessionMemory.load(ckpt)
    assert reloaded.has_unfinished_plan() is True
    assert reloaded.session_id == mem.session_id
    assert reloaded.scratchpad["英语作业"] == "Write 150 words about Great Gatsby Ch.4"
    assert reloaded.plan is not None and reloaded.plan.current_step().index == 2
    block = reloaded.format_context_block()
    assert "工作记忆 Scratchpad" in block
    assert "Great Gatsby" in block
    assert "最近操作轨迹" in block


def test_rolling_history_compaction_and_mem_dsl():
    msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(16)]
    compacted = compact_message_history(msgs, max_recent_pairs=4)
    assert len(compacted) == 8
    assert compacted[0]["content"] == "m8"
    assert compacted[-1]["content"] == "m15"

    act = parse_dsl_line("MEM 英语作业=Read Chapter 5 and write summary")
    assert act is not None and act.kind == "MEM"
    assert act.args == {"key": "英语作业", "value": "Read Chapter 5 and write summary"}


def test_action_loop_circuit_breaker():
    from skydive_ds.agent import action_signature, choose_dynamic_reasoning_effort, detect_action_loop

    a1 = parse_dsl_line("C 855 780")
    a2 = parse_dsl_line("C 852 782")
    s1 = action_signature(a1)
    s2 = action_signature(a2)
    assert s1 == s2  # Within 16px bucket!
    recent = [s1, s2]
    assert detect_action_loop(recent, s1) is True
    assert detect_action_loop(recent, action_signature(parse_dsl_line("C 400 780"))) is False


def test_taskbar_prompt_and_semantic_resolution():
    from skydive_ds.uia import UiElementInfo, WindowSnapshot, WindowsUiaInspector, format_taskbar_prompt

    items = (
        UiElementInfo("华硕管家（MyASUS）", "TaskbarButton", 463, 972, (450, 955, 476, 990)),
        UiElementInfo("Microsoft Edge - 1 个正在运行的窗口", "TaskbarButton", 490, 972, (478, 955, 502, 990)),
    )
    txt = format_taskbar_prompt(items, img_size=(1280, 800))
    assert "底部任务栏图标精准像素坐标" in txt
    assert "Microsoft Edge(已开)=(627,778)" in txt
    assert "华硕管家" in txt

    insp = WindowsUiaInspector(enable_local_ocr=False)
    snap = WindowSnapshot(title="桌面", process_name="explorer.exe", elements=(), fingerprint="x", elapsed_ms=1.0)
    res = insp.resolve_semantic_target("Edge", snap, taskbar_items=items)
    assert res is not None and res[0] == 490 and res[1] == 972
