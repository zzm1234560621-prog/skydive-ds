"""Multi-profile voice pipeline: adaptive VAD with instant barge-in, Cloud/Local STT, Edge/SAPI TTS, and UI audio cues."""

from __future__ import annotations

import asyncio
import collections
import ctypes
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from typing import Any, Callable, Optional

import httpx
import numpy as np

from .config import APP_DIR, VoiceConfig
from .hardware import ProfileTuning

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = int(SAMPLE_RATE * FRAME_MS / 1000)

_WHISPER_HALLUCINATION_SUBSTRS = (
    "以下是普通话简体中文",
    "普通话简体中文电脑操作指令",
    "字幕由",
    "字幕提供",
    "感谢观看",
    "谢谢观看",
    "谢谢收看",
    "感谢收看",
    "请不吝点赞",
    "订阅本频道",
    "订阅我的频道",
    "点赞订阅",
    "amara.org",
    "subtitles by",
    "thanks for watching",
    "thank you for watching",
)
_VALID_SINGLE_CHAR_COMMANDS = {"停", "等", "好", "对", "行", "不", "否"}


def filter_whisper_transcript(
    segments: Optional[list[Any]] = None,
    raw_text: str = "",
) -> str:
    """
    Filter out Whisper silence/noise hallucinations using per-segment confidence metadata
    and known hallucination phrases. Returns cleaned text or '' if audio was likely noise.
    """
    if segments is not None:
        kept_parts: list[str] = []
        for seg in segments:
            seg_text = (getattr(seg, "text", "") or "").strip()
            if not seg_text:
                continue
            no_speech = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
            avg_logprob = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
            comp_ratio = float(getattr(seg, "compression_ratio", 1.0) or 1.0)
            if no_speech > 0.55:
                continue
            if avg_logprob < -0.90:
                continue
            if comp_ratio > 2.2:
                continue
            kept_parts.append(seg_text)
        text = "".join(kept_parts).strip()
    else:
        text = (raw_text or "").strip()

    if not text:
        return ""

    low = text.lower()
    if any(bad in low for bad in _WHISPER_HALLUCINATION_SUBSTRS):
        return ""

    # Strip pure punctuation / whitespace to inspect real content length
    core = re.sub(r"[\s，。！？、,.!?；;：:“”\"'（）()\[\]…~\-]+", "", text)
    if not core:
        return ""
    if len(core) == 1 and core not in _VALID_SINGLE_CHAR_COMMANDS:
        return ""
    return text


def check_wake_word(text: str, wake_words_csv: str) -> tuple[bool, str]:
    """
    Check if `text` contains any configured wake word (e.g. '小飞,助手,电脑,skydive').
    Returns (matched, cleaned_command_after_wake_word).
    """
    raw = (text or "").strip()
    if not raw:
        return False, ""
    words = [w.strip().lower() for w in (wake_words_csv or "").replace("，", ",").split(",") if w.strip()]
    if not words:
        return True, raw
    low = raw.lower()
    for w in words:
        idx = low.find(w)
        if idx != -1:
            after = raw[idx + len(w) :].lstrip(" ,，。！？:：、")
            return True, after or raw
    return False, ""


def parse_speech_intent_gate_reply(raw_reply: str, original_text: str) -> Optional[str]:
    """
    Parse the LLM bystander-speech intent gate output:
    - 'IGNORE' -> None (side conversation / bystander chatter, do not execute)
    - 'CMD: <clean command>' -> '<clean command>'
    """
    s = (raw_reply or "").strip()
    if not s:
        return original_text
    first_line = s.splitlines()[0].strip()
    up = first_line.upper()
    if up == "IGNORE" or up.startswith("IGNORE ") or up.startswith("IGNORE:") or up.startswith("IGNORE："):
        return None
    for prefix in ("CMD:", "CMD：", "指令:", "指令："):
        if first_line.upper().startswith(prefix.upper()):
            cleaned = first_line[len(prefix) :].strip()
            return cleaned or None
    return first_line


def _pcm_float32_to_wav_bytes(audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    clipped = np.clip(audio, -1.0, 1.0)
    int16 = (clipped * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(int16.tobytes())
    return buf.getvalue()


class AudioCuePlayer:
    """Zero-latency synthesized harmonic UI cues (<15ms) to mask perceived latency."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._sr = 24000
        self._last_played_at: float = 0.0
        self._cues = {
            "heard": self._make_chord([523.25, 659.25], 0.09, gain=0.07),
            "click": self._make_chord([880.0], 0.035, gain=0.035),
            "done": self._make_chord([523.25, 659.25, 783.99], 0.16, gain=0.06),
            "takeover": self._make_chord([440.0, 349.23], 0.14, gain=0.07),
        }

    def _make_chord(self, freqs: list[float], duration: float, gain: float) -> np.ndarray:
        n = int(self._sr * duration)
        t = np.linspace(0.0, duration, n, endpoint=False, dtype=np.float32)
        sig = np.zeros(n, dtype=np.float32)
        for idx, f in enumerate(freqs):
            phase_delay = int(idx * self._sr * 0.028)
            wave_part = np.sin(2.0 * np.pi * f * t)
            if phase_delay > 0 and phase_delay < n:
                wave_part[:phase_delay] = 0.0
            sig += wave_part
        # Smooth attack/release envelope
        env = np.minimum(t / 0.012, 1.0) * np.exp(-t * (4.0 / max(duration, 0.05)))
        return (sig / max(1, len(freqs)) * env * gain).astype(np.float32)

    def play(self, name: str) -> None:
        if not self.enabled:
            return
        data = self._cues.get(name)
        if data is None:
            return
        try:
            import sounddevice as sd

            self._last_played_at = time.perf_counter()
            sd.play(data, self._sr, blocking=False)
        except Exception:
            pass

    def is_cooling(self, cooldown_s: float = 0.35) -> bool:
        return (time.perf_counter() - self._last_played_at) < cooldown_s


class VoiceSpeaker:
    """Non-blocking interruptible TTS supporting Edge Neural TTS, OpenAI/DeepSeek TTS, and offline Windows SAPI."""

    def __init__(self, cfg: VoiceConfig) -> None:
        self.cfg = cfg
        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._alias = "skydive_tts_audio"
        self._temp_file: Optional[str] = None
        self._play_proc: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._is_speaking = False
        self._last_finished_at: float = 0.0

    @property
    def is_speaking(self) -> bool:
        return self._is_speaking

    def is_speaking_or_cooling(self, cooldown_s: float = 0.65) -> bool:
        return self._is_speaking or ((time.perf_counter() - self._last_finished_at) < cooldown_s)

    def stop(self) -> None:
        """Immediately silence speech (called on barge-in or user takeover)."""
        self._stop_evt.set()
        if self._is_speaking:
            self._last_finished_at = time.perf_counter()
        self._is_speaking = False
        proc = self._play_proc
        self._play_proc = None
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        if sys.platform == "win32":
            try:
                winmm = ctypes.windll.winmm
                winmm.mciSendStringW(f"stop {self._alias}", None, 0, None)
                winmm.mciSendStringW(f"close {self._alias}", None, 0, None)
            except Exception:
                pass

    def speak_async(self, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned or self.cfg.tts_mode == "off":
            return
        self.stop()
        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._run_speak, args=(cleaned,), daemon=True, name="VoiceSpeaker"
        )
        self._thread.start()

    def _run_speak(self, text: str) -> None:
        self._is_speaking = True
        try:
            mode = self.cfg.tts_mode.lower()
            if mode == "edge":
                if self._speak_edge(text):
                    return
                self._speak_sapi(text)
            elif mode == "sapi":
                self._speak_sapi(text)
            else:
                self._speak_edge(text)
        finally:
            self._is_speaking = False
            self._last_finished_at = time.perf_counter()

    def _play_mp3_mci(self, path: str) -> None:
        if self._stop_evt.is_set():
            return
        if sys.platform != "win32":
            cmd: Optional[list[str]] = None
            if sys.platform == "darwin" and shutil.which("afplay"):
                cmd = ["afplay", path]
            elif shutil.which("ffplay"):
                cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path]
            elif shutil.which("mpg123"):
                cmd = ["mpg123", "-q", path]
            if cmd:
                try:
                    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self._play_proc = proc
                    while not self._stop_evt.is_set() and proc.poll() is None:
                        time.sleep(0.05)
                    if self._stop_evt.is_set() and proc.poll() is None:
                        proc.terminate()
                except Exception:
                    pass
                finally:
                    self._play_proc = None
            return
        winmm = ctypes.windll.winmm
        winmm.mciSendStringW(f"close {self._alias}", None, 0, None)
        escaped = path.replace('"', "")
        err = winmm.mciSendStringW(f'open "{escaped}" type mpegvideo alias {self._alias}', None, 0, None)
        if err != 0:
            return
        winmm.mciSendStringW(f"play {self._alias}", None, 0, None)
        buf = ctypes.create_unicode_buffer(64)
        while not self._stop_evt.is_set():
            time.sleep(0.05)
            winmm.mciSendStringW(f"status {self._alias} mode", buf, 64, None)
            if buf.value.strip().lower() not in ("playing", "seeking"):
                break
        winmm.mciSendStringW(f"close {self._alias}", None, 0, None)

    def _speak_edge(self, text: str) -> bool:
        try:
            import edge_tts

            tmp_dir = APP_DIR / ".tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(suffix=".mp3", prefix="skydive_tts_", dir=str(tmp_dir))
            os.close(fd)

            async def _synth():
                comm = edge_tts.Communicate(
                    text,
                    voice=self.cfg.tts_voice,
                    rate=self.cfg.tts_rate,
                )
                await comm.save(tmp_path)

            asyncio.run(_synth())
            if self._stop_evt.is_set():
                return True
            self._play_mp3_mci(tmp_path)
            return True
        except Exception:
            return False
        finally:
            if "tmp_path" in locals() and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    def _speak_sapi(self, text: str) -> None:
        if sys.platform == "darwin" and shutil.which("say"):
            try:
                proc = subprocess.Popen(["say", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._play_proc = proc
                while not self._stop_evt.is_set() and proc.poll() is None:
                    time.sleep(0.05)
                if self._stop_evt.is_set() and proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
            finally:
                self._play_proc = None
            return
        if sys.platform != "win32":
            for tool in ("espeak-ng", "espeak", "spd-say"):
                if shutil.which(tool):
                    try:
                        proc = subprocess.Popen([tool, text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        self._play_proc = proc
                        while not self._stop_evt.is_set() and proc.poll() is None:
                            time.sleep(0.05)
                        if self._stop_evt.is_set() and proc.poll() is None:
                            proc.terminate()
                    except Exception:
                        pass
                    finally:
                        self._play_proc = None
                    return
            return
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            voice = comtypes.client.CreateObject("SAPI.SpVoice")
            voice.Rate = 2
            # SVSFlagsAsync = 1
            voice.Speak(text, 1)
            while not self._stop_evt.is_set():
                if voice.WaitUntilDone(80):
                    break
            if self._stop_evt.is_set():
                # SVSFPurgeBeforeSpeak = 2
                voice.Speak("", 2)
        except Exception:
            pass


class SpeechTranscriber:
    """Multi-profile STT engine: Cloud Whisper API -> Local SenseVoiceSmall ONNX (~120ms!) -> Local faster-whisper."""

    def __init__(self, cfg: VoiceConfig, tuning: ProfileTuning) -> None:
        self.cfg = cfg
        self.tuning = tuning
        self._sense_voice = None
        self._sense_voice_failed = False
        self._whisper_model = None
        self._whisper_load_failed = False
        self._whisper_load_error: Optional[str] = None
        self._load_lock = threading.Lock()
        self._decode_lock = threading.Lock()
        self._http = httpx.Client(http2=True, timeout=httpx.Timeout(20.0, connect=6.0))

    def _ensure_sense_voice(self, on_status: Optional[Callable[[str], None]] = None):
        with self._load_lock:
            if self._sense_voice is not None or self._sense_voice_failed:
                return self._sense_voice
            try:
                sv_dir = APP_DIR / ".models" / "sense-voice-int8"
                model_path = sv_dir / "model.int8.onnx"
                tokens_path = sv_dir / "tokens.txt"
                if not (model_path.exists() and tokens_path.exists()):
                    # Auto-download 0.1s offline SenseVoiceSmall int8 ONNX on first voice use!
                    if not self._download_sense_voice_models(sv_dir, on_status=on_status):
                        self._sense_voice_failed = True
                        return None
                import sherpa_onnx  # type: ignore

                self._sense_voice = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(model_path),
                    tokens=str(tokens_path),
                    num_threads=4,
                    use_itn=True,
                    language="zh",
                )
                return self._sense_voice
            except Exception:
                self._sense_voice_failed = True
                return None

    def _download_sense_voice_models(
        self,
        dest_dir,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Auto-fetch 239MB SenseVoiceSmall int8 ONNX weights on first voice activation."""
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            repo = "pengzhendong/sherpa-onnx-sense-voice-zh-en-ja-ko-yue"
            with httpx.Client(follow_redirects=True, timeout=120.0) as client:
                for fn in ("tokens.txt", "model.int8.onnx"):
                    target = dest_dir / fn
                    if target.exists() and target.stat().st_size > 0:
                        continue
                    tmp_target = dest_dir / f"{fn}.part"
                    url = f"https://modelscope.cn/models/{repo}/resolve/master/{fn}"
                    if on_status:
                        on_status(f"🎤 首次开启语音，正在自动下载离线模型 ({fn})…")
                    with client.stream("GET", url) as resp:
                        resp.raise_for_status()
                        total = int(resp.headers.get("content-length") or 0)
                        got = 0
                        last_pct = -1
                        with tmp_target.open("wb") as fh:
                            for chunk in resp.iter_bytes(512 * 1024):
                                fh.write(chunk)
                                got += len(chunk)
                                if total > 0 and on_status:
                                    pct = int(got * 100 / total)
                                    if pct >= last_pct + 5:
                                        last_pct = pct
                                        on_status(f"🎤 首次自动下载 0.1s 离线语音模型 ({pct}%)…")
                    tmp_target.replace(target)
            return (dest_dir / "model.int8.onnx").exists() and (dest_dir / "tokens.txt").exists()
        except Exception:
            return False

    def _ensure_local_whisper(self):
        with self._load_lock:
            if self._whisper_model is not None or self._whisper_load_failed:
                return self._whisper_model
            try:
                model_dir = APP_DIR / ".models"
                model_dir.mkdir(parents=True, exist_ok=True)
                os.environ.setdefault("HF_HOME", str(model_dir))
                os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
                from faster_whisper import WhisperModel  # type: ignore

                model_size = self.cfg.local_whisper_model or self.tuning.whisper_model or "small"
                local_path = model_dir / f"faster-whisper-{model_size}"
                model_source = (
                    str(local_path)
                    if (local_path / "model.bin").exists()
                    else model_size
                )
                device = self.tuning.whisper_device
                compute = self.tuning.whisper_compute_type
                try:
                    self._whisper_model = WhisperModel(
                        model_source,
                        device=device,
                        compute_type=compute,
                        cpu_threads=4,
                        download_root=str(model_dir),
                        local_files_only=(local_path / "model.bin").exists(),
                    )
                except Exception:
                    self._whisper_model = WhisperModel(
                        model_source,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=4,
                        download_root=str(model_dir),
                        local_files_only=(local_path / "model.bin").exists(),
                    )
                return self._whisper_model
            except Exception as exc:
                self._whisper_load_error = str(exc)
                self._whisper_load_failed = True
                return None

    def warmup_async(self, on_ready: Optional[Callable[[str], None]] = None) -> None:
        if self.cfg.stt_mode.lower() in ("off", "cloud"):
            return

        def _load():
            if on_ready:
                on_ready("🎤 正在预热本地极速语音模型…")
            sv = self._ensure_sense_voice(on_status=on_ready)
            if sv is not None:
                if on_ready:
                    on_ready("🎤 极速语音已就绪 (~0.1s 识别 · 说完停顿 1 秒自动执行)")
                return
            m = self._ensure_local_whisper()
            if on_ready:
                if m is not None:
                    on_ready("🎤 语音已就绪，请直接说话！（支持随时插话打断）")
                else:
                    on_ready("⚠ 本地语音模型加载失败，请检查网络或配置云端 STT")

        threading.Thread(target=_load, daemon=True, name="VoiceWarmup").start()

    def active_backend_label(self) -> str:
        mode = self.cfg.stt_mode.lower()
        if mode == "off":
            return "STT 已关闭"
        if mode == "cloud" or (mode == "auto" and self.cfg.cloud_stt_url.strip()):
            return f"云端 Whisper ({self.cfg.cloud_stt_model})"
        try:
            __import__("sherpa_onnx")
            return "本地极速 SenseVoice (0.1s)"
        except Exception:
            pass
        try:
            __import__("faster_whisper")
            return f"本地 Whisper ({self.tuning.whisper_device}/{self.cfg.local_whisper_model})"
        except Exception:
            return "未安装本地语音引擎（可在设置填入云端 STT 或运行安装脚本）"

    def transcribe(self, audio_f32: np.ndarray) -> tuple[str, float, Optional[str]]:
        """Returns (text, elapsed_ms, error_message_or_none)."""
        t0 = time.perf_counter()
        mode = self.cfg.stt_mode.lower()
        if mode == "off":
            return "", 0.0, "语音识别已关闭"

        use_cloud = mode == "cloud" or (
            mode == "auto" and bool(self.cfg.cloud_stt_url.strip()) and self.tuning.prefer_cloud_stt
        )

        if use_cloud and self.cfg.cloud_stt_url.strip():
            try:
                wav_bytes = _pcm_float32_to_wav_bytes(audio_f32)
                headers = {}
                if self.cfg.cloud_stt_api_key.strip():
                    headers["Authorization"] = f"Bearer {self.cfg.cloud_stt_api_key.strip()}"
                url = self.cfg.cloud_stt_url.rstrip("/")
                if not url.endswith("/audio/transcriptions"):
                    url = f"{url}/audio/transcriptions"
                resp = self._http.post(
                    url,
                    headers=headers,
                    data={"model": self.cfg.cloud_stt_model, "language": "zh"},
                    files={"file": ("speech.wav", wav_bytes, "audio/wav")},
                )
                resp.raise_for_status()
                payload = resp.json()
                text = (payload.get("text") or "").strip()
                return text, (time.perf_counter() - t0) * 1000.0, None
            except Exception as exc:
                if mode == "cloud":
                    return "", (time.perf_counter() - t0) * 1000.0, f"云端 STT 失败: {exc}"

        # Ultra-fast local SenseVoiceSmall ONNX (~100-150ms on CPU, SOTA Chinese + English!)
        sv = self._ensure_sense_voice()
        if sv is not None:
            try:
                with self._decode_lock:
                    stream = sv.create_stream()
                    stream.accept_waveform(SAMPLE_RATE, np.ascontiguousarray(audio_f32, dtype=np.float32))
                    sv.decode_stream(stream)
                    ev = getattr(stream.result, "event", "") or ""
                    raw_text = (getattr(stream.result, "text", "") or "").strip()
                if ev in ("<|BGM|>", "<|Laughter|>", "<|Applause|>", "<|Cough|>", "<|Sneeze|>", "<|Cry|>"):
                    return "", (time.perf_counter() - t0) * 1000.0, None
                text = filter_whisper_transcript(raw_text=raw_text)
                return text, (time.perf_counter() - t0) * 1000.0, None
            except Exception:
                pass

        model = self._ensure_local_whisper()
        if model is not None:
            try:
                with self._decode_lock:
                    seg_iter, _info = model.transcribe(
                        audio_f32,
                        language="zh",
                        initial_prompt=(
                            "普通话简体中文电脑操作指令：Edge、Chrome、Word、Gemini、Jupiter、"
                            "华硕管家、记事本、浏览器、桌面、搜索、马斯克、关掉上一个任务、继续、暂停。"
                        ),
                        condition_on_previous_text=False,
                        no_speech_threshold=0.55,
                        log_prob_threshold=-0.85,
                        vad_filter=False,
                        beam_size=2,
                        best_of=1,
                    )
                    segments = list(seg_iter)
                text = filter_whisper_transcript(segments=segments)
                return text, (time.perf_counter() - t0) * 1000.0, None
            except Exception as exc:
                return "", (time.perf_counter() - t0) * 1000.0, f"本地 Whisper 失败: {exc}"

        detail = f": {self._whisper_load_error}" if self._whisper_load_error else ""
        return (
            "",
            (time.perf_counter() - t0) * 1000.0,
            f"本地语音识别不可用{detail}",
        )


class VoiceListener:
    """Continuous low-latency microphone listener with ambient calibration, hysteresis VAD, echo guard, and barge-in."""

    def __init__(
        self,
        cfg: VoiceConfig,
        transcriber: SpeechTranscriber,
        on_level: Optional[Callable[[float], None]] = None,
        on_barge_in: Optional[Callable[[], None]] = None,
        on_transcript: Optional[Callable[[str, float], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        is_ai_busy_fn: Optional[Callable[[], bool]] = None,
        is_speaker_active_fn: Optional[Callable[[], bool]] = None,
        on_barge_in_cancelled: Optional[Callable[[], None]] = None,
    ) -> None:
        self.cfg = cfg
        self.transcriber = transcriber
        self.on_level = on_level
        self.on_barge_in = on_barge_in
        self.on_transcript = on_transcript
        self.on_status = on_status
        self.is_ai_busy_fn = is_ai_busy_fn
        self.is_speaker_active_fn = is_speaker_active_fn
        self.on_barge_in_cancelled = on_barge_in_cancelled

        self._running = False
        self._stream = None
        self._lock = threading.Lock()
        self._preroll: collections.deque[np.ndarray] = collections.deque(maxlen=12)  # 360ms
        self._speech_frames: list[np.ndarray] = []
        self._in_speech = False
        self._onset_frames = 0
        self._speech_frame_count = 0
        self._silence_frame_count = 0
        self._peak_rms = 0.0
        self._barge_in_fired = False
        self._noise_floor = 0.008
        self._calib_samples: list[float] = []
        self._calib_frames_needed = 15  # 450ms ambient noise calibration on mic start
        # Streaming incremental STT state (live captions while speaking + 0ms speculative reuse on silence!)
        self._utterance_id: int = 0
        self._partial_inflight: bool = False
        self._last_partial_ts: float = 0.0
        self._last_partial_voiced_count: int = 0
        self._last_partial_text: str = ""
        self._last_partial_ms: float = 0.0

    @property
    def is_listening(self) -> bool:
        return self._running

    def start(self) -> tuple[bool, str]:
        if self._running:
            return True, "语音监听已开启"
        try:
            import sounddevice as sd

            self._running = True
            self._in_speech = False
            self._onset_frames = 0
            self._speech_frame_count = 0
            self._silence_frame_count = 0
            self._peak_rms = 0.0
            self._barge_in_fired = False
            self._calib_samples = []
            self._speech_frames.clear()
            self._preroll.clear()
            self._stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=FRAME_SAMPLES,
                callback=self._audio_callback,
            )
            self._stream.start()
            self.transcriber.warmup_async(on_ready=self.on_status)
            return True, f"麦克风已开启 · {self.transcriber.active_backend_label()}"
        except Exception as exc:
            self._running = False
            return False, f"无法打开麦克风: {exc}"

    def stop(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _audio_callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if not self._running:
            return
        self._process_audio_chunk(indata[:, 0].copy())

    def _process_audio_chunk(self, chunk: np.ndarray, async_stt: bool = True) -> None:
        rms = float(np.sqrt(np.mean(chunk * chunk) + 1e-12))

        if self.on_level:
            norm_level = min(1.0, rms / max(0.06, self.cfg.vad_energy_threshold * 3.0))
            self.on_level(norm_level)

        # Initial 450ms ambient floor calibration right after mic opens
        if len(self._calib_samples) < self._calib_frames_needed:
            self._calib_samples.append(rms)
            self._preroll.append(chunk)
            if len(self._calib_samples) == self._calib_frames_needed:
                self._noise_floor = max(0.004, float(np.median(self._calib_samples)))
            return

        speaker_active = bool(self.is_speaker_active_fn and self.is_speaker_active_fn())
        ai_busy = bool(self.is_ai_busy_fn and self.is_ai_busy_fn())
        if speaker_active:
            guard = 2.6  # Strong echo suppression only while TTS/beep plays or cools down
        elif ai_busy:
            guard = 1.15  # Gentle guard while AI clicks/types so user voice still interrupts easily
        else:
            guard = 1.0

        # Dual-threshold hysteresis: balanced bar to START speech, softer bar to KEEP speaking
        start_thresh = max(self.cfg.vad_energy_threshold * guard, self._noise_floor * 2.4)
        keep_thresh = max(self.cfg.vad_energy_threshold * 0.50 * guard, self._noise_floor * 1.6)

        if not self._in_speech:
            self._preroll.append(chunk)
            if rms >= start_thresh:
                self._onset_frames += 1
                # Require 2 consecutive voiced frames (60ms) to ignore single mouse clicks / key taps
                if self._onset_frames >= 2:
                    self._in_speech = True
                    self._utterance_id += 1
                    self._speech_frame_count = self._onset_frames
                    self._silence_frame_count = 0
                    self._peak_rms = rms
                    self._barge_in_fired = False
                    self._partial_inflight = False
                    self._last_partial_ts = 0.0
                    self._last_partial_voiced_count = 0
                    self._last_partial_text = ""
                    self._last_partial_ms = 0.0
                    self._speech_frames = list(self._preroll)
                    if self.on_status:
                        self.on_status("🎤 正在听你说…（边说边识别 · 停顿 1 秒自动执行）")
            else:
                self._onset_frames = 0
                if not speaker_active:
                    self._noise_floor = 0.96 * self._noise_floor + 0.04 * rms
        else:
            self._speech_frames.append(chunk)
            if rms > self._peak_rms:
                self._peak_rms = rms

            if rms >= keep_thresh:
                self._speech_frame_count += 1
                self._silence_frame_count = 0
                # Trigger barge-in after ~210ms (7 voiced frames) of confirmed human speech
                if (
                    self.cfg.barge_in
                    and not self._barge_in_fired
                    and self._speech_frame_count >= 7
                    and ai_busy
                    and not speaker_active
                ):
                    self._barge_in_fired = True
                    if self.on_barge_in:
                        threading.Thread(target=self.on_barge_in, daemon=True).start()

                # Live streaming partial transcript while user is actively speaking longer sentences
                now_ts = time.perf_counter()
                if (
                    async_stt
                    and not self._partial_inflight
                    and self._speech_frame_count >= 16
                    and (self._speech_frame_count - self._last_partial_voiced_count) >= 16
                    and (now_ts - self._last_partial_ts) >= 0.55
                ):
                    self._partial_inflight = True
                    self._last_partial_ts = now_ts
                    snap_audio = np.concatenate(self._speech_frames)
                    utt_id = self._utterance_id
                    v_cnt = self._speech_frame_count
                    threading.Thread(
                        target=self._run_partial_stt,
                        args=(utt_id, snap_audio, v_cnt),
                        daemon=True,
                        name="VoicePartialSTT",
                    ).start()
            else:
                self._silence_frame_count += 1
                silence_frames_needed = max(16, int(self.cfg.vad_silence_ms / FRAME_MS))
                # Speculative streaming STT: transcribe during mid-speech or right at 210ms of silence
                # so live captions appear immediately AND final dispatch at 1.0s is 0ms!
                now_ts = time.perf_counter()
                should_speculate = (
                    async_stt
                    and not self._partial_inflight
                    and self._speech_frame_count >= 7
                    and self._speech_frame_count > self._last_partial_voiced_count
                    and (
                        self._silence_frame_count == 7
                        or (now_ts - self._last_partial_ts >= 0.45 and (self._speech_frame_count - self._last_partial_voiced_count) >= 12)
                    )
                )
                if should_speculate:
                    self._partial_inflight = True
                    self._last_partial_ts = now_ts
                    snap_audio = np.concatenate(self._speech_frames)
                    utt_id = self._utterance_id
                    v_cnt = self._speech_frame_count
                    threading.Thread(
                        target=self._run_partial_stt,
                        args=(utt_id, snap_audio, v_cnt),
                        daemon=True,
                        name="VoicePartialSTT",
                    ).start()

                if self._silence_frame_count >= silence_frames_needed:
                    captured = np.concatenate(self._speech_frames)
                    voiced_frames = self._speech_frame_count
                    peak_rms = self._peak_rms
                    had_barge_in = self._barge_in_fired
                    cached_text = (
                        self._last_partial_text
                        if (self._last_partial_voiced_count == voiced_frames and not self._partial_inflight)
                        else ""
                    )
                    cached_ms = self._last_partial_ms
                    self._utterance_id += 1
                    self._in_speech = False
                    self._onset_frames = 0
                    self._speech_frames = []
                    self._speech_frame_count = 0
                    self._silence_frame_count = 0
                    self._peak_rms = 0.0
                    self._barge_in_fired = False
                    self._last_partial_text = ""
                    self._last_partial_voiced_count = 0
                    # Require >= 210ms (7 frames) of real speech and clear peak above threshold
                    if voiced_frames >= 7 and peak_rms >= self.cfg.vad_energy_threshold * 1.05:
                        if cached_text:
                            # Zero-latency speculative hit! Already transcribed during the 1s pause!
                            if self.on_transcript:
                                self.on_transcript(cached_text, cached_ms)
                        elif async_stt:
                            threading.Thread(
                                target=self._process_utterance,
                                args=(captured, had_barge_in),
                                daemon=True,
                                name="VoiceSTT",
                            ).start()
                        else:
                            self._process_utterance(captured, had_barge_in=had_barge_in)
                    else:
                        if had_barge_in and self.on_barge_in_cancelled:
                            self.on_barge_in_cancelled()
                        elif self.on_status:
                            self.on_status("🎤 麦克风监听中（已忽略短暂杂音）")

    def _run_partial_stt(self, utt_id: int, audio_f32: np.ndarray, voiced_count: int) -> None:
        try:
            text, elapsed_ms, err = self.transcriber.transcribe(audio_f32)
            if err or utt_id != self._utterance_id or not self._in_speech:
                return
            cleaned = filter_whisper_transcript(raw_text=text)
            self._last_partial_voiced_count = voiced_count
            self._last_partial_text = cleaned
            self._last_partial_ms = elapsed_ms
            if cleaned and self.on_status:
                self.on_status(f"🎤 实时识别: 「{cleaned}」…")
        finally:
            self._partial_inflight = False

    def _process_utterance(self, audio_f32: np.ndarray, had_barge_in: bool = False) -> None:
        if self.on_status:
            self.on_status("正在识别语音…")
        text, elapsed_ms, err = self.transcriber.transcribe(audio_f32)
        if err:
            if had_barge_in and self.on_barge_in_cancelled:
                self.on_barge_in_cancelled()
            elif self.on_status:
                self.on_status(err)
            return
        cleaned = filter_whisper_transcript(raw_text=text)
        if not cleaned:
            if had_barge_in and self.on_barge_in_cancelled:
                self.on_barge_in_cancelled()
            elif self.on_status:
                self.on_status("🎤 已过滤环境杂音，继续监听中…")
            return
        if self.on_transcript:
            self.on_transcript(cleaned, elapsed_ms)
