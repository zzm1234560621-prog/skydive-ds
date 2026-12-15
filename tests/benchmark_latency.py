"""Local latency benchmark: measures screen capture + WebP encode + Windows UIA + hardware profile."""

from __future__ import annotations

import time

from skydive_ds.capture import ScreenCapturer, enable_dpi_awareness
from skydive_ds.config import AppConfig
from skydive_ds.hardware import detect_hardware, resolve_profile
from skydive_ds.uia import WindowsUiaInspector


def main() -> None:
    enable_dpi_awareness()
    cfg = AppConfig.load()
    hw = detect_hardware(prefer_cloud=cfg.hardware.prefer_cloud)
    tuning = resolve_profile(cfg.hardware.profile, hw, prefer_cloud=cfg.hardware.prefer_cloud)

    print("=== Skydive-DS 本地管线延迟基准 ===")
    print(f"GPU: {', '.join(hw.gpu_names) or 'N/A'}")
    print(f"生效档位: {tuning.label}")

    capturer = ScreenCapturer(cfg.capture)
    uia = WindowsUiaInspector(enable_local_ocr=tuning.enable_local_ocr)

    # Warmup
    capturer.capture()

    cap_times = []
    sizes = []
    last_frame = None
    for _ in range(5):
        f = capturer.capture()
        cap_times.append(f.capture_ms)
        sizes.append(f.raw_bytes_len / 1024.0)
        last_frame = f

    assert last_frame is not None
    snap = uia.inspect_foreground(last_frame.rect)

    t0 = time.perf_counter()
    capturer.grab_thumbnail(last_frame.rect)
    diff_ms = (time.perf_counter() - t0) * 1000.0

    print(
        f"抓屏 + {cfg.capture.image_format.upper()} 压缩 ({last_frame.encoded_size[0]}x{last_frame.encoded_size[1]}): "
        f"平均 {sum(cap_times)/len(cap_times):.1f} ms | 平均体积 {sum(sizes)/len(sizes):.1f} KB"
    )
    print(f"帧差监控单帧采样: {diff_ms:.1f} ms")
    print(
        f"Windows UIA 活动窗口探测 ({snap.process_name}): "
        f"{snap.elapsed_ms:.1f} ms | 提取到 {len(snap.elements)} 个控件 | 指纹 {snap.fingerprint}"
    )


if __name__ == "__main__":
    main()
