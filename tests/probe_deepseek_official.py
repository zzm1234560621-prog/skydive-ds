"""Live latency probe for official DeepSeek API (https://api.deepseek.com/v1)."""

from __future__ import annotations

import json
import os
import time

import httpx

from skydive_ds.capture import ScreenCapturer, enable_dpi_awareness
from skydive_ds.config import CaptureConfig


def main() -> None:
    enable_dpi_awareness()
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        print("Missing DEEPSEEK_API_KEY")
        return

    base = "https://api.deepseek.com/v1"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    with httpx.Client(http2=False, timeout=25.0) as client:
        r = client.get(f"{base}/models", headers=headers)
        print("GET /models ->", r.status_code)
        models = [m.get("id") for m in r.json().get("data", [])] if r.status_code == 200 else []
        print("Available models:", models)

        frame = ScreenCapturer(CaptureConfig()).capture()
        print(f"Frame: {frame.encoded_size} {frame.raw_bytes_len/1024:.1f}KB in {frame.capture_ms:.0f}ms")

        candidates = [
            m
            for m in ("deepseek-flash", "deepseek-v4.1-flash-1214", "deepseek-v4.1-flash", "deepseek-chat")
            if (not models or m in models)
        ]
        if not candidates and models:
            candidates = models[:3]

        for m in candidates:
            for effort_label, extra in (
                ("none", {"reasoning_effort": "none"}),
                ("default", {}),
            ):
                t0 = time.perf_counter()
                ttft = None
                text = ""
                rc = 0
                payload = {
                    "model": m,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "text",
                                    "text": "Output ONLY two lines:\nSAY 看见屏幕了\nH 640 400 测试",
                                },
                                {"type": "image_url", "image_url": {"url": frame.data_uri}},
                            ],
                        }
                    ],
                    "max_tokens": 64,
                    "temperature": 0.1,
                    "stream": True,
                    **extra,
                }
                with client.stream(
                    "POST", f"{base}/chat/completions", headers=headers, json=payload
                ) as sr:
                    if sr.status_code >= 400:
                        body = sr.read().decode("utf-8", errors="ignore")[:220]
                        print(f"{m} [{effort_label}] -> HTTP {sr.status_code}: {body}")
                        continue
                    for line in sr.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        d = line[5:].strip()
                        if d == "[DONE]":
                            break
                        try:
                            obj = json.loads(d)
                            delta = (obj.get("choices") or [{}])[0].get("delta", {})
                            rc += len(delta.get("reasoning_content") or "")
                            tok = delta.get("content") or ""
                            if tok:
                                if ttft is None:
                                    ttft = (time.perf_counter() - t0) * 1000.0
                                text += tok
                        except Exception:
                            pass
                total = (time.perf_counter() - t0) * 1000.0
                ttft_s = f"{ttft:.0f}ms" if ttft is not None else "N/A"
                print(
                    f"{m} [{effort_label}] -> OK | TTFT={ttft_s} | TOTAL={total:.0f}ms | "
                    f"reasoning={rc}ch | out={text.strip()!r}"
                )


if __name__ == "__main__":
    main()
