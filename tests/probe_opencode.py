"""Live vision streaming latency probe for OpenCode Zen / Go endpoints."""

from __future__ import annotations

import json
import os
import time

import httpx

from skydive_ds.capture import ScreenCapturer, enable_dpi_awareness
from skydive_ds.config import CaptureConfig


def main() -> None:
    enable_dpi_awareness()
    key = os.environ.get("OPENCODE_API_KEY", "").strip()
    if not key:
        print("Missing OPENCODE_API_KEY env var")
        return

    frame = ScreenCapturer(CaptureConfig()).capture()
    print(f"Captured {frame.encoded_size} {frame.raw_bytes_len/1024:.1f}KB in {frame.capture_ms:.0f}ms")

    tests = [
        ("https://opencode.ai/zen/v1/chat/completions", "deepseek-v4.1-flash-ultra-fast"),
        ("https://opencode.ai/zen/v1/chat/completions", "deepseek-v4.1-flash"),
        ("https://opencode.ai/zen/v1/chat/completions", "deepseek-v4.1-flash-free"),
        ("https://opencode.ai/zen/go/v1/chat/completions", "deepseek-v4.1-flash"),
    ]

    with httpx.Client(http2=True, timeout=25.0) as client:
        for url, model in tests:
            t0 = time.perf_counter()
            ttft = None
            text = ""
            reasoning_chars = 0
            payload = {
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": "Output ONLY two lines: first line SAY 看见桌面了, second line H 500 500 测试",
                            },
                            {"type": "image_url", "image_url": {"url": frame.data_uri}},
                        ],
                    }
                ],
                "max_tokens": 64,
                "temperature": 0.1,
                "stream": True,
            }
            try:
                with client.stream(
                    "POST",
                    url,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                ) as resp:
                    if resp.status_code >= 400:
                        body = resp.read().decode("utf-8", errors="ignore")[:220]
                        print(f"{url} [{model}] -> HTTP {resp.status_code}: {body}")
                        continue
                    for line in resp.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        d = line[5:].strip()
                        if d == "[DONE]":
                            break
                        try:
                            obj = json.loads(d)
                            delta = (obj.get("choices") or [{}])[0].get("delta", {})
                            rc = delta.get("reasoning_content") or delta.get("reasoning") or ""
                            if rc:
                                reasoning_chars += len(rc)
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
                    f"{url} [{model}] -> OK | TTFT={ttft_s} | TOTAL={total:.0f}ms | "
                    f"reasoning_chars={reasoning_chars} | out={text.strip()!r}"
                )
            except Exception as exc:
                print(f"{url} [{model}] -> ERR: {exc}")


if __name__ == "__main__":
    main()
