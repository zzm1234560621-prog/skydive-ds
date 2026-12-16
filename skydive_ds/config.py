"""Configuration management for Skydive-DS with OpenCode Zen & DeepSeek V4.1 Flash presets."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def _resolve_app_dir() -> Path:
    """
    Resolve writable runtime data directory (config.json, .models, logs, session_state):
    - In dev/source mode: repository root directory.
    - In packaged Portable mode (portable.flag beside exe): exe directory.
    - In installed software mode:
      * Windows: %LOCALAPPDATA%\\Skydive-DS
      * macOS:   ~/Library/Application Support/Skydive-DS
      * Linux:   $XDG_CONFIG_HOME/skydive-ds (or ~/.config/skydive-ds)
    """
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "portable.flag").exists():
            return exe_dir
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            data_dir = base / "Skydive-DS"
        elif sys.platform == "darwin":
            data_dir = Path.home() / "Library" / "Application Support" / "Skydive-DS"
        else:
            xdg = os.environ.get("XDG_CONFIG_HOME")
            base = Path(xdg) if xdg else (Path.home() / ".config")
            data_dir = base / "skydive-ds"
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            return data_dir
        except OSError:
            return exe_dir
    return Path(__file__).resolve().parent.parent


def resolve_resource_path(rel_path: str) -> Path:
    """Resolve bundled read-only assets (e.g. assets/skydive.ico) in both source and PyInstaller builds."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cand = Path(meipass) / rel_path
            if cand.exists():
                return cand
        return Path(sys.executable).resolve().parent / rel_path
    return Path(__file__).resolve().parent.parent / rel_path


APP_DIR = _resolve_app_dir()
DEFAULT_CONFIG_PATH = APP_DIR / "config.json"

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "opencode_go": {
        "label": "OpenCode Go 订阅 (推荐 · deepseek-v4.1-flash)",
        "base_url": "https://opencode.ai/zen/go/v1",
        "models": [
            "deepseek-v4.1-flash",
            "deepseek-v4-pro",
            "glm-5.3-flash",
            "qwen3.8-flash",
        ],
        "env_var": "OPENCODE_API_KEY",
    },
    "opencode_zen": {
        "label": "OpenCode Zen 余额版 (支持 ultra-fast)",
        "base_url": "https://opencode.ai/zen/v1",
        "models": [
            "deepseek-v4.1-flash-ultra-fast",
            "deepseek-v4.1-flash",
            "deepseek-v4.1-flash-free",
            "deepseek-v4-pro",
        ],
        "env_var": "OPENCODE_API_KEY",
    },
    "deepseek_official": {
        "label": "DeepSeek 官方 API",
        "base_url": "https://api.deepseek.com/v1",
        "models": [
            "deepseek-flash",
            "deepseek-v4.1-flash-1214",
        ],
        "env_var": "DEEPSEEK_API_KEY",
    },
    "custom": {
        "label": "自定义 OpenAI 兼容网关",
        "base_url": "https://opencode.ai/zen/go/v1",
        "models": [
            "deepseek-v4.1-flash",
            "deepseek-v4.1-flash-ultra-fast",
            "deepseek-flash",
        ],
        "env_var": "OPENCODE_API_KEY",
    },
}


@dataclass
class ApiConfig:
    provider: str = "opencode_go"
    base_url: str = "https://opencode.ai/zen/go/v1"
    api_key: str = ""
    model: str = "deepseek-v4.1-flash"
    fallback_model: str = "deepseek-v4.1-flash"
    reasoning_effort: str = "none"  # none | low | medium | high
    escalation_reasoning_effort: str = "low"
    max_tokens: int = 1536
    temperature: float = 0.1
    timeout_sec: float = 35.0

    def resolved_api_key(self) -> str:
        if self.api_key.strip():
            return self.api_key.strip()
        preset = PROVIDER_PRESETS.get(self.provider, {})
        env_name = preset.get("env_var", "OPENCODE_API_KEY")
        return (
            os.environ.get(env_name, "").strip()
            or os.environ.get("OPENCODE_API_KEY", "").strip()
            or os.environ.get("DEEPSEEK_API_KEY", "").strip()
        )


@dataclass
class HardwareConfig:
    profile: str = "auto"  # auto | cloud | igpu | nvidia
    prefer_cloud: bool = True


@dataclass
class CaptureConfig:
    max_width: int = 1280
    max_height: int = 800
    image_format: str = "jpeg"  # jpeg (fastest encode) | webp (smallest bytes)
    image_quality: int = 74
    active_window_roi: bool = False
    stable_diff_threshold: float = 2.2
    stable_wait_ms: int = 85
    max_wait_ms: int = 900
    max_history_images: int = 2


@dataclass
class ExecutionConfig:
    bezier_cursor: bool = True
    bezier_duration_ms: int = 110
    takeover_distance_px: int = 65
    enable_uia_fastpath: bool = True
    enable_skill_cache: bool = True
    allow_model_shortcuts: bool = True
    max_steps_per_task: int = 45


@dataclass
class VoiceConfig:
    enabled: bool = True
    barge_in: bool = True
    stt_mode: str = "auto"  # auto | cloud | local_whisper | off
    cloud_stt_url: str = ""
    cloud_stt_api_key: str = ""
    cloud_stt_model: str = "whisper-1"
    local_whisper_model: str = "small"
    vad_energy_threshold: float = 0.014
    vad_silence_ms: int = 1000
    filter_bystander_speech: bool = True
    wake_word_enabled: bool = False
    wake_words: str = "小飞,助手,电脑,skydive"
    tts_mode: str = "off"  # off | edge | openai | sapi
    tts_voice: str = "zh-CN-XiaoxiaoNeural"
    tts_rate: str = "+18%"
    play_ui_cues: bool = True


@dataclass
class UiConfig:
    hotkey: str = "Alt+Space"
    mic_hotkey: str = "Ctrl+Shift+Space"
    resume_hotkey: str = "Ctrl+Alt+R"
    new_task_hotkey: str = "Ctrl+Alt+N"
    hud_hotkey: str = "Ctrl+Alt+H"
    show_overlay: bool = True
    show_latency_hud: bool = True
    overlay_accent: str = "#38BDF8"


@dataclass
class AppConfig:
    api: ApiConfig = field(default_factory=ApiConfig)
    hardware: HardwareConfig = field(default_factory=HardwareConfig)
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    ui: UiConfig = field(default_factory=UiConfig)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        def _build(dc_cls: type, section: dict[str, Any] | None) -> Any:
            if not isinstance(section, dict):
                return dc_cls()
            valid = {f for f in dc_cls.__dataclass_fields__}
            filtered = {k: v for k, v in section.items() if k in valid}
            return dc_cls(**filtered)

        return cls(
            api=_build(ApiConfig, data.get("api")),
            hardware=_build(HardwareConfig, data.get("hardware")),
            capture=_build(CaptureConfig, data.get("capture")),
            execution=_build(ExecutionConfig, data.get("execution")),
            voice=_build(VoiceConfig, data.get("voice")),
            ui=_build(UiConfig, data.get("ui")),
        )

    def save(self, path: Path = DEFAULT_CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path = DEFAULT_CONFIG_PATH) -> "AppConfig":
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                return cls.from_dict(raw)
            except Exception:
                pass
        return cls()


def try_import_opencode_key() -> tuple[str | None, str | None]:
    """Optional user-initiated helper: discover OpenCode API key from user's local OpenCode auth/config."""
    home = Path.home()
    candidates = [
        home / ".local" / "share" / "opencode" / "auth.json",
        home / ".config" / "opencode" / "opencode.json",
        home / ".config" / "opencode" / "auth.json",
    ]
    for path in candidates:
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict):
            # OpenCode auth.json format: {"opencode": {"type": "api", "key": "..."}}
            for provider_key in ("opencode", "opencode-zen", "zen", "deepseek"):
                entry = data.get(provider_key)
                if isinstance(entry, dict):
                    key = entry.get("key") or entry.get("apiKey") or entry.get("access")
                    if isinstance(key, str) and key.strip() and not key.startswith("{env:"):
                        return key.strip(), str(path)
            # opencode.json provider.opencode.options.apiKey
            providers = data.get("provider")
            if isinstance(providers, dict):
                for provider_key in ("opencode", "deepseek"):
                    p = providers.get(provider_key)
                    if isinstance(p, dict):
                        opts = p.get("options", {})
                        if isinstance(opts, dict):
                            key = opts.get("apiKey")
                            if isinstance(key, str) and key.strip() and not key.startswith("{env:"):
                                return key.strip(), str(path)
    return None, None
