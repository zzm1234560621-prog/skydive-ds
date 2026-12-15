"""Fast text-only Planner: decomposes multi-step natural language instructions into a fast/deep Checklist."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Literal, Optional

TierKind = Literal["none", "low", "medium", "high"]
StepStatus = Literal["pending", "active", "done", "skipped"]

PLANNER_SYSTEM_PROMPT = """你是 Skydive-DS 的自主任务规划器。请把用户的自然语言桌面任务拆成 1 到 6 个按顺序执行的子步骤，并由你**自己判断**每一步最合适的思考强度标签：
- [none]：简单直觉的界面交互（切软件、打开网页、搜索关键词、点按钮、滑屏、复制粘贴、保存文档、点击试玩等，追求 0.5 秒极速响应）。
- [low]：需要轻度理解/核对/编写紧凑代码的步骤（例如看复杂页面找附件、写精炼 HTML5 小游戏代码、多条件核对）。
- [medium]：需要中等深度设计/推理的复杂编程或排错步骤。
- [high]：极复杂的算法/架构级任务（注意耗时较长，非必要不选）。

【输出规则】
1. 只输出步骤行，每行严格格式：`[none|low|medium|high] 简短步骤描述`。
2. 每步描述精炼（12～28字），保留关键信息（软件名/网站/文件名），严禁输出解释、序号、Markdown 代码块。
3. 【严禁擅自加戏（铁律！）】：严格忠实用户原意！如果用户只说“搜索马斯克”或“打开某某网页”，步骤就只写 `[none] 打开浏览器搜索马斯克`（1 步即可），**严禁擅自追加“点进结果看详情 / 整理要点 / 总结内容”等用户根本没提过的额外要求**！
4. 把“编写游戏/代码并保存”和“打开浏览器点击试玩测试”拆成两步，由你分别决定最合适的思考强度。
"""

REVISE_PLAN_PROMPT = """你是 Skydive-DS 的实时动态任务调整器。
用户在中途通过语音或文字插话修改了要求。你会收到原始总目标、当前任务清单、当前已打开窗口列表和用户最新插话要求。
请只输出调整后的【剩余未完成步骤】，由你自己为每一步判断最合适的思考强度标签：`[none|low|medium|high] 简短步骤描述`（12～28字，严禁解释和代码块）。
【语音纠错与忠实原意铁律】：
1. 用户插话来自语音识别，可能存在轻微同音字/谐音误差（例如“H/意志/爱知”≈Edge，“乱器/队案器”≈浏览器，“垮锁管家/滑索管家”≈华硕管家，“光掉”≈关掉）。务必结合【当前已打开窗口】与上下文还原用户真实意思，**严禁动辄输出“忽略该插话”**！
2. 严格按用户最新要求写步骤，绝不擅自添加“整理要点/点开阅读详情”等未要求动作；若用户表达放弃旧任务改做新事（如“不要去华硕管家，去Edge搜马斯克”），只输出新事对应的 1 条精炼步骤（如 `[none] 打开Edge浏览器搜索马斯克`），丢弃不再需要的旧步骤。
"""


def apply_revised_remaining_steps(plan: TaskPlan, revised_raw: str) -> TaskPlan:
    """Keep all already-completed steps intact and replace active/pending steps with revised plan."""
    done_steps = [s for s in plan.steps if s.status == "done"]
    new_remaining = parse_plan_lines(revised_raw, plan.goal)
    combined: list[PlanStep] = []
    for idx, s in enumerate(done_steps, start=1):
        s.index = idx
        combined.append(s)
    for offset, s in enumerate(new_remaining):
        s.index = len(done_steps) + offset + 1
        s.status = "active" if offset == 0 else "pending"
        combined.append(s)
    plan.steps = combined
    return plan


_MULTI_STEP_HINTS = (
    "然后",
    "接着",
    "再",
    "最后",
    "之后",
    "并",
    "并且",
    "1)",
    "2)",
    "1.",
    "2.",
    "第一步",
    "第二步",
    "先",
)
_LINE_RE = re.compile(
    r"^\s*(?:[-*•]|\d+[.)])?\s*\[(none|low|medium|high|fast|deep)\]\s*(.+?)\s*$",
    re.IGNORECASE,
)


def _normalize_effort_tag(tag: str) -> TierKind:
    t = tag.strip().lower()
    if t in ("none", "low", "medium", "high"):
        return t  # type: ignore[return-value]
    # Backward compatibility if model ever emits legacy fast/deep
    if t == "deep":
        return "low"
    return "none"


@dataclass
class PlanStep:
    index: int
    title: str
    tier: TierKind = "none"
    status: StepStatus = "pending"
    result_note: str = ""


@dataclass
class TaskPlan:
    goal: str
    steps: list[PlanStep] = field(default_factory=list)
    planning_ms: float = 0.0
    used_llm: bool = False

    def current_step(self) -> Optional[PlanStep]:
        for s in self.steps:
            if s.status == "active":
                return s
        for s in self.steps:
            if s.status == "pending":
                s.status = "active"
                return s
        return None

    def advance_current(self, note: str = "") -> Optional[PlanStep]:
        cur = self.current_step()
        if cur is not None:
            cur.status = "done"
            cur.result_note = note
        for s in self.steps:
            if s.status == "pending":
                s.status = "active"
                return s
        return None

    def insert_urgent_step(self, title: str, tier: TierKind = "none") -> PlanStep:
        """Dynamically insert a new prerequisite step right before the current active step (Reflection / Re-planning)."""
        cleaned = title.strip()[:90]
        insert_pos = len(self.steps)
        for i, s in enumerate(self.steps):
            if s.status == "active":
                s.status = "pending"
                insert_pos = i
                break
        new_step = PlanStep(index=insert_pos + 1, title=cleaned, tier=tier, status="active")
        self.steps.insert(insert_pos, new_step)
        for idx, s in enumerate(self.steps, start=1):
            s.index = idx
        return new_step

    def has_remaining_after_current(self) -> bool:
        return any(s.status == "pending" for s in self.steps)

    def all_done(self) -> bool:
        return all(s.status in ("done", "skipped") for s in self.steps)

    def format_for_hud(self) -> str:
        lines: list[str] = []
        for s in self.steps:
            icon = {"done": "✅", "active": "▶", "pending": "○", "skipped": "⏭"}.get(s.status, "○")
            tag = _normalize_effort_tag(s.tier)
            lines.append(f"{icon} {s.index}. {s.title} [{tag}]")
        return "\n".join(lines)

    def format_for_actor_prompt(self) -> str:
        cur = self.current_step()
        lines = ["【任务清单 Checklist】"]
        for s in self.steps:
            mark = {"done": "[已完成]", "active": "[★当前执行]", "pending": "[待办]", "skipped": "[跳过]"}[
                s.status
            ]
            note = f" ({s.result_note})" if s.result_note else ""
            lines.append(f"{s.index}. {mark} {s.title}{note}")
        if cur is not None:
            lines.append(
                f"▶ 你现在只需专注完成第 {cur.index} 步：{cur.title}。"
                f"完成后请输出 `STEP_DONE <简短结果>` 自动进入下一步！"
                if self.has_remaining_after_current()
                else f"▶ 这是最后一步（第 {cur.index} 步）：{cur.title}。亲眼确认完成后输出 `DONE <总结>`。"
            )
        return "\n".join(lines)


def needs_planner(goal: str) -> bool:
    text = goal.strip()
    if len(text) >= 42:
        return True
    return any(h in text for h in _MULTI_STEP_HINTS)


def parse_plan_lines(raw_text: str, goal: str) -> list[PlanStep]:
    steps: list[PlanStep] = []
    for line in raw_text.splitlines():
        m = _LINE_RE.match(line.strip())
        if not m:
            continue
        tier = _normalize_effort_tag(m.group(1))
        title = m.group(2).strip()
        if title:
            steps.append(PlanStep(index=len(steps) + 1, title=title, tier=tier))
        if len(steps) >= 7:
            break
    if not steps:
        steps = [PlanStep(index=1, title=goal.strip()[:80], tier="none")]
    steps[0].status = "active"
    return steps


def build_single_step_plan(goal: str) -> TaskPlan:
    return TaskPlan(
        goal=goal,
        steps=[PlanStep(index=1, title=goal.strip()[:80], tier="none", status="active")],
        planning_ms=0.0,
        used_llm=False,
    )
