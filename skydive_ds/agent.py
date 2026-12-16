"""Core Skydive-DS Orchestrator: wires capture, UIA, Skill Cache, OpenCode streaming DSL, executor, overlay, and voice barge-in."""

from __future__ import annotations

import concurrent.futures
import difflib
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from PyQt6.QtCore import QObject, pyqtSignal

from .cache import SkillCache
from .capture import CapturedFrame, ScreenCapturer, compute_frame_diff
from .config import APP_DIR, AppConfig
from .dsl import Action, parse_dsl_line
from .executor import (
    DesktopExecutor,
    TakeoverGuard,
    can_control_desktop_input,
    get_clipboard_text,
    get_cursor_pos,
    release_all_modifiers,
)
from .hardware import HardwareInfo, ProfileTuning, detect_hardware, resolve_profile
from .llm_client import OpenCodeDeepSeekClient, prune_history_images
from .memory import SessionMemory, classify_user_utterance, compact_message_history
from .planner import TaskPlan
from .uia import (
    UiElementInfo,
    WindowSnapshot,
    WindowsUiaInspector,
    format_taskbar_prompt,
    snap_click_to_uia,
)
from .voice import AudioCuePlayer, SpeechTranscriber, VoiceListener, VoiceSpeaker, check_wake_word


def action_signature(act: Action) -> Optional[str]:
    """Bucket coordinate actions within 16px so toggle loops (e.g. clicking DSH 10x) are caught instantly."""
    k = act.kind
    if k in ("C", "DC", "RC"):
        bx = int(act.args.get("x", 0)) // 16
        by = int(act.args.get("y", 0)) // 16
        return f"{k}:{bx},{by}"
    if k in ("K", "FOCUS", "APP"):
        return f"{k}:{str(act.args).lower()}"
    return None


def detect_action_loop(recent_sigs: list[str], current_sig: Optional[str]) -> bool:
    """Return True if the exact same UI action/click already happened >= 2 times in the last 4 turns."""
    if not current_sig:
        return False
    return recent_sigs[-4:].count(current_sig) >= 2


_COPY_STEP_KEYWORDS = ("复制", "copy", "剪贴板", "clipboard")
_AI_ANSWER_KEYWORDS = ("gemini", "chatgpt", "claude", "ai", "回答", "回复", "answer", "reply", "总结")
_NON_AI_SOURCE_HINTS = (
    "jupiter",
    "commonlit",
    "wikipedia",
    "维基百科",
    "winword",
    "notepad",
    "explorer",
)
_AI_REFUSAL_HINTS = (
    "please provide the attached",
    "please share the article",
    "please paste the text",
    "don't have access to the attached",
    "cannot see the attached",
    "请提供附件",
    "请贴出原文",
    "未看到附件",
    "没有看到附件",
    "无法查看附件",
    "请把附件内容发给我",
)


@dataclass(frozen=True)
class ClipboardAudit:
    before_len: int
    after_len: int
    changed: bool
    preview: str
    source_window: str
    suspicious_reasons: tuple[str, ...]
    is_copy_step: bool
    block_step_done: bool
    feedback_line: str


def format_clipboard_preview(text: str, head: int = 280, tail: int = 140) -> str:
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if not clean:
        return "(空)"
    if len(clean) <= head + tail + 12:
        return clean
    return f"{clean[:head]} ... {clean[-tail:]}"


def is_copy_like_step(step_title: str) -> bool:
    low = (step_title or "").lower()
    return any(k in low for k in _COPY_STEP_KEYWORDS)


def _text_overlap_ratio(a: str, b: str) -> float:
    na = re.sub(r"\s+", " ", (a or "")).strip().lower()
    nb = re.sub(r"\s+", " ", (b or "")).strip().lower()
    if not na or not nb:
        return 0.0
    if len(na) >= 18 and len(nb) >= 18:
        if na in nb or nb in na:
            shorter = min(len(na), len(nb))
            longer = max(len(na), len(nb))
            if shorter / max(1, longer) >= 0.65:
                return 0.95
    return difflib.SequenceMatcher(None, na[:450], nb[:450]).ratio()


def audit_clipboard_state(
    before_text: str,
    after_text: str,
    current_step_title: str = "",
    active_window: str = "",
    clipboard_source_window: str = "",
    recent_typed_texts: Optional[list[str]] = None,
    had_copy_action: bool = False,
    step_clipboard_updated: bool = False,
    step_clipboard_shown: bool = False,
    block_count: int = 0,
) -> ClipboardAudit:
    """
    Verify clipboard delta & provenance so the model ALWAYS sees what it actually copied
    and never blindly advances STEP_DONE on a misclick, stale clipboard, own prompt, or non-AI page.
    """
    changed = after_text != before_text
    after_stripped = (after_text or "").strip()
    is_copy_step = is_copy_like_step(current_step_title)
    expects_ai_answer = is_copy_step and any(
        k in (current_step_title or "").lower() for k in _AI_ANSWER_KEYWORDS
    )
    effective_source = (
        active_window
        if changed
        else (clipboard_source_window or "运行前已有/未知来源")
    )
    preview = format_clipboard_preview(after_text)
    suspicious: list[str] = []

    if is_copy_step and not changed and not step_clipboard_updated:
        suspicious.append("剪贴板完全未变化（可能未点中复制按钮，或AI尚未生成完毕）")

    if (is_copy_step or had_copy_action) and not after_stripped:
        suspicious.append("当前剪贴板为空，没有任何可粘贴的文字")

    if expects_ai_answer and after_stripped:
        if after_stripped.startswith(("http://", "https://")) and "\n" not in after_stripped:
            suspicious.append(f"复制到的仅是一个网址链接({len(after_stripped)}字)，不是AI生成的回答")
        elif len(after_stripped) < 25:
            suspicious.append(f"复制内容过短({len(after_stripped)}字)，不像AI生成的完整回答")

    if after_stripped and len(after_stripped) >= 18 and recent_typed_texts:
        for typed in reversed(recent_typed_texts[-8:]):
            if len(typed.strip()) < 18:
                continue
            if _text_overlap_ratio(after_stripped, typed) >= 0.72:
                suspicious.append(
                    "剪贴板内容与你刚才自己输入发送的提问高度重合（疑似误复制了用户提问而非AI生成的回答！）"
                )
                break

    if expects_ai_answer and effective_source:
        src_low = effective_source.lower()
        if any(bad in src_low for bad in _NON_AI_SOURCE_HINTS) and "gemini" not in src_low:
            suspicious.append(
                f"剪贴板来源窗口为 [{effective_source}]，不像 AI(Gemini) 回答页面，疑似复制错了原文或其它网页"
            )

    if is_copy_step and after_stripped:
        low_after = after_stripped.lower()
        if any(hint in low_after for hint in _AI_REFUSAL_HINTS):
            suspicious.append(
                "剪贴板里是 AI 提示「缺少附件/原文」的拒答内容，不是完成后的回答！请用 INSERT_STEP 补看附件"
            )

    # Decide whether to intercept STEP_DONE on a copy step
    block_step_done = False
    if is_copy_step:
        if not after_stripped:
            block_step_done = True
        elif not changed and not step_clipboard_updated:
            # Allow escape only if already shown to model & blocked >= 2 times with substantial content
            block_step_done = not (block_count >= 2 and step_clipboard_shown and len(after_stripped) >= 40)
        elif suspicious and (changed or not step_clipboard_shown):
            block_step_done = True
        elif changed and not step_clipboard_shown:
            # Hold 1 fast verification turn (~0.5s) when model combo'd Click-Copy + STEP_DONE in same turn
            # so DeepSeek actually reads the clipboard preview before advancing to Word!
            block_step_done = True

    if suspicious:
        warn_str = "；".join(suspicious)
        feedback_line = (
            f"⚠ 剪贴板异常校验: {warn_str}。"
            f"当前剪贴板来源 [{effective_source}]，共 {len(after_stripped)} 字，预览: 「{preview}」"
        )
    elif changed:
        feedback_line = (
            f"📋 剪贴板已更新 (来源 [{effective_source}]，共 {len(after_stripped)} 字): 「{preview}」"
            " —— 请核对确认为目标 AI 生成的回答再进入下一步！"
        )
    else:
        feedback_line = (
            f"📋 剪贴板未变化 (来源 [{effective_source}]，共 {len(after_stripped)} 字): 「{preview}」"
        )

    return ClipboardAudit(
        before_len=len((before_text or "").strip()),
        after_len=len(after_stripped),
        changed=changed,
        preview=preview,
        source_window=effective_source,
        suspicious_reasons=tuple(suspicious),
        is_copy_step=is_copy_step,
        block_step_done=block_step_done,
        feedback_line=feedback_line,
    )


def choose_dynamic_reasoning_effort(
    base_effort: str,
    goal: str = "",
    window_proc: str = "",
    window_title: str = "",
    stagnant_steps: int = 0,
    step_index: int = 0,
    plan_step_tier: Optional[str] = None,
    requested_override: Optional[str] = None,
    loop_detected: bool = False,
    needs_clipboard_verify: bool = False,
) -> tuple[str, str]:
    """
    Model-driven reasoning effort selection with runtime error/verification self-correction escalation:
    1. Model's explicit `THINK <none|low|medium|high>` decision takes top priority.
    2. Runtime error / verification safety net: if the previous click stagnated, hit an anti-loop guard,
       or needs semantic clipboard verification (to prevent pasting wrong content!), escalate 'none' -> 'low'
       for that single self-correction turn so DeepSeek actually thinks instead of repeating blind reflexes!
    3. Otherwise follow the exact `[none|low|medium|high]` effort tag chosen by the Planner model.
    4. Otherwise default to `base_effort` ('none').
    """
    if requested_override in ("none", "low", "medium", "high"):
        return requested_override, f"模型自主调整:{requested_override}"

    base_tier = plan_step_tier
    if base_tier == "deep":
        base_tier = "low"
    elif base_tier == "fast":
        base_tier = "none"
    chosen = base_tier if base_tier in ("none", "low", "medium", "high") else (base_effort or "none")

    if chosen == "none":
        if needs_clipboard_verify:
            return "low", "剪贴板内容语义验货:low"
        if loop_detected or stagnant_steps >= 1:
            return "low", "点偏/卡住自动反思纠偏:low"

    if base_tier in ("none", "low", "medium", "high"):
        return base_tier, f"模型规划自选:{base_tier}"

    return chosen, "默认极速"


class SkydiveOrchestrator(QObject):
    """Thread-safe coordinator driving Skydive-DS loops and emitting signals to the PyQt6 UI."""

    sig_busy_changed = pyqtSignal(bool)
    sig_subtitle = pyqtSignal(str)
    sig_latency = pyqtSignal(str)
    sig_profile_label = pyqtSignal(str)
    sig_click_effect = pyqtSignal(int, int, str)
    sig_highlight_effect = pyqtSignal(int, int, str)
    sig_drag_effect = pyqtSignal(int, int, int, int)
    sig_cursor_point = pyqtSignal(int, int)
    sig_cursor_label = pyqtSignal(str)
    sig_app_banner = pyqtSignal(str)
    sig_hud_log = pyqtSignal(str)
    sig_hud_checklist = pyqtSignal(str)
    sig_hud_meta = pyqtSignal(str, int, int)
    sig_can_resume = pyqtSignal(bool)
    sig_task_finished = pyqtSignal(dict)
    sig_mic_level = pyqtSignal(float)
    sig_mic_state = pyqtSignal(bool)
    sig_model_shortcuts_changed = pyqtSignal(bool)

    def __init__(self, cfg: AppConfig, report_path: Optional[Path] = None) -> None:
        super().__init__()
        self.cfg = cfg
        self.report_path = report_path
        self.hw: HardwareInfo = detect_hardware(prefer_cloud=cfg.hardware.prefer_cloud)
        self.tuning: ProfileTuning = resolve_profile(
            cfg.hardware.profile, self.hw, prefer_cloud=cfg.hardware.prefer_cloud
        )

        self._cancel_evt = threading.Event()
        self._busy = False
        self._worker_thread: Optional[threading.Thread] = None
        self._history: list[dict[str, Any]] = []
        self._current_goal: str = ""
        self._lock = threading.Lock()
        self._last_window_label = "桌面"
        self._next_effort_override: Optional[str] = None
        self._recent_typed_texts: list[str] = []
        self._clipboard_last_text: str = ""
        self._clipboard_source_window: str = ""
        self._shown_clipboard_text: Optional[str] = None
        self._step_clipboard_updated: bool = False
        self._clipboard_block_count: int = 0
        self._tracked_step_index: int = -1
        self._turn_clip_before: str = ""
        self._turn_had_copy_action: bool = False
        self._turn_had_paste_action: bool = False
        self._turn_mutated_so_far: bool = False
        self._pending_clipboard_alert: str = ""
        self._last_taskbar_items: tuple[UiElementInfo, ...] = ()
        self._paused_by_barge_in: bool = False
        self._pending_zoom_req: Optional[tuple[int, int, int]] = None
        self._last_click_img_pos: Optional[tuple[int, int]] = None
        # Single-thread COM-safe worker so UIA + Taskbar + OpenWindows run concurrently with screen capture!
        self._uia_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="SkydiveUIA")
        # Always start with a fresh, clean task session whenever Skydive-DS launches!
        self.memory: SessionMemory = SessionMemory()
        self.memory.save()
        self._active_plan: Optional[TaskPlan] = None

        self._init_subsystems()
        self.llm.set_session_id(self.memory.session_id)

    def _init_subsystems(self) -> None:
        self.capturer = ScreenCapturer(self.cfg.capture)
        # Pre-warm DXGI GPU desktop duplication off the hot path
        threading.Thread(target=self.capturer._ensure_dxgi, daemon=True, name="DxgiWarmup").start()
        self.uia = WindowsUiaInspector(enable_local_ocr=self.tuning.enable_local_ocr)
        # Pre-warm Windows UIA COM typelib on the dedicated UIA thread off the hot path
        if self.cfg.execution.enable_uia_fastpath:
            self._uia_pool.submit(self.uia._ensure_uia)
        self.guard = TakeoverGuard(
            distance_px=self.cfg.execution.takeover_distance_px,
            on_takeover=self._on_human_takeover,
        )
        self.guard.start()
        self.executor = DesktopExecutor(
            self.cfg.execution,
            self.guard,
            on_cursor_step=self._on_cursor_step,
        )
        self.cache = SkillCache()
        self.llm = OpenCodeDeepSeekClient(self.cfg.api)

        self.cues = AudioCuePlayer(enabled=self.cfg.voice.play_ui_cues)
        self.speaker = VoiceSpeaker(self.cfg.voice)
        self.transcriber = SpeechTranscriber(self.cfg.voice, self.tuning)
        self.listener = VoiceListener(
            cfg=self.cfg.voice,
            transcriber=self.transcriber,
            on_level=lambda lvl: self.sig_mic_level.emit(lvl),
            on_barge_in=self._on_voice_barge_in,
            on_transcript=self._on_voice_transcript,
            on_status=lambda s: self.sig_subtitle.emit(s),
            is_ai_busy_fn=lambda: self._busy or self.speaker.is_speaking,
            is_speaker_active_fn=lambda: self.speaker.is_speaking_or_cooling()
            or self.cues.is_cooling(),
            on_barge_in_cancelled=self._on_voice_barge_in_cancelled,
        )

    def _on_cursor_step(self, px: int, py: int) -> None:
        self.sig_cursor_point.emit(px, py)
        self.sig_hud_meta.emit(self._last_window_label, px, py)

    def reload_config(self, new_cfg: AppConfig) -> None:
        was_listening = self.listener.is_listening
        self.cancel_active("配置已更新")
        self.listener.stop()
        self.llm.close()
        self.guard.stop()

        self.cfg = new_cfg
        self.cfg.save()
        self.hw = detect_hardware(prefer_cloud=new_cfg.hardware.prefer_cloud)
        self.tuning = resolve_profile(
            new_cfg.hardware.profile, self.hw, prefer_cloud=new_cfg.hardware.prefer_cloud
        )
        self._init_subsystems()
        self.sig_profile_label.emit(self.short_profile_badge())
        self.sig_model_shortcuts_changed.emit(self.cfg.execution.allow_model_shortcuts)
        if was_listening:
            self.toggle_mic()

    def toggle_model_shortcuts(self) -> bool:
        """Toggle whether the AI model prefers fast Windows shortcuts vs pure mouse clicking."""
        new_val = not self.cfg.execution.allow_model_shortcuts
        self.cfg.execution.allow_model_shortcuts = new_val
        self.cfg.save()
        self.sig_model_shortcuts_changed.emit(new_val)
        label = "已开启模型快捷键加速（极速模式）" if new_val else "已关闭模型快捷键（纯鼠标直观操作）"
        self.sig_hud_log.emit(f"⌨ {label}")
        self.sig_subtitle.emit(f"⌨ {label}")
        return new_val

    def short_profile_badge(self) -> str:
        return {
            "cloud": "Cloud-First",
            "igpu": "iGPU 混合",
            "nvidia": "NVIDIA CUDA",
        }.get(self.tuning.name, self.tuning.name)

    def ping_config(self, tmp_cfg: AppConfig) -> tuple[bool, float, str]:
        tmp_client = OpenCodeDeepSeekClient(tmp_cfg.api)
        try:
            return tmp_client.ping_latency()
        finally:
            tmp_client.close()

    def toggle_mic(self) -> None:
        if self.listener.is_listening:
            self.listener.stop()
            self.sig_mic_state.emit(False)
            self.sig_subtitle.emit("麦克风已关闭")
        else:
            ok, msg = self.listener.start()
            self.sig_mic_state.emit(ok)
            self.sig_subtitle.emit(msg)

    def reset_context(self) -> None:
        """Explicitly wipe working memory, Checklist, and session ID to begin a brand-new task."""
        if self._busy:
            self.cancel_active("已停止并清空上下文")
        self._history = []
        self._current_goal = ""
        self._active_plan = None
        self._next_effort_override = None
        self._recent_typed_texts = []
        self._clipboard_source_window = ""
        self._shown_clipboard_text = None
        self._step_clipboard_updated = False
        self._clipboard_block_count = 0
        self._tracked_step_index = -1
        self._pending_clipboard_alert = ""
        self._paused_by_barge_in = False
        new_sid = self.llm.reset_session()
        self.memory = SessionMemory(session_id=new_sid)
        self.memory.save()
        self.sig_hud_checklist.emit("")
        self.sig_can_resume.emit(False)
        self.sig_hud_log.emit("🧹 已清空上下文与任务清单，准备开始新任务")
        self.sig_subtitle.emit("上下文已清空，可以输入全新任务。")

    def resume_active_task(self) -> None:
        if not self.memory.has_unfinished_plan():
            self.sig_subtitle.emit("当前没有可继续的未完成任务。")
            return
        self.submit_instruction("继续", is_redirection=True)

    def submit_instruction(
        self,
        text: str,
        is_redirection: bool = False,
        force_new: bool = False,
        silent_resume: bool = False,
    ) -> None:
        instruction = text.strip()
        if not instruction:
            return
        self._paused_by_barge_in = False

        # Interrupt any running loop cleanly before starting or redirecting
        if self._busy:
            self._cancel_evt.set()
            self.speaker.stop()
            if self._worker_thread and self._worker_thread.is_alive():
                self._worker_thread.join(timeout=1.2)

        self.cues.play("heard")
        self._cancel_evt.clear()

        # Smart 4-layer context routing: preserve Checklist & Scratchpad on '继续'/'登好了'/follow-up!
        has_unfinished = self.memory.has_unfinished_plan()
        intent_mode = (
            "reset_new"
            if force_new
            else (
                "resume"
                if (is_redirection and has_unfinished and classify_user_utterance(instruction, True) == "resume")
                else classify_user_utterance(instruction, has_unfinished)
            )
        )

        resuming_existing = intent_mode in ("resume", "steer") and has_unfinished
        if not resuming_existing:
            self._history = []
            self._current_goal = instruction
            self._active_plan = None
            new_sid = self.llm.reset_session()
            self.memory = SessionMemory(session_id=new_sid, root_goal=instruction, status="running")
            self.memory.save()
            self.sig_hud_log.emit(f"▶ 新任务开始: {instruction[:64]}")
        else:
            self.llm.set_session_id(self.memory.session_id)
            self._current_goal = self.memory.root_goal
            self._active_plan = self.memory.plan
            self.memory.status = "running"
            if intent_mode == "resume":
                if not silent_resume:
                    self.memory.add_user_note(
                        f"用户已完成手动操作并指示「{instruction}」，请观察最新画面继续完成当前 Checklist 剩余步骤。"
                    )
                self.sig_hud_log.emit(
                    "▶ 已过滤环境杂音，自动恢复任务继续执行"
                    if silent_resume
                    else f"▶ 无缝恢复任务 (保留完整上下文与清单): {instruction}"
                )
            else:
                self.memory.add_user_note(f"用户补充/调整指示: {instruction}")
                self.sig_hud_log.emit(f"🔁 收到插话调整，正在极速动态重排清单: {instruction[:48]}")
                if self.memory.plan is not None:
                    open_wins_now = self.executor.list_open_windows()[:12]
                    win_hint = ", ".join(f"{p}({t[:20]})" for _h, p, t in open_wins_now)
                    revised_plan, rev_ms = self.llm.revise_plan(
                        self.memory.plan, instruction, open_windows_str=win_hint
                    )
                    self.memory.plan = revised_plan
                    self._active_plan = revised_plan
                    self.sig_hud_checklist.emit(revised_plan.format_for_hud())
                    self.sig_hud_log.emit(f"📋 清单已动态更新 ({rev_ms:.0f}ms)")
                    self.sig_app_banner.emit("🔁 已按你的新指示动态调整任务")
            self.memory.save()

        self._busy = True
        self.sig_busy_changed.emit(True)
        self.sig_can_resume.emit(False)
        self.sig_subtitle.emit(
            f"▶ 继续: {self._current_goal[:44]}…" if resuming_existing else f"▶ {instruction}"
        )

        self._worker_thread = threading.Thread(
            target=self._run_task_worker,
            args=(instruction, resuming_existing),
            daemon=True,
            name="SkydiveAgent",
        )
        self._worker_thread.start()

    def cancel_active(self, reason: str = "已停止") -> None:
        self._paused_by_barge_in = False
        self._cancel_evt.set()
        self.guard.disarm()
        release_all_modifiers()
        self.speaker.stop()
        self._busy = False
        if self.memory.has_unfinished_plan():
            self.memory.status = "paused_for_human"
            self.memory.save()
        self.sig_busy_changed.emit(False)
        self.sig_can_resume.emit(self.memory.has_unfinished_plan())
        self.sig_subtitle.emit(
            f"⏹ {reason}（上下文已保留，点「▶ 继续」或输入「继续」即可接着做）"
            if self.memory.has_unfinished_plan()
            else f"⏹ {reason}"
        )

    def _on_human_takeover(self, reason: str) -> None:
        self._paused_by_barge_in = False
        self._cancel_evt.set()
        release_all_modifiers()
        self.speaker.stop()
        self.cues.play("takeover")
        self._busy = False
        if self.memory.has_unfinished_plan():
            self.memory.status = "paused_for_human"
            self.memory.add_journal(
                len(self.memory.journal) + 1, self._last_window_label, f"用户手动接管({reason})"
            )
            self.memory.save()
        self.sig_busy_changed.emit(False)
        self.sig_can_resume.emit(self.memory.has_unfinished_plan())
        self.sig_subtitle.emit(
            f"✋ {reason}（操作完后点「▶ 继续」或说「继续」即可无缝续跑）"
            if self.memory.has_unfinished_plan()
            else f"✋ {reason}"
        )

    def _on_voice_barge_in(self) -> None:
        if self._busy:
            self._paused_by_barge_in = True
        self._cancel_evt.set()
        self.guard.disarm()
        release_all_modifiers()
        self.speaker.stop()
        self.sig_hud_log.emit("🎤 检测到实时语音插话 → 瞬间暂停当前动作，等待你的新指示…")
        self.sig_app_banner.emit("🎤 正在听你插话…")
        self.sig_subtitle.emit("🎤 检测到插话，已暂停当前操作，正在听你说…")

    def _on_voice_barge_in_cancelled(self) -> None:
        """False-alarm barge-in (filtered ambient noise): automatically resume the paused task!"""
        if not self._paused_by_barge_in:
            return
        self._paused_by_barge_in = False
        if self.memory.has_unfinished_plan():
            self.sig_hud_log.emit("🎤 过滤环境杂音 → 自动恢复上一个任务继续执行…")
            self.sig_app_banner.emit("▶ 忽略杂音，继续执行")
            self.sig_subtitle.emit("🎤 已过滤环境杂音，自动恢复继续执行…")
            self.submit_instruction("继续", is_redirection=True, silent_resume=True)
        else:
            self.sig_subtitle.emit("🎤 已过滤环境杂音，继续监听中…")

    def _on_voice_transcript(self, text: str, stt_ms: float) -> None:
        self.sig_hud_log.emit(f"🎤 语音识别 ({stt_ms:.0f}ms): 「{text}」")
        self.sig_subtitle.emit(f"🎤 \"{text}\" (识别 {stt_ms:.0f}ms)")
        cleaned = text.strip()

        # Optional strict wake-word filter for noisy multi-person rooms
        if self.cfg.voice.wake_word_enabled:
            is_resume_cmd = (
                self.memory.has_unfinished_plan()
                and classify_user_utterance(cleaned, True) == "resume"
            )
            if not is_resume_cmd:
                matched, after_wake = check_wake_word(cleaned, self.cfg.voice.wake_words)
                if not matched:
                    self.sig_hud_log.emit(f"🔇 未包含唤醒词，忽略旁人语音: 「{cleaned[:36]}」")
                    if self._paused_by_barge_in:
                        self._on_voice_barge_in_cancelled()
                    else:
                        self.sig_subtitle.emit("🔇 未检测到唤醒词，已忽略周围说话")
                    return
                cleaned = after_wake

        # Semantic AI Bystander / Side-Chatter Intent Gate (mirrors OpenAI Skydive!)
        if self.cfg.voice.filter_bystander_speech:
            directed, gate_ms = self.llm.filter_directed_speech(
                cleaned,
                active_goal=self._current_goal,
                has_active_task=self.memory.has_unfinished_plan(),
            )
            if not directed:
                self.sig_hud_log.emit(
                    f"🔇 识别为旁人聊天/非电脑指令 ({gate_ms:.0f}ms)，已忽略: 「{cleaned[:36]}」"
                )
                if self._paused_by_barge_in:
                    self._on_voice_barge_in_cancelled()
                else:
                    self.sig_subtitle.emit("🔇 检测到周围闲聊，已忽略（继续监听中）")
                return
            if directed != cleaned:
                self.sig_hud_log.emit(f"🎯 剥离闲聊，提纯指令 ({gate_ms:.0f}ms): 「{directed}」")
                self.sig_subtitle.emit(f"🎯 指令: \"{directed}\"")
            cleaned = directed

        is_redir = self.memory.has_unfinished_plan() or bool(self._history)
        self.submit_instruction(cleaned, is_redirection=is_redir)

    def shutdown(self) -> None:
        self._cancel_evt.set()
        release_all_modifiers()
        self.listener.stop()
        self.speaker.stop()
        self.guard.stop()
        self.llm.close()
        try:
            self.capturer.close()
        except Exception:
            pass
        try:
            self._uia_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def _check_copy_step_gate(self, cur_step) -> Optional[str]:
        """Return a block summary string if advancing past a copy step should be blocked, else None."""
        if cur_step is None or not is_copy_like_step(cur_step.title):
            return None
        if self._turn_mutated_so_far:
            time.sleep(0.12)
        clip_now = get_clipboard_text()
        shown_matches = (
            self._shown_clipboard_text is not None
            and clip_now == self._shown_clipboard_text
        )
        audit = audit_clipboard_state(
            before_text=self._turn_clip_before,
            after_text=clip_now,
            current_step_title=cur_step.title,
            active_window=self._last_window_label,
            clipboard_source_window=self._clipboard_source_window,
            recent_typed_texts=self._recent_typed_texts,
            had_copy_action=self._turn_had_copy_action or self._turn_mutated_so_far,
            step_clipboard_updated=self._step_clipboard_updated,
            step_clipboard_shown=shown_matches,
            block_count=self._clipboard_block_count,
        )
        if audit.changed:
            self._clipboard_last_text = clip_now
            self._clipboard_source_window = self._last_window_label
            self._step_clipboard_updated = True
        if not audit.block_step_done:
            return None

        self._clipboard_block_count += 1
        if audit.changed and not audit.suspicious_reasons:
            self._pending_clipboard_alert = (
                "🔎 【复制验货拦截】：你在点击复制的同一轮直接输出了 STEP_DONE，系统已暂停推进一轮，请你先核对剪贴板真实内容！\n"
                f"{audit.feedback_line}\n"
                "请确认上述内容确实是 AI(Gemini) 刚刚生成的回答（而不是原文/维基百科/自己的提问/旧内容）："
                "若确认无误，直接输出 `STEP_DONE` 进入下一步；若不是 AI 生成的回答，请立刻切回正确页面重新复制！"
            )
            self.sig_hud_log.emit(
                f"🔎 剪贴板已更新 ({audit.after_len}字)，暂停 STEP_DONE 等待模型验货确认…"
            )
        else:
            self._pending_clipboard_alert = (
                "⛔ 【已拦截 STEP_DONE：复制内容异常或未复制到！】\n"
                f"{audit.feedback_line}\n"
                "严禁带着错误/旧的剪贴板去粘贴！请检查当前标签页是否是真正的 AI 回答、是否已生成完毕，并重新精准点击回答底部的复制图标！"
            )
            self.sig_hud_log.emit(f"🛡 拦截异常 STEP_DONE: {audit.feedback_line[:90]}")
        return f"BLOCKED_STEP_DONE({audit.after_len}字)"

    def _execute_action(
        self,
        action: Action,
        frame: CapturedFrame,
        snapshot: Optional[WindowSnapshot],
    ) -> tuple[bool, bool, str]:
        """
        Execute one parsed DSL action.
        Returns (should_stop_task, did_ui_mutation, summary_note).
        """
        if self._cancel_evt.is_set():
            return True, False, ""

        kind = action.kind
        args = action.args
        cancel_fn = self._cancel_evt.is_set

        if kind == "SAY":
            msg = args.get("text", "")
            if msg:
                self.sig_subtitle.emit(f"💬 {msg}")
                self.sig_cursor_label.emit(msg)
                self.speaker.speak_async(msg)
            return False, False, f"SAY:{msg}"

        if kind == "MEM":
            k = args.get("key", "memo")
            v = args.get("value", "")
            self.memory.set_fact(k, v)
            self.memory.save()
            self.sig_hud_log.emit(f"📝 记住信息: {k} = {v[:48]}")
            return False, False, f"MEM({k})"

        if kind == "THINK":
            lvl = args.get("effort", "none")
            self._next_effort_override = lvl
            self.sig_hud_log.emit(f"🧠 模型请求下轮思考强度 → {lvl}")
            return False, False, f"THINK({lvl})"

        if kind == "INSERT_STEP":
            step_title = args.get("text", "").strip()
            if step_title and self._active_plan is not None:
                inserted = self._active_plan.insert_urgent_step(step_title, tier="none")
                self.memory.plan = self._active_plan
                self.memory.save()
                self.sig_hud_checklist.emit(self._active_plan.format_for_hud())
                self.sig_hud_log.emit(f"🔁 反思重规划 → 插入第{inserted.index}步: {inserted.title}")
                self.sig_app_banner.emit(f"🔁 发现缺漏，插入步骤: {inserted.title[:22]}")
                return False, False, f"INSERT_STEP:{inserted.title}"
            return False, False, f"INSERT_STEP:{step_title}"

        if kind == "STEP_DONE":
            note = args.get("text", "") or "步骤完成"
            if self._active_plan is not None:
                cur = self._active_plan.current_step()
                blocked = self._check_copy_step_gate(cur)
                if blocked:
                    return False, False, blocked

                nxt = self._active_plan.advance_current(note)
                self.sig_hud_checklist.emit(self._active_plan.format_for_hud())
                if cur:
                    self.sig_hud_log.emit(f"✅ 完成第{cur.index}步: {note}")
                if nxt is None:
                    self.sig_subtitle.emit(f"✅ {note}")
                    self.speaker.speak_async(note)
                    self.cues.play("done")
                    return True, False, f"STEP_DONE_ALL:{note}"
                self.sig_hud_log.emit(f"▶ 进入第{nxt.index}步 [{nxt.tier}]: {nxt.title}")
                return False, False, f"STEP_DONE:{note}->NEXT:{nxt.title}"
            return False, False, f"STEP_DONE:{note}"

        if kind == "DONE":
            msg = args.get("text", "") or "任务已完成"
            # Guard against premature DONE when Checklist still has unfinished steps!
            if self._active_plan is not None and self._active_plan.has_remaining_after_current():
                cur = self._active_plan.current_step()
                blocked = self._check_copy_step_gate(cur)
                if blocked:
                    return False, False, blocked
                nxt = self._active_plan.advance_current(msg)
                self.sig_hud_checklist.emit(self._active_plan.format_for_hud())
                self.sig_hud_log.emit(
                    f"🛡 拦截提前 DONE，自动推进到第{nxt.index if nxt else '?'}步: {nxt.title if nxt else ''}"
                )
                return False, False, f"AUTO_ADVANCE:{msg}"
            if self._active_plan is not None:
                self._active_plan.advance_current(msg)
                self.sig_hud_checklist.emit(self._active_plan.format_for_hud())
            self.sig_subtitle.emit(f"✅ {msg}")
            self.speaker.speak_async(msg)
            self.cues.play("done")
            return True, False, f"DONE:{msg}"

        if kind == "ASK":
            msg = args.get("text", "") or "请确认或手动操作后告诉我继续"
            self.memory.status = "paused_for_human"
            self.memory.add_journal(
                len(self.memory.journal) + 1, self._last_window_label, f"暂停等待用户: {msg[:60]}"
            )
            self.memory.save()
            self.sig_subtitle.emit(f"❓ {msg}（完成后点「▶ 继续」或输入「继续」）")
            self.speaker.speak_async(msg)
            return True, False, f"ASK:{msg}"

        if kind == "H":
            iw, ih = frame.encoded_size
            px, py = frame.rect.img_to_phys(args["x"], args["y"], iw, ih)
            self.sig_highlight_effect.emit(px, py, args.get("label", ""))
            return False, False, f"H({args['x']},{args['y']})"

        if kind == "ZOOM":
            zx, zy = int(args["x"]), int(args["y"])
            zr = int(args.get("radius", 140))
            self._pending_zoom_req = (zx, zy, zr)
            iw, ih = frame.encoded_size
            px, py = frame.rect.img_to_phys(zx, zy, iw, ih)
            self.sig_highlight_effect.emit(px, py, "🔍 高清精瞄放大")
            self.sig_hud_log.emit(f"🔍 请求局部高清放大精瞄 ({zx}, {zy}) r={zr}")
            return False, False, f"ZOOM({zx},{zy})"

        if kind == "W":
            raw_ms = int(args.get("ms", 200))
            # Smart W clamp: allow long waits only when waiting for web AI (Gemini/ChatGPT) to finish generating;
            # normal UI actions already use dynamic event-driven wait_for_screen_stable(), so cap dead sleeps at 220ms!
            win_low = self._last_window_label.lower()
            is_ai_web = any(k in win_low for k in ("gemini", "chatgpt", "claude", "deepseek"))
            ms = min(raw_ms, 3500 if is_ai_web else 220)
            end = time.perf_counter() + ms / 1000.0
            while time.perf_counter() < end and not cancel_fn():
                time.sleep(0.02)
            return False, False, f"W({ms}ms)"

        if kind in ("C", "DC", "RC", "M"):
            iw, ih = frame.encoded_size
            ix, iy = int(args["x"]), int(args["y"])
            snap_note = ""
            if kind in ("C", "DC", "RC") and self.cfg.execution.enable_uia_fastpath:
                sx, sy, snapped_name = snap_click_to_uia(
                    ix,
                    iy,
                    (iw, ih),
                    snapshot,
                    taskbar_items=self._last_taskbar_items,
                )
                if snapped_name is not None:
                    self.sig_hud_log.emit(
                        f"🧲 UIA微吸附 [{snapped_name}]: ({ix},{iy}) → ({sx},{sy})"
                    )
                    ix, iy = sx, sy
                    snap_note = f"[吸附:{snapped_name}]"
            px, py = frame.rect.img_to_phys(ix, iy, iw, ih)
            if kind == "M":
                self.sig_hud_log.emit(f"🖱 移动鼠标 → ({px}, {py})")
                self.executor.move_to(px, py, cancel_check=cancel_fn)
                return False, False, f"M({ix},{iy})"
            btn = "right" if kind == "RC" else "left"
            clicks = 2 if kind == "DC" else 1
            label = "双击" if kind == "DC" else ("右键" if kind == "RC" else "点击")
            self.sig_hud_log.emit(f"🖱 {label} ({px}, {py}) [图:{ix},{iy}]{snap_note}")
            self.sig_click_effect.emit(px, py, label)
            self.cues.play("click")
            self._last_click_img_pos = (ix, iy)
            self.executor.click(px, py, button=btn, clicks=clicks, cancel_check=cancel_fn)
            return False, True, f"{kind}({ix},{iy}){snap_note}"

        if kind == "D":
            iw, ih = frame.encoded_size
            x1, y1 = frame.rect.img_to_phys(args["x1"], args["y1"], iw, ih)
            x2, y2 = frame.rect.img_to_phys(args["x2"], args["y2"], iw, ih)
            self.sig_hud_log.emit(f"🖱 拖拽 ({x1},{y1}) → ({x2},{y2})")
            self.sig_drag_effect.emit(x1, y1, x2, y2)
            self.executor.drag(x1, y1, x2, y2, cancel_check=cancel_fn)
            return False, True, f"D({args['x1']},{args['y1']}->{args['x2']},{args['y2']})"

        if kind == "U":
            query = args.get("query", "")
            if snapshot is not None:
                resolved = self.uia.resolve_semantic_target(
                    query, snapshot, taskbar_items=self._last_taskbar_items
                )
                if resolved is not None:
                    nx, ny, tag = resolved
                    px, py = frame.rect.norm_to_phys(nx, ny)
                    self.sig_hud_log.emit(f"🎯 UIA 速点 {tag} ({px}, {py})")
                    self.sig_click_effect.emit(px, py, tag)
                    self.cues.play("click")
                    self.executor.click(px, py, cancel_check=cancel_fn)
                    return False, True, f"U({tag})"
            self.sig_hud_log.emit(f"⚠ UIA 未找到: {query}")
            return False, False, f"U_MISS({query})"

        if kind == "T":
            txt = args.get("text", "")
            self.sig_hud_log.emit(f"⌨ 流式输入 ({len(txt)}字): {txt[:28]}")
            self.sig_cursor_label.emit("正在流式输入…")
            if len(txt.strip()) >= 18:
                self._recent_typed_texts.append(txt.strip()[:600])
                if len(self._recent_typed_texts) > 8:
                    self._recent_typed_texts = self._recent_typed_texts[-8:]
            self.executor.type_text(txt, cancel_check=cancel_fn)
            return False, True, f"T({txt[:12]})"

        if kind == "K":
            combo = args.get("combo", "")
            low_combo = combo.strip().lower().replace(" ", "")
            if low_combo in ("ctrl+c", "control+c", "ctrl+insert"):
                self._turn_had_copy_action = True
            elif low_combo in ("ctrl+v", "control+v", "shift+insert"):
                self._turn_had_paste_action = True
            self.sig_hud_log.emit(f"⌨ 快捷键: {combo}")
            self.executor.hotkey(combo)
            return False, True, f"K({combo})"

        if kind == "S":
            px = py = None
            if "x" in args and "y" in args:
                iw, ih = frame.encoded_size
                px, py = frame.rect.img_to_phys(args["x"], args["y"], iw, ih)
            else:
                px, py = get_cursor_pos()
            delta = int(args.get("delta", -480))
            direction = "向上滑动" if delta > 0 else "向下滑动"
            self.sig_hud_log.emit(f"🖱 {direction} ({delta}) @ ({px}, {py})")
            self.sig_cursor_label.emit(direction)
            self.sig_highlight_effect.emit(px, py, f"↕ {direction}")
            self.executor.scroll(0, delta, px=px, py=py, cancel_check=cancel_fn)
            return False, True, f"S({delta})"

        if kind == "APP":
            target = args.get("target", "")
            ok, detail = self.executor.launch_app(target)
            self.sig_hud_log.emit(
                f"🚀 打开软件/网址 ({target}): {'成功 → ' + detail if ok else '失败 · ' + detail}"
            )
            if ok:
                self.sig_app_banner.emit(f"🚀 已打开: {target}")
            return False, ok, f"APP({target})={'OK' if ok else 'FAIL:' + detail}"

        if kind == "FOCUS":
            target = args.get("target", "")
            ok, detail = self.executor.focus_window(target)
            if not ok:
                # Auto-launch if user/model wanted to focus an app like edge/chrome/notepad that wasn't open yet!
                low_t = target.strip().lower()
                if low_t in ("edge", "msedge", "chrome", "notepad", "记事本"):
                    ok, detail = self.executor.launch_app(target)
                    self.sig_hud_log.emit(
                        f"🚀 未检测到 {target} 窗口，已自动启动: {'成功' if ok else '失败'}"
                    )
                    if ok:
                        self.sig_app_banner.emit(f"🚀 已启动: {target}")
                    return False, ok, f"FOCUS_AUTO_LAUNCH({target})={'OK' if ok else 'FAIL'}"
            self.sig_hud_log.emit(f"🪟 切换窗口 ({target}): {'成功 → ' + detail if ok else '失败 · ' + detail}")
            if ok:
                self.sig_app_banner.emit(f"🪟 已切换到: {detail}")
                self.sig_cursor_label.emit(f"切换 {target}")
            return False, ok, f"FOCUS({target})={'OK:' + detail if ok else 'FAIL:' + detail}"

        if kind == "SAVE_CLIPBOARD":
            fname = args.get("filename", "skydive_output.txt")
            ok, detail = self.executor.save_clipboard_to_desktop(fname, open_in_notepad=True)
            self.sig_hud_log.emit(f"💾 保存剪贴板到桌面 ({fname}): {'成功 → ' + detail if ok else '失败 · ' + detail}")
            if ok:
                self.sig_app_banner.emit(f"💾 已保存到桌面: {fname}")
            return False, ok, f"SAVE_CLIPBOARD({fname})={'OK:' + detail if ok else 'FAIL:' + detail}"

        if kind == "WRITE_DESKTOP":
            fname = args.get("filename", "skydive_file.html")
            content = args.get("content", "")
            ok, detail = self.executor.write_desktop_file(fname, content)
            self.sig_hud_log.emit(f"💾 写入桌面文件 ({fname}): {'成功 → ' + detail if ok else '失败 · ' + detail}")
            if ok:
                self.sig_app_banner.emit(f"💾 已创建桌面文件: {fname}")
            return False, ok, f"WRITE_DESKTOP({fname})={'OK:' + detail if ok else 'FAIL:' + detail}"

        return False, False, ""

    def _run_task_worker(self, latest_instruction: str, is_redirection: bool) -> None:
        if not can_control_desktop_input():
            self.sig_hud_log.emit("⚠ 提示：检测到当前窗口可能权限受限，若键鼠无响应请右键以管理员身份运行。")

        self.guard.arm()
        stagnant_steps = 0
        prev_thumb = None
        first_step_fp = ""
        recorded_first_turn_lines: list[str] = []
        last_action_feedback = ""
        recent_action_sigs: list[str] = []
        loop_warning_text = ""
        loop_active = False
        task_t0 = time.perf_counter()
        step_reports: list[dict[str, Any]] = []
        finish_status = "completed"

        self._debug_log_path = APP_DIR / "skydive_debug.log"
        try:
            self._debug_log_path.write_text(
                f"=== Skydive-DS Run {time.strftime('%Y-%m-%d %H:%M:%S')} ===\nGoal: {self._current_goal}\n",
                encoding="utf-8",
            )
        except Exception:
            pass

        def _dlog(msg: str) -> None:
            try:
                with self._debug_log_path.open("a", encoding="utf-8") as fh:
                    fh.write(f"[{time.perf_counter() - task_t0:6.2f}s] {msg}\n")
            except Exception:
                pass

        # Stage 0: Reuse persisted Checklist when resuming, or run fast text-only Planner for a new task
        open_wins_init = self.executor.list_open_windows()[:14]
        win_list_init = ", ".join(f"{p}({t[:22]})" for _h, p, t in open_wins_init)
        _dlog(f"OpenWindowsInit (resuming={is_redirection}): {win_list_init}")
        if is_redirection and self.memory.plan is not None:
            plan = self.memory.plan
            self._active_plan = plan
            self.sig_hud_checklist.emit(plan.format_for_hud())
            cur_s = plan.current_step()
            self.sig_hud_log.emit(
                f"♻ 已恢复上次任务清单（当前第 {cur_s.index if cur_s else '?'} / {len(plan.steps)} 步 · 记忆 {len(self.memory.scratchpad)} 条）"
            )
            _dlog(f"Resumed Plan at step {cur_s.index if cur_s else 'done'}: {plan.format_for_hud()}")
        else:
            self.sig_hud_log.emit("🧭 极速纯文本规划任务清单 (low)...")
            plan = self.llm.plan_task(self._current_goal, open_windows_str=win_list_init)
            self._active_plan = plan
            self.memory.plan = plan
            self.memory.save()
            self.sig_hud_checklist.emit(plan.format_for_hud())
            _dlog(f"Plan ({plan.planning_ms:.0f}ms): " + " | ".join(f"[{s.tier}]{s.title}" for s in plan.steps))
            if plan.used_llm:
                self.sig_hud_log.emit(
                    f"📋 清单就绪 ({len(plan.steps)} 步 · 规划耗时 {plan.planning_ms:.0f}ms)"
                )
            else:
                self.sig_hud_log.emit(f"📋 单步直达 ({plan.steps[0].tier})")

        self._clipboard_last_text = get_clipboard_text()
        self._pending_zoom_req = None
        self._last_click_img_pos = None
        if not is_redirection:
            self._recent_typed_texts = []
            self._clipboard_source_window = ""
            self._shown_clipboard_text = None
            self._step_clipboard_updated = False
            self._clipboard_block_count = 0
            self._tracked_step_index = -1
            self._pending_clipboard_alert = ""

        try:
            for step in range(self.cfg.execution.max_steps_per_task):
                if self._cancel_evt.is_set():
                    finish_status = "cancelled_or_takeover"
                    break

                turn_start = time.perf_counter()
                # Run UIA + Taskbar + OpenWindows on the dedicated COM thread IN PARALLEL with screen capture!
                pre_rect = self.capturer.get_capture_rect()

                def _gather_uia_and_windows(rect_arg):
                    snap = None
                    tb: tuple[UiElementInfo, ...] = ()
                    if self.cfg.execution.enable_uia_fastpath:
                        snap = self.uia.inspect_foreground(rect_arg)
                        tb = self.uia.inspect_taskbar(rect_arg)
                    wins = self.executor.list_open_windows()[:16]
                    return snap, tb, wins

                cur_cursor_phys = get_cursor_pos()
                uia_future = self._uia_pool.submit(_gather_uia_and_windows, pre_rect)
                frame = self.capturer.capture(
                    max_width=min(self.cfg.capture.max_width, self.tuning.capture_max_width),
                    max_height=min(self.cfg.capture.max_height, self.tuning.capture_max_height),
                    cursor_phys=cur_cursor_phys,
                )
                snapshot, taskbar_items, open_wins = uia_future.result()
                self._last_taskbar_items = taskbar_items

                win_label = (
                    f"{snapshot.process_name} · {snapshot.title[:24]}"
                    if snapshot and snapshot.process_name
                    else "桌面"
                )
                if win_label != self._last_window_label:
                    self._last_window_label = win_label
                    self.sig_hud_log.emit(f"🪟 切换窗口: {win_label}")
                cx, cy = get_cursor_pos()
                self.sig_hud_meta.emit(win_label, cx, cy)
                self.sig_hud_log.emit(
                    f"📷 第{step + 1}轮抓屏[{frame.backend}] {frame.capture_ms:.0f}ms ({frame.raw_bytes_len / 1024:.0f}KB) · 请求 DeepSeek…"
                )

                if step == 0 and snapshot is not None:
                    first_step_fp = snapshot.fingerprint

                # Check stagnation for dynamic reasoning escalation
                if prev_thumb is not None:
                    diff = compute_frame_diff(prev_thumb, frame.thumbnail)
                    if diff < self.cfg.capture.stable_diff_threshold * 0.7:
                        stagnant_steps += 1
                    else:
                        stagnant_steps = 0
                prev_thumb = frame.thumbnail

                # Fast-path 1: 0ms Cloud Latency Skill Cache on step 0
                if (
                    step == 0
                    and not is_redirection
                    and self.cfg.execution.enable_skill_cache
                    and snapshot is not None
                ):
                    cached_lines = self.cache.lookup(latest_instruction, snapshot.fingerprint)
                    if cached_lines:
                        self.sig_latency.emit(
                            f"⚡ 技能缓存命中 · 0ms 云端 · 抓屏 {frame.capture_ms:.0f}ms"
                        )
                        cache_mutated = False
                        for line in cached_lines:
                            act = parse_dsl_line(line)
                            if act:
                                stop_now, mutated, _ = self._execute_action(act, frame, snapshot)
                                cache_mutated = cache_mutated or mutated
                                if stop_now or self._cancel_evt.is_set():
                                    break
                        if cache_mutated and not self._cancel_evt.is_set():
                            wait_ms = self.capturer.wait_for_screen_stable(
                                frame.thumbnail,
                                frame.rect,
                                poll_fps=self.tuning.diff_fps,
                                cancel_check=self._cancel_evt.is_set,
                            )
                            post_thumb, _ = self.capturer.grab_thumbnail(frame.rect)
                            if compute_frame_diff(frame.thumbnail, post_thumb) < self.cfg.capture.stable_diff_threshold:
                                # Cache stale -> invalidate and fall through to DeepSeek
                                self.cache.mark_failure(latest_instruction, snapshot.fingerprint)
                            else:
                                self.sig_subtitle.emit(
                                    f"⚡ 已用本地缓存极速完成首步操作（稳定 {wait_ms:.0f}ms）"
                                )
                                continue

                # Build compact multimodal user turn with Checklist, live open windows & previous action feedback
                uia_text = (
                    snapshot.to_compact_prompt(max_items=32, img_size=frame.encoded_size)
                    if snapshot
                    else ""
                )
                taskbar_text = format_taskbar_prompt(taskbar_items, img_size=frame.encoded_size)
                win_list_str = ", ".join(f"{p}({t[:22]})" for _h, p, t in open_wins)
                cur_plan_step = plan.current_step()
                cur_step_idx = cur_plan_step.index if cur_plan_step else -1
                if cur_step_idx != self._tracked_step_index:
                    self._tracked_step_index = cur_step_idx
                    self._step_clipboard_updated = False
                    self._clipboard_block_count = 0

                # Snapshot REAL clipboard truth before this turn so DeepSeek can inspect what is actually copied!
                self._turn_clip_before = get_clipboard_text()
                if self._turn_clip_before != self._clipboard_last_text:
                    self._clipboard_last_text = self._turn_clip_before
                    self._clipboard_source_window = win_label
                self._turn_had_copy_action = False
                self._turn_had_paste_action = False
                self._turn_mutated_so_far = False

                cur_title = cur_plan_step.title if cur_plan_step else ""
                clip_len = len(self._turn_clip_before.strip())
                clipboard_block = ""
                if clip_len > 0 or is_copy_like_step(cur_title):
                    clip_src = self._clipboard_source_window or "运行前已有/未知来源"
                    clip_prev = format_clipboard_preview(self._turn_clip_before, head=180, tail=90)
                    clipboard_block = (
                        f"【当前剪贴板真相】来源窗口: [{clip_src}] · 长度: {clip_len}字 · "
                        f"本步已更新: {'是' if self._step_clipboard_updated else '否'} · 预览: 「{clip_prev}」"
                    )
                    self._shown_clipboard_text = self._turn_clip_before
                clipboard_alert_now = self._pending_clipboard_alert
                self._pending_clipboard_alert = ""

                # Automatic or model-requested high-res ROI Zoom re-aiming when clicking tiny icons fails!
                zoom_uri: Optional[str] = None
                zoom_desc: str = ""
                zoom_target = self._pending_zoom_req
                self._pending_zoom_req = None
                if zoom_target is None and (stagnant_steps >= 1 or loop_active) and self._last_click_img_pos is not None:
                    zoom_target = (self._last_click_img_pos[0], self._last_click_img_pos[1], 140)
                if zoom_target is not None:
                    try:
                        zoom_uri, zoom_desc = self.capturer.capture_zoom_roi(
                            center_x=zoom_target[0],
                            center_y=zoom_target[1],
                            global_size=frame.encoded_size,
                            radius=zoom_target[2],
                            rect=frame.rect,
                        )
                        self.sig_hud_log.emit(
                            f"🔍 已附加局部3K高清精瞄图 @ ({zoom_target[0]},{zoom_target[1]})"
                        )
                    except Exception:
                        zoom_uri, zoom_desc = None, ""

                plan_prompt = plan.format_for_actor_prompt()
                iw, ih = frame.encoded_size
                cix, ciy = frame.rect.phys_to_img(cur_cursor_phys[0], cur_cursor_phys[1], iw, ih)
                ctx_block = self.memory.format_context_block()
                step_prompt = (
                    f"总目标: {self.memory.root_goal}\n"
                    f"{plan_prompt}\n"
                    f"{ctx_block}\n"
                    f"{clipboard_block}\n"
                    f"{clipboard_alert_now}\n"
                    f"{zoom_desc}\n"
                    f"截图分辨率: {iw}x{ih}（四边每100px与画面内每200px均印有蓝字精确坐标；请直接输出 0..{iw}, 0..{ih} 像素整数）\n"
                    f"当前鼠标红黄准星位置: ({cix}, {ciy})（若刚才点偏了，直接看图上红黄准星与目标图标的相对偏差微调坐标！）\n"
                    f"步骤: 第 {step + 1} 轮\n"
                    f"当前前台窗口: {win_label}\n"
                    f"当前已打开窗口: {win_list_str}\n"
                    f"{taskbar_text}\n"
                    f"{'上一轮动作与结果: ' + last_action_feedback if last_action_feedback else ''}\n"
                    f"{loop_warning_text if loop_warning_text else ''}\n"
                    f"{'警告: 画面连续未变化，严禁重复相同无效操作！请对照高清放大图或像素刻度精准重瞄。' if stagnant_steps >= 1 else ''}\n"
                    f"{uia_text}\n"
                    "请直接输出极简 DSL 指令行："
                ).strip()

                user_content: list[dict[str, Any]] = [
                    {"type": "text", "text": step_prompt},
                    {"type": "image_url", "image_url": {"url": frame.data_uri}},
                ]
                if zoom_uri:
                    user_content.append({"type": "image_url", "image_url": {"url": zoom_uri}})
                user_msg = {
                    "role": "user",
                    "content": user_content,
                }
                self._history.append(user_msg)
                # Rolling Context Compaction + Image Window Pruning (keeps TTFT flat over 30+ steps!)
                compacted = compact_message_history(self._history, max_recent_pairs=4)
                pruned = prune_history_images(
                    compacted, max_images=self.cfg.capture.max_history_images
                )

                # Dynamic per-turn reasoning effort driven by Checklist tier + runtime error/clipboard self-correction!
                proc_name = snapshot.process_name if snapshot else ""
                win_title = snapshot.title if snapshot else ""
                needs_clip_verify = bool(clipboard_alert_now) or (
                    is_copy_like_step(cur_title) and self._step_clipboard_updated
                )
                turn_effort, effort_reason = choose_dynamic_reasoning_effort(
                    base_effort=self.cfg.api.reasoning_effort,
                    goal=self._current_goal,
                    window_proc=proc_name,
                    window_title=win_title,
                    stagnant_steps=stagnant_steps,
                    step_index=step,
                    plan_step_tier=cur_plan_step.tier if cur_plan_step else None,
                    requested_override=self._next_effort_override,
                    loop_detected=loop_active,
                    needs_clipboard_verify=needs_clip_verify,
                )
                self._next_effort_override = None
                loop_warning_text = ""
                loop_active = False
                self.sig_hud_log.emit(f"🧠 本轮思考强度: {turn_effort} ({effort_reason})")

                turn_stop = False
                turn_mutated = False
                turn_dsl_lines: list[str] = []
                turn_notes: list[str] = []
                turn_primary_sig: Optional[str] = None
                last_telemetry = None

                for act, telemetry in self.llm.stream_actions(
                    pruned,
                    reasoning_effort=turn_effort,
                    cancel_event=self._cancel_evt,
                    allow_model_shortcuts=self.cfg.execution.allow_model_shortcuts,
                ):
                    last_telemetry = telemetry
                    if self._cancel_evt.is_set():
                        break
                    if act is None:
                        continue
                    sig = action_signature(act)
                    if sig and turn_primary_sig is None:
                        turn_primary_sig = sig
                    # Circuit breaker: block repeating the exact same misclick 3+ times in a row!
                    if sig and detect_action_loop(recent_action_sigs, sig):
                        self.sig_hud_log.emit(f"🛡 拦截重复死循环动作: {act.raw}")
                        turn_notes.append(f"BLOCKED_LOOP({act.raw})")
                        loop_active = True
                        loop_warning_text = (
                            f"⛔ 严厉警告：你已经多次重复执行 `{act.raw}` 并切到了错误窗口 [{win_label}]！"
                            "系统已拦截本次重复点击！严禁再点击该位置附近（±50px），"
                            "请仔细看截图任务栏上其他图标的位置，或用 `K alt+tab` 切换窗口！"
                        )
                        continue
                    turn_dsl_lines.append(act.raw)
                    stop_now, mutated, note = self._execute_action(act, frame, snapshot)
                    if note:
                        turn_notes.append(note)
                    turn_mutated = turn_mutated or mutated
                    self._turn_mutated_so_far = turn_mutated
                    if stop_now:
                        turn_stop = True
                        break

                if turn_primary_sig:
                    recent_action_sigs.append(turn_primary_sig)
                    if len(recent_action_sigs) > 8:
                        recent_action_sigs = recent_action_sigs[-8:]
                    if not loop_active and recent_action_sigs[-3:].count(turn_primary_sig) >= 2:
                        loop_active = True
                        loop_warning_text = (
                            f"⚠ 提示：你连续两次执行了相似动作 ({turn_dsl_lines[:1]})，请确认当前前台窗口是否就是你要的目标，"
                            "如果不是，请立刻换其他图标位置或用 `K alt+tab`！"
                        )

                # Inspect ACTUAL window AFTER actions so DeepSeek knows exactly what its click opened!
                post_hwnd, post_title, post_proc = (
                    (0, "", "")
                )
                try:
                    from .uia import get_foreground_window_meta

                    post_hwnd, post_title, post_proc = get_foreground_window_meta()
                except Exception:
                    pass
                post_win_label = (
                    f"{post_proc} · {post_title[:24]}" if post_proc else win_label
                )
                transition_note = (
                    f"→ 窗口变为 [{post_win_label}]"
                    if post_win_label != win_label
                    else f"→ 前台仍为 [{post_win_label}]"
                )
                # Post-turn clipboard delta & provenance verification
                if self._turn_had_copy_action or (is_copy_like_step(cur_title) and turn_mutated):
                    time.sleep(0.08)
                turn_clip_after = get_clipboard_text()
                post_clip_audit = audit_clipboard_state(
                    before_text=self._turn_clip_before,
                    after_text=turn_clip_after,
                    current_step_title=cur_title,
                    active_window=post_win_label,
                    clipboard_source_window=self._clipboard_source_window,
                    recent_typed_texts=self._recent_typed_texts,
                    had_copy_action=self._turn_had_copy_action,
                    step_clipboard_updated=self._step_clipboard_updated,
                    step_clipboard_shown=(
                        self._shown_clipboard_text is not None
                        and turn_clip_after == self._shown_clipboard_text
                    ),
                    block_count=self._clipboard_block_count,
                )
                clip_feedback_suffix = ""
                if post_clip_audit.changed:
                    self._clipboard_last_text = turn_clip_after
                    self._clipboard_source_window = post_win_label
                    self._step_clipboard_updated = True
                    self._clipboard_block_count = 0
                    clip_feedback_suffix = f" | {post_clip_audit.feedback_line}"
                    self.sig_hud_log.emit(
                        f"📋 剪贴板已更新 ({post_clip_audit.after_len}字 · 来源:{post_win_label}): {post_clip_audit.preview[:64]}"
                    )
                    if post_clip_audit.suspicious_reasons and not self._pending_clipboard_alert:
                        self._pending_clipboard_alert = (
                            "⚠ 【剪贴板内容疑似不是AI生成的回答，请先核对！】\n"
                            f"{post_clip_audit.feedback_line}"
                        )
                elif self._turn_had_copy_action or (
                    is_copy_like_step(cur_title) and turn_mutated and not self._step_clipboard_updated
                ):
                    clip_feedback_suffix = f" | {post_clip_audit.feedback_line}"
                    self.sig_hud_log.emit(
                        f"⚠ 剪贴板未变化 (仍为 {post_clip_audit.after_len}字)"
                    )
                elif self._turn_had_paste_action:
                    clip_feedback_suffix = (
                        f" | 📋 已粘贴剪贴板内容({post_clip_audit.after_len}字 · 来源[{post_clip_audit.source_window}])，"
                        "请先看截图核对粘入文档的文字确认为AI生成的回答再保存！"
                    )

                last_action_feedback = (
                    " ; ".join(turn_notes[-6:]) + " " + transition_note + clip_feedback_suffix
                ).strip()
                if turn_notes:
                    self.memory.add_journal(
                        len(self.memory.journal) + 1, win_label, last_action_feedback
                    )
                self.memory.plan = plan
                self.memory.save()
                _dlog(
                    f"Step {step + 1} [{win_label}] effort={turn_effort} "
                    f"cap={frame.capture_ms:.0f}ms({frame.raw_bytes_len/1024:.0f}KB) "
                    f"ttft={last_telemetry.ttft_ms if last_telemetry else 0:.0f}ms "
                    f"actions={turn_dsl_lines} notes={turn_notes}"
                    + (
                        f" clip_changed={post_clip_audit.changed} clip_len={post_clip_audit.after_len} "
                        f"clip_src={post_clip_audit.source_window} clip_preview={post_clip_audit.preview[:80]!r}"
                        if (post_clip_audit.changed or self._turn_had_copy_action or self._turn_had_paste_action or is_copy_like_step(cur_title))
                        else ""
                    )
                )

                if last_telemetry and last_telemetry.raw_text.strip():
                    self._history.append(
                        {"role": "assistant", "content": last_telemetry.raw_text.strip()}
                    )

                if step == 0 and turn_dsl_lines:
                    recorded_first_turn_lines = list(turn_dsl_lines)

                turn_total_ms = (time.perf_counter() - turn_start) * 1000.0
                if last_telemetry is not None:
                    uia_ms = snapshot.elapsed_ms if snapshot else 0.0
                    summary_line = (
                        f"⚡ {last_telemetry.model_used} [{turn_effort}] · 抓屏 {frame.capture_ms:.0f}ms · "
                        f"UIA {uia_ms:.0f}ms · 首字 {last_telemetry.ttft_ms:.0f}ms · "
                        f"整轮 {turn_total_ms:.0f}ms ({last_telemetry.actions_count}步)"
                    )
                    self.sig_latency.emit(summary_line)
                    self.sig_hud_log.emit(
                        f"🧠 [{turn_effort}/{effort_reason}] 首字 {last_telemetry.ttft_ms:.0f}ms · 整轮 {turn_total_ms:.0f}ms · 连招 {last_telemetry.actions_count}步"
                    )
                    step_reports.append(
                        {
                            "step": step + 1,
                            "window": win_label,
                            "reasoning_effort": turn_effort,
                            "reasoning_reason": effort_reason,
                            "reasoning_chars": last_telemetry.reasoning_chars,
                            "capture_ms": round(frame.capture_ms, 1),
                            "image_kb": round(frame.raw_bytes_len / 1024.0, 1),
                            "uia_ms": round(uia_ms, 1),
                            "ttft_ms": round(last_telemetry.ttft_ms, 1),
                            "turn_total_ms": round(turn_total_ms, 1),
                            "actions": turn_dsl_lines,
                        }
                    )
                    if self.report_path:
                        try:
                            self.report_path.parent.mkdir(parents=True, exist_ok=True)
                            self.report_path.write_text(
                                json.dumps(
                                    {
                                        "goal": self._current_goal,
                                        "status": "running",
                                        "finished": False,
                                        "elapsed_sec": round(time.perf_counter() - task_t0, 2),
                                        "steps_count": len(step_reports),
                                        "steps": step_reports,
                                    },
                                    indent=2,
                                    ensure_ascii=False,
                                ),
                                encoding="utf-8",
                            )
                        except Exception:
                            pass

                if self._cancel_evt.is_set():
                    finish_status = "cancelled_or_takeover"
                    break

                if turn_stop:
                    if (
                        self.cfg.execution.enable_skill_cache
                        and first_step_fp
                        and recorded_first_turn_lines
                    ):
                        self.cache.record(
                            latest_instruction, first_step_fp, recorded_first_turn_lines
                        )
                    break

                if not turn_dsl_lines and loop_active:
                    # Circuit breaker blocked a repeated misclick -> immediately continue to next turn with low-reasoning warning!
                    continue

                if not turn_dsl_lines and not self._cancel_evt.is_set():
                    # Retry once with 'none' effort if model emitted empty content (e.g. reasoning consumed tokens)
                    self.sig_hud_log.emit("↻ 本轮未返回指令，自动以极速模式重试一次…")
                    for act, telemetry in self.llm.stream_actions(
                        pruned,
                        reasoning_effort="none",
                        cancel_event=self._cancel_evt,
                        allow_model_shortcuts=self.cfg.execution.allow_model_shortcuts,
                    ):
                        last_telemetry = telemetry
                        if self._cancel_evt.is_set():
                            break
                        if act is None:
                            continue
                        turn_dsl_lines.append(act.raw)
                        stop_now, mutated, note = self._execute_action(act, frame, snapshot)
                        if note:
                            turn_notes.append(note)
                        turn_mutated = turn_mutated or mutated
                        if stop_now:
                            turn_stop = True
                            break

                if not turn_dsl_lines:
                    self.sig_subtitle.emit("模型连续未返回可执行指令，已结束本轮。")
                    self.sig_hud_log.emit("⏹ 无可执行指令，结束")
                    break

                # Dynamic event-driven screen stability wait (zero dumb fixed sleeps)
                if turn_mutated and not self._cancel_evt.is_set():
                    wait_ms = self.capturer.wait_for_screen_stable(
                        frame.thumbnail,
                        frame.rect,
                        poll_fps=self.tuning.diff_fps,
                        cancel_check=self._cancel_evt.is_set,
                    )
                    if step_reports:
                        step_reports[-1]["wait_stable_ms"] = round(wait_ms, 1)

        except Exception as exc:
            finish_status = f"error: {exc}"
            self.sig_subtitle.emit(f"❌ {exc}")
            self.sig_hud_log.emit(f"❌ 错误: {exc}")
        finally:
            total_sec = time.perf_counter() - task_t0
            report = {
                "goal": self._current_goal,
                "status": finish_status,
                "finished": True,
                "planning_ms": round(plan.planning_ms, 1) if self._active_plan else 0.0,
                "plan": [
                    {
                        "index": s.index,
                        "title": s.title,
                        "tier": s.tier,
                        "status": s.status,
                        "note": s.result_note,
                    }
                    for s in (self._active_plan.steps if self._active_plan else [])
                ],
                "total_sec": round(total_sec, 2),
                "steps_count": len(step_reports),
                "steps": step_reports,
            }
            self.sig_hud_log.emit(
                f"🏁 结束 ({finish_status}) · 共 {len(step_reports)} 轮 · 总耗时 {total_sec:.1f}s"
            )
            if self.report_path:
                try:
                    self.report_path.parent.mkdir(parents=True, exist_ok=True)
                    self.report_path.write_text(
                        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
                    )
                except Exception:
                    pass
            self.guard.disarm()
            self._busy = False
            if self.memory.has_unfinished_plan():
                self.memory.status = "paused_for_human"
            else:
                self.memory.status = "completed"
            self.memory.save()
            self.sig_busy_changed.emit(False)
            self.sig_can_resume.emit(self.memory.has_unfinished_plan())
            self.sig_task_finished.emit(report)
