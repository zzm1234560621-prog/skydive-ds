"""Unit tests for 100% model-driven reasoning effort selection (no hardcoded keyword heuristics)."""

from skydive_ds.agent import choose_dynamic_reasoning_effort
from skydive_ds.dsl import parse_dsl_line


def test_model_planner_effort_is_obeyed_directly():
    for lvl in ("none", "low", "medium", "high"):
        eff, reason = choose_dynamic_reasoning_effort("none", plan_step_tier=lvl)
        assert eff == lvl
        assert lvl in reason


def test_model_think_override_takes_top_priority():
    eff, reason = choose_dynamic_reasoning_effort(
        "none", plan_step_tier="none", requested_override="medium"
    )
    assert eff == "medium"
    assert "medium" in reason

    eff_down, _ = choose_dynamic_reasoning_effort(
        "none", plan_step_tier="high", requested_override="none"
    )
    assert eff_down == "none"

    act = parse_dsl_line("THINK medium")
    assert act is not None and act.kind == "THINK" and act.args == {"effort": "medium"}
    assert parse_dsl_line("THINK invalid") is None
