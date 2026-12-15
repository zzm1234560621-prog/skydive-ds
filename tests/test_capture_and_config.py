"""Unit tests for capture coordinate math, frame diff, history image pruning, and hardware profiles."""

import numpy as np

from skydive_ds.capture import FrameRect, compute_dirty_box, compute_frame_diff
from skydive_ds.config import AppConfig
from skydive_ds.hardware import HardwareInfo, resolve_profile
from skydive_ds.llm_client import prune_history_images


def test_frame_rect_mapping():
    rect = FrameRect(left=100, top=50, width=2000, height=1000)
    assert rect.norm_to_phys(0, 0) == (100, 50)
    assert rect.norm_to_phys(500, 500) == (1100, 550)
    assert rect.norm_to_phys(1000, 1000) == (2100, 1050)
    assert rect.phys_to_norm(1100, 550) == (500, 500)
    # Native 1280x800 image pixel mapping on 2880x1800 3K display
    rect3k = FrameRect(left=0, top=0, width=2880, height=1800)
    assert rect3k.img_to_phys(640, 400, 1280, 800) == (1440, 900)
    assert rect3k.img_to_phys(1243, 92, 1280, 800) == (2797, 207)


def test_frame_diff_and_dirty_box():
    a = np.zeros((90, 160), dtype=np.uint8)
    b = a.copy()
    assert compute_frame_diff(a, b) == 0.0
    assert compute_dirty_box(a, b) is None

    b[40:50, 80:100] = 200
    assert compute_frame_diff(a, b) > 0.5
    box = compute_dirty_box(a, b)
    assert box is not None
    x0, y0, x1, y1 = box
    assert 450 <= x0 <= 520 and 580 <= x1 <= 660
    assert 400 <= y0 <= 460 and 540 <= y1 <= 600


def test_prune_history_images():
    msgs = []
    for i in range(5):
        msgs.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"step {i}"},
                    {"type": "image_url", "image_url": {"url": f"data:image/webp;base64,IMG{i}"}},
                ],
            }
        )
        msgs.append({"role": "assistant", "content": "C 100 100"})

    pruned = prune_history_images(msgs, max_images=2)
    remaining_imgs = [
        b["image_url"]["url"]
        for m in pruned
        if isinstance(m["content"], list)
        for b in m["content"]
        if b.get("type") == "image_url"
    ]
    assert remaining_imgs == ["data:image/webp;base64,IMG3", "data:image/webp;base64,IMG4"]


def test_hardware_profile_resolution_and_config_roundtrip(tmp_path):
    hw_igpu = HardwareInfo(
        os_name="Windows",
        cpu_arch="AMD64",
        gpu_names=("Intel(R) Arc(TM) Graphics",),
        has_nvidia=False,
        has_igpu=True,
        has_cuda_ort=False,
        has_dml_ort=False,
        has_faster_whisper=False,
        has_rapidocr=False,
        recommended_profile="cloud",
    )
    assert resolve_profile("auto", hw_igpu, prefer_cloud=True).name == "cloud"
    assert resolve_profile("igpu", hw_igpu, prefer_cloud=True).name == "igpu"
    assert resolve_profile("nvidia", hw_igpu, prefer_cloud=True).name == "nvidia"

    cfg = AppConfig()
    cfg.api.model = "deepseek-v4.1-flash"
    p = tmp_path / "cfg.json"
    cfg.save(p)
    loaded = AppConfig.load(p)
    assert loaded.api.base_url == "https://opencode.ai/zen/go/v1"
    assert loaded.api.model == "deepseek-v4.1-flash"
