"""Hardware detection and multi-tier execution profiles (cloud / igpu / nvidia)."""

from __future__ import annotations

import platform
import shutil
import subprocess
from dataclasses import dataclass
from typing import Literal

HardwareProfileName = Literal["cloud", "igpu", "nvidia"]


@dataclass(frozen=True)
class HardwareInfo:
    os_name: str
    cpu_arch: str
    gpu_names: tuple[str, ...]
    has_nvidia: bool
    has_igpu: bool
    has_cuda_ort: bool
    has_dml_ort: bool
    has_faster_whisper: bool
    has_rapidocr: bool
    recommended_profile: HardwareProfileName


@dataclass(frozen=True)
class ProfileTuning:
    name: HardwareProfileName
    label: str
    description: str
    whisper_device: str
    whisper_compute_type: str
    whisper_model: str
    enable_local_ocr: bool
    capture_max_width: int
    capture_max_height: int
    diff_fps: int
    prefer_cloud_stt: bool


PROFILE_PRESETS: dict[HardwareProfileName, ProfileTuning] = {
    "cloud": ProfileTuning(
        name="cloud",
        label="Cloud-First (云端极速版)",
        description="默认主力档：视觉与推理全走云端高速 DeepSeek Flash，本地仅保留毫秒级 UIA + 抓屏 + 轻量语音。",
        whisper_device="cpu",
        whisper_compute_type="int8",
        whisper_model="base",
        enable_local_ocr=False,
        capture_max_width=1280,
        capture_max_height=800,
        diff_fps=20,
        prefer_cloud_stt=True,
    ),
    "igpu": ProfileTuning(
        name="igpu",
        label="iGPU / Arc 核显混合版",
        description="适配 Intel Arc / AMD 核显轻薄本：云端主脑 + 本地 DirectML/CPU 轻量 OCR、UIA 速点与本地语音。",
        whisper_device="cpu",
        whisper_compute_type="int8",
        whisper_model="small",
        enable_local_ocr=True,
        capture_max_width=1280,
        capture_max_height=800,
        diff_fps=24,
        prefer_cloud_stt=False,
    ),
    "nvidia": ProfileTuning(
        name="nvidia",
        label="NVIDIA CUDA 独显满血版",
        description="独显极限低延迟档：云端主脑 + CUDA FP16 极速本地 ASR (<80ms) + GPU 本地 OCR/定位加速 + 30fps 盯帧。",
        whisper_device="cuda",
        whisper_compute_type="float16",
        whisper_model="small",
        enable_local_ocr=True,
        capture_max_width=1366,
        capture_max_height=768,
        diff_fps=30,
        prefer_cloud_stt=False,
    ),
}


def _detect_gpu_names() -> tuple[str, ...]:
    names: list[str] = []
    if platform.system() == "Windows":
        try:
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_VideoController).Name",
                ],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            for line in out.splitlines():
                cleaned = line.strip()
                if cleaned:
                    names.append(cleaned)
        except Exception:
            pass
    elif platform.system() == "Darwin":
        try:
            out = subprocess.check_output(
                ["system_profiler", "SPDisplaysDataType"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            for line in out.splitlines():
                if "Chipset Model:" in line:
                    cleaned = line.split(":", 1)[1].strip()
                    if cleaned and cleaned not in names:
                        names.append(cleaned)
        except Exception:
            pass
    elif platform.system() == "Linux" and shutil.which("lspci"):
        try:
            out = subprocess.check_output(["lspci"], stderr=subprocess.DEVNULL, text=True, timeout=2)
            for line in out.splitlines():
                if "VGA compatible controller" in line or "3D controller" in line:
                    cleaned = line.split(":", 2)[-1].strip()
                    if cleaned and cleaned not in names:
                        names.append(cleaned)
        except Exception:
            pass
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2,
            )
            for line in out.splitlines():
                cleaned = line.strip()
                if cleaned and cleaned not in names:
                    names.append(cleaned)
        except Exception:
            pass
    return tuple(names)


def _check_module(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _detect_ort_providers() -> tuple[bool, bool]:
    try:
        import onnxruntime as ort  # type: ignore

        providers = set(ort.get_available_providers())
        return ("CUDAExecutionProvider" in providers, "DmlExecutionProvider" in providers)
    except Exception:
        return (False, False)


def detect_hardware(prefer_cloud: bool = True) -> HardwareInfo:
    gpu_names = _detect_gpu_names()
    lower = " ".join(gpu_names).lower()
    has_nvidia = "nvidia" in lower or "geforce" in lower or "rtx" in lower or "quadro" in lower
    has_igpu = any(k in lower for k in ("intel", "arc", "iris", "uhd", "radeon", "amd"))
    has_cuda_ort, has_dml_ort = _detect_ort_providers()
    has_fw = _check_module("faster_whisper")
    has_ocr = _check_module("rapidocr_onnxruntime")

    if prefer_cloud:
        recommended: HardwareProfileName = "cloud"
    elif has_nvidia:
        recommended = "nvidia"
    elif has_igpu:
        recommended = "igpu"
    else:
        recommended = "cloud"

    return HardwareInfo(
        os_name=platform.platform(),
        cpu_arch=platform.machine(),
        gpu_names=gpu_names,
        has_nvidia=has_nvidia,
        has_igpu=has_igpu,
        has_cuda_ort=has_cuda_ort,
        has_dml_ort=has_dml_ort,
        has_faster_whisper=has_fw,
        has_rapidocr=has_ocr,
        recommended_profile=recommended,
    )


def resolve_profile(requested: str, hw: HardwareInfo, prefer_cloud: bool = True) -> ProfileTuning:
    req = (requested or "auto").lower().strip()
    if req in PROFILE_PRESETS:
        return PROFILE_PRESETS[req]  # type: ignore[index]
    if prefer_cloud:
        return PROFILE_PRESETS["cloud"]
    return PROFILE_PRESETS[hw.recommended_profile]
