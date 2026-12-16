"""HTTP/2 streaming client for OpenCode Zen & DeepSeek V4.1 Flash with prefix-cache friendly history."""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Iterator, Optional

import httpx

from .config import ApiConfig
from .dsl import SYSTEM_PROMPT, Action, StreamingDslParser, build_system_prompt
from .planner import (
    PLANNER_SYSTEM_PROMPT,
    REVISE_PLAN_PROMPT,
    TaskPlan,
    apply_revised_remaining_steps,
    build_single_step_plan,
    needs_planner,
    parse_plan_lines,
)
from .voice import parse_speech_intent_gate_reply

SPEECH_INTENT_GATE_PROMPT = """你是 Skydive-DS 桌面 AI 副驾驶的【旁人说话/闲聊过滤器】（类似 OpenAI Skydive 的防误触发门控）。
用户的麦克风常开着，可能录到：**周围其他人说话、用户和旁人聊天、评价软件、自言自语、开玩笑**。
请严格按以下两条规则输出单行结果（严禁解释）：
1. 如果这段话明显是在和周围人聊天、讨论怎么操作软件、吐槽、骂人、开玩笑或与控制电脑无关（例如“你这不还得按？”、“臭啊你才是…”、“晚饭吃啥”），只输出：`IGNORE`
2. 如果里面包含明确下达给电脑/AI 的操作指令、搜索、切换软件、暂停、继续或纠偏（哪怕后半句混进了和旁人的闲聊），请**剥离旁人聊天和废话，只保留干净准确的电脑操作指令**，严格输出：`CMD: <提纯后的指令>`
"""


@dataclass
class StreamTelemetry:
    model_used: str
    ttft_ms: float = 0.0
    total_ms: float = 0.0
    raw_text: str = ""
    actions_count: int = 0
    reasoning_effort: str = "none"
    reasoning_chars: int = 0


def prune_history_images(
    messages: list[dict[str, Any]],
    max_images: int = 2,
) -> list[dict[str, Any]]:
    """
    Keep only the latest `max_images` screenshots in the conversation history;
    replace older screenshot image_url blocks with a tiny text stub so TTFT
    stays flat across long sessions while preserving prefix-cache structure.
    """
    image_positions: list[tuple[int, int]] = []
    for mi, msg in enumerate(messages):
        content = msg.get("content")
        if isinstance(content, list):
            for ci, block in enumerate(content):
                if isinstance(block, dict) and block.get("type") == "image_url":
                    image_positions.append((mi, ci))

    if len(image_positions) <= max_images:
        return messages

    to_strip = set(image_positions[:-max_images])
    pruned: list[dict[str, Any]] = []
    for mi, msg in enumerate(messages):
        content = msg.get("content")
        if not isinstance(content, list):
            pruned.append(msg)
            continue
        new_blocks: list[dict[str, Any]] = []
        for ci, block in enumerate(content):
            if (mi, ci) in to_strip:
                new_blocks.append({"type": "text", "text": "[历史截图已省略以加速]"})
            else:
                new_blocks.append(block)
        pruned.append({**msg, "content": new_blocks})
    return pruned


class OpenCodeDeepSeekClient:
    """
    Persistent HTTP/2 SSE client targeting OpenCode Zen (`https://opencode.ai/zen/v1`)
    or DeepSeek official API (`https://api.deepseek.com/v1`).
    """

    def __init__(self, cfg: ApiConfig) -> None:
        self.cfg = cfg
        self._client: Optional[httpx.Client] = None
        self._lock = threading.Lock()
        self._session_id = f"ses_{uuid.uuid4().hex[:16]}"

    def reset_session(self) -> str:
        """Start a fresh sticky OpenCode session ID for a new user task."""
        self._session_id = f"ses_{uuid.uuid4().hex[:16]}"
        return self._session_id

    def set_session_id(self, session_id: str) -> None:
        if session_id and session_id.strip():
            self._session_id = session_id.strip()

    def _get_client(self) -> httpx.Client:
        with self._lock:
            if self._client is None or self._client.is_closed:
                self._client = httpx.Client(
                    http2=False,
                    timeout=httpx.Timeout(self.cfg.timeout_sec, connect=10.0),
                    limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
                )
            return self._client

    def close(self) -> None:
        with self._lock:
            if self._client is not None and not self._client.is_closed:
                self._client.close()
                self._client = None

    def _endpoint(self) -> str:
        base = self.cfg.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _headers(self) -> dict[str, str]:
        key = self.cfg.resolved_api_key()
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "User-Agent": "Skydive-DS/0.1",
        }
        if "opencode.ai" in self.cfg.base_url.lower():
            headers["x-opencode-session"] = self._session_id
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def plan_task(self, goal: str, open_windows_str: str = "") -> TaskPlan:
        """Fast text-only (no image) Planner call with reasoning_effort='low' to build a fast/deep Checklist."""
        if not needs_planner(goal):
            return build_single_step_plan(goal)

        key = self.cfg.resolved_api_key()
        if not key:
            return build_single_step_plan(goal)

        t0 = time.perf_counter()
        user_text = f"用户任务：{goal.strip()}"
        if open_windows_str:
            user_text += f"\n当前桌面已打开窗口：{open_windows_str}"

        payload = {
            "model": self.cfg.model,
            "messages": [
                {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                {"role": "user", "content": user_text},
            ],
            "max_tokens": 2048,
            "temperature": 0.1,
            "stream": False,
            "reasoning_effort": "low",
        }
        try:
            resp = self._get_client().post(self._endpoint(), headers=self._headers(), json=payload)
            if resp.status_code >= 400:
                return build_single_step_plan(goal)
            data = resp.json()
            content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            steps = parse_plan_lines(content, goal)
            return TaskPlan(
                goal=goal,
                steps=steps,
                planning_ms=(time.perf_counter() - t0) * 1000.0,
                used_llm=True,
            )
        except Exception:
            self.close()
            return build_single_step_plan(goal)

    def revise_plan(
        self, plan: TaskPlan, user_steering: str, open_windows_str: str = ""
    ) -> tuple[TaskPlan, float]:
        """Ultra-fast (~500ms, reasoning_effort='none') dynamic mid-task plan adjustment on user barge-in."""
        key = self.cfg.resolved_api_key()
        if not key:
            return plan, 0.0
        t0 = time.perf_counter()
        cur_lines = "\n".join(
            f"{s.index}. [{s.status}] [{s.tier}] {s.title}" for s in plan.steps
        )
        win_hint = f"\n当前已打开窗口：{open_windows_str}" if open_windows_str else ""
        payload = {
            "model": self.cfg.model,
            "messages": [
                {"role": "system", "content": REVISE_PLAN_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"原始总目标：{plan.goal}\n"
                        f"当前清单：\n{cur_lines}"
                        f"{win_hint}\n"
                        f"用户刚刚插话的新要求：{user_steering.strip()}"
                    ),
                },
            ],
            "max_tokens": 360,
            "temperature": 0.1,
            "stream": False,
            "reasoning_effort": "none",
        }
        try:
            resp = self._get_client().post(self._endpoint(), headers=self._headers(), json=payload)
            if resp.status_code >= 400:
                return plan, (time.perf_counter() - t0) * 1000.0
            data = resp.json()
            content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            if content.strip():
                apply_revised_remaining_steps(plan, content)
            return plan, (time.perf_counter() - t0) * 1000.0
        except Exception:
            self.close()
            return plan, (time.perf_counter() - t0) * 1000.0

    def filter_directed_speech(
        self,
        transcript: str,
        active_goal: str = "",
        has_active_task: bool = False,
    ) -> tuple[Optional[str], float]:
        """
        Ultra-fast (~280ms, reasoning_effort='none') semantic gate that distinguishes
        commands directed at the computer vs bystander chatter / side conversations.
        Returns (cleaned_command_or_None_if_ignored, elapsed_ms).
        """
        text = (transcript or "").strip()
        if not text:
            return None, 0.0
        # Fast-path obvious ultra-short direct control words without burning an API call
        short_direct = {"继续", "暂停", "停", "停止", "取消", "算了", "好了", "登好了", "ok", "go", "continue", "stop"}
        clean_low = text.rstrip("，。！？,.!? ").lower()
        if clean_low in short_direct:
            return text, 0.0

        key = self.cfg.resolved_api_key()
        if not key:
            return text, 0.0

        t0 = time.perf_counter()
        ctx = (
            f"当前正在执行的任务：{active_goal[:100]}\n"
            if (has_active_task and active_goal)
            else "当前无进行中的任务。\n"
        )
        payload = {
            "model": self.cfg.model,
            "messages": [
                {"role": "system", "content": SPEECH_INTENT_GATE_PROMPT},
                {"role": "user", "content": f"{ctx}麦克风录到的语音：{text}"},
            ],
            "max_tokens": 140,
            "temperature": 0.0,
            "stream": False,
            "reasoning_effort": "none",
        }
        try:
            resp = self._get_client().post(self._endpoint(), headers=self._headers(), json=payload)
            ms = (time.perf_counter() - t0) * 1000.0
            if resp.status_code >= 400:
                return text, ms
            data = resp.json()
            content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            return parse_speech_intent_gate_reply(content, text), ms
        except Exception:
            return text, (time.perf_counter() - t0) * 1000.0

    def ping_latency(self) -> tuple[bool, float, str]:
        """Measure live TTFT against the configured OpenCode / DeepSeek endpoint."""
        t0 = time.perf_counter()
        key = self.cfg.resolved_api_key()
        if not key:
            return False, 0.0, "未配置 API Key（请填写 OpenCode API Key 或设置环境变量 OPENCODE_API_KEY）"
        try:
            payload = {
                "model": self.cfg.model,
                "messages": [{"role": "user", "content": "Reply with OK"}],
                "max_tokens": 8,
                "stream": True,
                "temperature": 0.0,
            }
            with self._get_client().stream(
                "POST", self._endpoint(), headers=self._headers(), json=payload
            ) as resp:
                if resp.status_code >= 400:
                    body = resp.read().decode("utf-8", errors="ignore")[:240]
                    return False, (time.perf_counter() - t0) * 1000.0, f"HTTP {resp.status_code}: {body}"
                for line in resp.iter_lines():
                    if line.startswith("data:") and "[DONE]" not in line:
                        ttft = (time.perf_counter() - t0) * 1000.0
                        return True, ttft, f"连接成功 ({self.cfg.model})"
            return True, (time.perf_counter() - t0) * 1000.0, f"连接成功 ({self.cfg.model})"
        except Exception as exc:
            return False, (time.perf_counter() - t0) * 1000.0, str(exc)

    def stream_actions(
        self,
        messages: list[dict[str, Any]],
        reasoning_effort: Optional[str] = None,
        max_tokens_override: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
        allow_model_shortcuts: bool = True,
    ) -> Iterator[tuple[Optional[Action], StreamTelemetry]]:
        """
        Stream DSL actions line-by-line as SSE chunks arrive.
        Supports dynamic per-turn `reasoning_effort` ('none'|'low'|'medium'|'high')
        and automatic token budget scaling so deep thinking never starves code/DSL output.
        """
        key = self.cfg.resolved_api_key()
        if not key:
            raise RuntimeError(
                "未配置 API Key：请在设置中填入 OpenCode API Key（或点击“从本地 OpenCode 导入”）。"
            )

        effort = (reasoning_effort or self.cfg.reasoning_effort or "none").strip().lower()
        if max_tokens_override is not None:
            max_tok = max_tokens_override
        elif effort == "high":
            max_tok = max(self.cfg.max_tokens, 16384)
        elif effort == "medium":
            max_tok = max(self.cfg.max_tokens, 12288)
        elif effort == "low":
            max_tok = max(self.cfg.max_tokens, 10240)
        else:
            max_tok = max(self.cfg.max_tokens, 4096)

        models_to_try = [self.cfg.model]
        if self.cfg.fallback_model and self.cfg.fallback_model != self.cfg.model:
            models_to_try.append(self.cfg.fallback_model)

        last_err: Optional[Exception] = None
        for idx, model_id in enumerate(models_to_try):
            telemetry = StreamTelemetry(
                model_used=model_id,
                reasoning_effort=effort,
            )
            parser = StreamingDslParser()
            t0 = time.perf_counter()
            got_first_token = False

            sys_prompt = build_system_prompt(allow_model_shortcuts=allow_model_shortcuts)
            full_messages = [{"role": "system", "content": sys_prompt}, *messages]
            payload: dict[str, Any] = {
                "model": model_id,
                "messages": full_messages,
                "max_tokens": max_tok,
                "temperature": self.cfg.temperature,
                "stream": True,
                "reasoning_effort": effort,
            }

            max_attempts = 4
            for attempt in range(max_attempts):
                req_headers = self._headers()
                if attempt >= 1:
                    req_headers["Connection"] = "close"
                try:
                    with self._get_client().stream(
                        "POST", self._endpoint(), headers=req_headers, json=payload
                    ) as resp:
                        if resp.status_code in (400, 404, 422) and idx + 1 < len(models_to_try):
                            body = resp.read().decode("utf-8", errors="ignore")[:240]
                            last_err = RuntimeError(f"HTTP {resp.status_code} ({model_id}): {body}")
                            break
                        if resp.status_code >= 500 and attempt + 1 < max_attempts:
                            self.close()
                            time.sleep(0.4 * (attempt + 1))
                            continue
                        if resp.status_code >= 400:
                            body = resp.read().decode("utf-8", errors="ignore")[:300]
                            raise RuntimeError(f"API 错误 HTTP {resp.status_code}: {body}")

                        for line in resp.iter_lines():
                            if cancel_event and cancel_event.is_set():
                                break
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk_obj = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            choices = chunk_obj.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta") or {}
                            rc = delta.get("reasoning_content") or delta.get("reasoning") or ""
                            if rc:
                                telemetry.reasoning_chars += len(rc)
                            content = delta.get("content") or ""
                            if not content:
                                continue
                            if not got_first_token:
                                telemetry.ttft_ms = (time.perf_counter() - t0) * 1000.0
                                got_first_token = True
                            telemetry.raw_text += content
                            for act in parser.feed(content):
                                telemetry.actions_count += 1
                                yield act, telemetry

                    if not (cancel_event and cancel_event.is_set()):
                        for act in parser.flush():
                            telemetry.actions_count += 1
                            yield act, telemetry

                    telemetry.total_ms = (time.perf_counter() - t0) * 1000.0
                    yield None, telemetry
                    return
                except httpx.HTTPError as exc:
                    last_err = exc
                    self.close()
                    if attempt + 1 < max_attempts and telemetry.actions_count == 0 and not (
                        cancel_event and cancel_event.is_set()
                    ):
                        time.sleep(0.35 * (attempt + 1))
                        t0 = time.perf_counter()
                        continue
                    if idx + 1 < len(models_to_try):
                        break
                    raise RuntimeError(f"网络请求失败: {exc}") from exc

        if last_err:
            raise last_err
