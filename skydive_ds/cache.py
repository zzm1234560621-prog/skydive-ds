"""Local Workflow Skill Cache: replays verified UI action sequences in 0ms cloud latency."""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from .config import APP_DIR

DEFAULT_CACHE_PATH = APP_DIR / "skill_cache.json"


def normalize_intent(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text.strip().lower())
    cleaned = re.sub(r"[，。！？,.!?]+$", "", cleaned)
    return cleaned


@dataclass
class CachedSkill:
    intent: str
    window_fingerprint: str
    dsl_lines: list[str]
    hits: int = 1
    failures: int = 0
    updated_at: float = 0.0


class SkillCache:
    """Persistent LRU cache mapping (normalized_intent, window_fingerprint) -> verified DSL actions."""

    def __init__(self, path: Path = DEFAULT_CACHE_PATH, max_entries: int = 200) -> None:
        self.path = path
        self.max_entries = max_entries
        self._entries: dict[str, CachedSkill] = {}
        self._load()

    @staticmethod
    def _key(intent: str, fingerprint: str) -> str:
        return f"{normalize_intent(intent)}@@{fingerprint}"

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, dict) and "dsl_lines" in v:
                        self._entries[k] = CachedSkill(**v)
        except Exception:
            self._entries = {}

    def save(self) -> None:
        try:
            # Trim oldest if exceeding capacity
            if len(self._entries) > self.max_entries:
                ordered = sorted(
                    self._entries.items(),
                    key=lambda kv: (kv[1].hits, kv[1].updated_at),
                    reverse=True,
                )
                self._entries = dict(ordered[: self.max_entries])
            payload = {k: asdict(v) for k, v in self._entries.items()}
            self.path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    def lookup(self, intent: str, window_fingerprint: str) -> Optional[list[str]]:
        if not intent.strip() or not window_fingerprint:
            return None
        key = self._key(intent, window_fingerprint)
        entry = self._entries.get(key)
        if not entry or entry.failures >= 2 or not entry.dsl_lines:
            return None
        entry.hits += 1
        entry.updated_at = time.time()
        return list(entry.dsl_lines)

    def record(self, intent: str, window_fingerprint: str, dsl_lines: list[str]) -> None:
        if not intent.strip() or not window_fingerprint or not dsl_lines:
            return
        # Don't cache terminal-only or conversational-only turns
        actionable = [
            ln for ln in dsl_lines if not ln.upper().startswith(("SAY ", "DONE", "ASK"))
        ]
        if not actionable:
            return
        key = self._key(intent, window_fingerprint)
        self._entries[key] = CachedSkill(
            intent=normalize_intent(intent),
            window_fingerprint=window_fingerprint,
            dsl_lines=actionable,
            hits=1,
            failures=0,
            updated_at=time.time(),
        )
        self.save()

    def mark_failure(self, intent: str, window_fingerprint: str) -> None:
        key = self._key(intent, window_fingerprint)
        entry = self._entries.get(key)
        if entry:
            entry.failures += 1
            if entry.failures >= 2:
                self._entries.pop(key, None)
            self.save()
