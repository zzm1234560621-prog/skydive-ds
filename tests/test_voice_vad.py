"""Unit tests for voice VAD anti-false-trigger, mid-sentence pause tolerance, and Whisper hallucination filter."""

from types import SimpleNamespace

import numpy as np

from skydive_ds.config import VoiceConfig
from skydive_ds.voice import FRAME_SAMPLES, VoiceListener, filter_whisper_transcript


class _FakeTranscriber:
    def __init__(self, reply: str = "打开浏览器查看英语作业") -> None:
        self.reply = reply
        self.calls: int = 0

    def transcribe(self, audio_f32: np.ndarray):
        self.calls += 1
        return self.reply, 120.0, None


def _frame(amplitude: float) -> np.ndarray:
    # Constant RMS equal to amplitude
    return np.full(FRAME_SAMPLES, amplitude, dtype=np.float32)


def _calibrate(listener: VoiceListener, ambient: float = 0.006) -> None:
    for _ in range(15):
        listener._process_audio_chunk(_frame(ambient), async_stt=False)


def test_whisper_hallucination_and_confidence_filter():
    noisy_segs = [
        SimpleNamespace(text="我以为是一个来的", no_speech_prob=0.72, avg_logprob=-0.5, compression_ratio=1.2),
        SimpleNamespace(text="把皮包扒下来", no_speech_prob=0.20, avg_logprob=-1.25, compression_ratio=1.4),
    ]
    assert filter_whisper_transcript(segments=noisy_segs) == ""

    assert filter_whisper_transcript(raw_text="谢谢观看，请不吝点赞订阅") == ""
    assert filter_whisper_transcript(raw_text="以下是普通话简体中文电脑操作指令") == ""
    assert filter_whisper_transcript(raw_text="嗯。") == ""

    assert filter_whisper_transcript(raw_text="停") == "停"
    assert filter_whisper_transcript(raw_text="继续") == "继续"
    good_segs = [
        SimpleNamespace(text="帮我把刚才的回答保存到桌面", no_speech_prob=0.05, avg_logprob=-0.22, compression_ratio=1.1),
    ]
    assert filter_whisper_transcript(segments=good_segs) == "帮我把刚才的回答保存到桌面"


def test_ignores_ambient_noise_and_short_click_spikes():
    tx = _FakeTranscriber()
    received: list[str] = []
    cfg = VoiceConfig(vad_energy_threshold=0.014, vad_silence_ms=1000)
    listener = VoiceListener(cfg=cfg, transcriber=tx, on_transcript=lambda t, _ms: received.append(t))
    _calibrate(listener, ambient=0.005)

    for i in range(100):
        amp = 0.035 if i in (20, 55) else 0.008
        listener._process_audio_chunk(_frame(amp), async_stt=False)

    assert tx.calls == 0
    assert received == []


def test_mid_sentence_pause_does_not_cut_off_speech():
    tx = _FakeTranscriber(reply="帮我先打开Word再把刚才的回答贴进去")
    received: list[str] = []
    cfg = VoiceConfig(vad_energy_threshold=0.014, vad_silence_ms=1000)
    listener = VoiceListener(cfg=cfg, transcriber=tx, on_transcript=lambda t, _ms: received.append(t))
    _calibrate(listener, ambient=0.005)

    for _ in range(15):
        listener._process_audio_chunk(_frame(0.019), async_stt=False)
    for _ in range(22):
        listener._process_audio_chunk(_frame(0.005), async_stt=False)
    assert tx.calls == 0
    assert received == []

    for _ in range(15):
        listener._process_audio_chunk(_frame(0.019), async_stt=False)
    for _ in range(35):
        listener._process_audio_chunk(_frame(0.005), async_stt=False)

    assert tx.calls == 1
    assert received == ["帮我先打开Word再把刚才的回答贴进去"]


def test_speaker_echo_guard_blocks_self_tts_trigger():
    tx = _FakeTranscriber()
    received: list[str] = []
    cfg = VoiceConfig(vad_energy_threshold=0.014, vad_silence_ms=1000)
    listener = VoiceListener(
        cfg=cfg,
        transcriber=tx,
        on_transcript=lambda t, _ms: received.append(t),
        is_speaker_active_fn=lambda: True,
    )
    _calibrate(listener, ambient=0.005)

    for _ in range(30):
        listener._process_audio_chunk(_frame(0.030), async_stt=False)
    for _ in range(40):
        listener._process_audio_chunk(_frame(0.005), async_stt=False)

    assert tx.calls == 0
    assert received == []


def test_false_alarm_barge_in_noise_triggers_auto_resume_callback():
    tx = _FakeTranscriber(reply="")
    events: list[str] = []
    cfg = VoiceConfig(vad_energy_threshold=0.014, vad_silence_ms=1000, barge_in=True)
    listener = VoiceListener(
        cfg=cfg,
        transcriber=tx,
        on_barge_in=lambda: events.append("barge_in"),
        on_barge_in_cancelled=lambda: events.append("auto_resume"),
        on_transcript=lambda t, _ms: events.append(f"text:{t}"),
        is_ai_busy_fn=lambda: True,
    )
    _calibrate(listener, ambient=0.005)

    for _ in range(10):
        listener._process_audio_chunk(_frame(0.03), async_stt=False)
    for _ in range(36):
        listener._process_audio_chunk(_frame(0.005), async_stt=False)

    assert "auto_resume" in events
    assert not any(e.startswith("text:") for e in events)
