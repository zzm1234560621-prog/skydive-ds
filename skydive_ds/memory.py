"""4-Layer Desktop Agent Context & Checkpoint Memory (inspired by Manus, Claude Code, and LangGraph).

Layers:
1. Persistent Session Checkpoint (`session_state.json`): root goal, Checklist plan, sticky session ID, pause state.
2. Key-Value Working Scratchpad (`MEM key=value`): retains facts extracted across apps (e.g., homework text from Edge -> Gemini).
3. Structured Action Journal: compact 1-line trajectory per turn so older screenshots can be pruned without losing memory.
4. Rolling Context Compaction: keeps LLM prompt lean & prefix-cache friendly even across 30+ steps.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from .config import APP_DIR
from .planner import PlanStep, TaskPlan

DEFAULT_SESSION_PATH = APP_DIR / "session_state.json"

_RESUME_EXACT = {
    "继续",
    "继续吧",
    "接着",
    "接着做",
    "接着来",
    "继续执行",
    "恢复",
    "好了",
    "弄好了",
    "登好了",
    "登录好了",
    "我登录好了",
    "已登录",
    "下一步",
    "可以了",
    "ok",
    "okay",
    "go",
    "continue",
    "resume",
    "next",
    "done",
}
_RESET_PREFIXES = (
    "新任务",
    "重新开始",
    "忘掉之前",
    "忘了之前",
    "清空上下文",
    "重置任务",
    "关掉上一个",
    "停掉上一个",
    "取消上一个",
    "换个任务",
    "改做",
    "算了",
    "别做了",
    "不用做了",
    "先别做",
    "new task",
    "reset",
)
_RESET_SUBSTRINGS = (
    "关掉上一个",
    "停掉上一个",
    "取消上一个",
    "不要管之前",
    "别管之前",
    "忘掉之前",
    "清空上下文",
    "换个任务",
    "新任务",
)


def classify_user_utterance(text: str, has_unfinished_session: bool) -> str:
    """
    Classify user input into:
    - 'reset_new': explicit new task or no active unfinished session
    - 'resume': continue the paused/active session as-is (e.g., '继续', '登好了')
    - 'steer': redirect / add supplementary guidance to the active unfinished session (e.g., 'Jupiter在Edge')
    """
    cleaned = re.sub(r"[，。！？,.!?\s]+$", "", text.strip())
    low = cleaned.lower()
    if any(low.startswith(p) for p in _RESET_PREFIXES) or any(
        s in low for s in _RESET_SUBSTRINGS
    ):
        return "reset_new"
    if not has_unfinished_session:
        return "reset_new"
    if low in _RESUME_EXACT or any(
        k in low for k in ("登录好", "输完密码", "输好了", "继续执行", "接着做")
    ):
        return "resume"
    # If user gave a brand-new long multi-step goal (>45 chars with explicit sequencing), treat as new task
    if len(cleaned) >= 48 and any(k in cleaned for k in ("帮我先", "按顺序", "第一步")):
        return "reset_new"
    return "steer"


@dataclass
class JournalEntry:
    step: int
    window: str
    summary: str
    timestamp: float = field(default_factory=time.time)


@dataclass
class SessionMemory:
    session_id: str = field(default_factory=lambda: f"ses_{uuid.uuid4().hex[:16]}")
    root_goal: str = ""
    status: str = "idle"  # idle | running | paused_for_human | completed
    plan: Optional[TaskPlan] = None
    scratchpad: dict[str, str] = field(default_factory=dict)
    journal: list[JournalEntry] = field(default_factory=list)
    user_notes: list[str] = field(default_factory=list)
    updated_at: float = field(default_factory=time.time)

    def has_unfinished_plan(self) -> bool:
        return bool(self.root_goal and self.plan is not None and not self.plan.all_done())

    def set_fact(self, key: str, value: str) -> None:
        k = key.strip()[:48]
        v = value.strip()[:800]
        if k and v:
            self.scratchpad[k] = v
            self.updated_at = time.time()

    def add_journal(self, step: int, window: str, summary: str) -> None:
        self.journal.append(JournalEntry(step=step, window=window[:36], summary=summary[:140]))
        # Keep rolling window of last 20 concise journal entries
        if len(self.journal) > 20:
            self.journal = self.journal[-20:]
        self.updated_at = time.time()

    def add_user_note(self, note: str) -> None:
        cleaned = note.strip()
        if cleaned:
            self.user_notes.append(cleaned[:240])
            if len(self.user_notes) > 8:
                self.user_notes = self.user_notes[-8:]
            self.updated_at = time.time()

    def format_context_block(self) -> str:
        """Compact structured working-memory block injected on every turn (stays lean <300 tokens)."""
        parts: list[str] = []
        if self.scratchpad:
            parts.append("【工作记忆 Scratchpad（跨软件记住的关键信息）】")
            for k, v in self.scratchpad.items():
                parts.append(f"- {k}: {v}")
        if self.user_notes:
            parts.append("【用户补充/接管说明】")
            for n in self.user_notes[-4:]:
                parts.append(f"- {n}")
        if self.journal:
            parts.append("【最近操作轨迹】")
            for entry in self.journal[-6:]:
                parts.append(f"- 第{entry.step}轮 [{entry.window}]: {entry.summary}")
        return "\n".join(parts)

    def save(self, path: Path = DEFAULT_SESSION_PATH) -> None:
        try:
            plan_dict = None
            if self.plan is not None:
                plan_dict = {
                    "goal": self.plan.goal,
                    "planning_ms": self.plan.planning_ms,
                    "used_llm": self.plan.used_llm,
                    "steps": [asdict(s) for s in self.plan.steps],
                }
            payload = {
                "session_id": self.session_id,
                "root_goal": self.root_goal,
                "status": self.status,
                "plan": plan_dict,
                "scratchpad": self.scratchpad,
                "journal": [asdict(j) for j in self.journal],
                "user_notes": self.user_notes,
                "updated_at": time.time(),
            }
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    @classmethod
    def load(cls, path: Path = DEFAULT_SESSION_PATH) -> "SessionMemory":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            plan_obj = None
            raw_plan = raw.get("plan")
            if isinstance(raw_plan, dict) and isinstance(raw_plan.get("steps"), list):
                steps = [PlanStep(**s) for s in raw_plan["steps"] if isinstance(s, dict)]
                if steps:
                    plan_obj = TaskPlan(
                        goal=raw_plan.get("goal", raw.get("root_goal", "")),
                        steps=steps,
                        planning_ms=float(raw_plan.get("planning_ms", 0.0)),
                        used_llm=bool(raw_plan.get("used_llm", False)),
                    )
            journal = [
                JournalEntry(**j) for j in (raw.get("journal") or []) if isinstance(j, dict)
            ]
            return cls(
                session_id=raw.get("session_id") or f"ses_{uuid.uuid4().hex[:16]}",
                root_goal=raw.get("root_goal", ""),
                status=raw.get("status", "idle"),
                plan=plan_obj,
                scratchpad=dict(raw.get("scratchpad") or {}),
                journal=journal,
                user_notes=list(raw.get("user_notes") or []),
                updated_at=float(raw.get("updated_at", 0.0)),
            )
        except Exception:
            return cls()


def compact_message_history(
    messages: list[dict[str, Any]],
    max_recent_pairs: int = 4,
) -> list[dict[str, Any]]:
    """
    Rolling context window compaction (Anthropic / Manus pattern):
    Keep only the latest `max_recent_pairs` user+assistant turn pairs in raw chat history;
    earlier turns are already preserved compactly inside SessionMemory.journal + scratchpad!
    Prevents unbounded context growth and keeps TTFT fast even on step 25+.
    """
    max_msgs = max_recent_pairs * 2
    if len(messages) <= max_msgs:
        return messages
    return messages[-max_msgs:]
