"""Unit tests for the Planner-Actor Checklist decomposition and dynamic tier routing."""

from skydive_ds.agent import choose_dynamic_reasoning_effort
from skydive_ds.dsl import parse_dsl_line
from skydive_ds.planner import TaskPlan, apply_revised_remaining_steps, needs_planner, parse_plan_lines


def test_needs_planner_heuristics():
    assert needs_planner("打开记事本") is False
    assert needs_planner("先看Edge里的Jupiter作业，然后打开Chrome里的Gemini，最后桌面写小游戏") is True


def test_parse_plan_and_advance_checklist():
    raw = """
    [none] 切到Edge查看Jupiter今天的英语作业
    [none] 切到Chrome打开Gemini新对话发送并复制回复
    [none] 桌面右键新建Word文档粘贴保存
    [medium] 桌面编写可玩HTML5小游戏代码并保存
    [none] 双击打开小游戏并点击试玩测试
    """
    steps = parse_plan_lines(raw, "测试任务")
    plan = TaskPlan(goal="测试任务", steps=steps)
    assert len(plan.steps) == 5
    assert plan.current_step().index == 1
    assert plan.current_step().tier == "none"
    assert plan.steps[3].tier == "medium"
    assert plan.has_remaining_after_current() is True

    # Model-driven tier routing obeys exact level chosen by Planner
    e_none, _ = choose_dynamic_reasoning_effort("none", plan_step_tier="none")
    e_med, _ = choose_dynamic_reasoning_effort("none", plan_step_tier="medium")
    e_high, _ = choose_dynamic_reasoning_effort("none", plan_step_tier="high")
    assert e_none == "none"
    assert e_med == "medium"
    assert e_high == "high"

    # Advance through steps and verify HUD ticks
    nxt = plan.advance_current("已查看")
    assert nxt.index == 2
    hud = plan.format_for_hud()
    assert "✅ 1." in hud and "▶ 2." in hud and "[medium]" in hud

    # Parse STEP_DONE & INSERT_STEP DSL + dynamic re-planning
    act = parse_dsl_line("STEP_DONE 已保存桌面文档")
    assert act is not None and act.kind == "STEP_DONE" and act.args["text"] == "已保存桌面文档"

    ins = parse_dsl_line("INSERT_STEP 回到Edge打开Jupiter附件查看原文")
    assert ins is not None and ins.kind == "INSERT_STEP"
    added = plan.insert_urgent_step(ins.args["text"])
    assert added.index == 2
    assert plan.current_step().title == "回到Edge打开Jupiter附件查看原文"
    assert len(plan.steps) == 6

    # Dynamic mid-task steering preserves done steps and rewrites remaining steps
    apply_revised_remaining_steps(plan, "[none] 回到桌面右键新建Word文档粘贴保存\n[low] 桌面编写贪吃蛇HTML5小游戏")
    assert plan.steps[0].status == "done"
    assert plan.steps[1].status == "active" and "Word" in plan.steps[1].title
    assert plan.steps[2].status == "pending" and plan.steps[2].tier == "low"
