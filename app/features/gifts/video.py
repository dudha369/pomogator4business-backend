"""Карточка -> MP4. Синхронный код: вызывать в потоке (`asyncio.to_thread`)."""

import subprocess
import tempfile
import time
from pathlib import Path

from app.features.gifts import card, lottie

FPS = 30
MAX_SECONDS = 3.0


def render(
    spec: card.CardSpec,
    model_tgs: bytes,
    symbol_tgs: bytes | None,
    *,
    deadline: float,
) -> tuple[bytes, float] | None:
    """(mp4, длительность в секундах) или None, если не вышло.

    `deadline` — `time.monotonic()`, после которого рендер бросается: поток нельзя
    отменить снаружи, поэтому время проверяем в цикле."""
    model = lottie.load(model_tgs)
    if model is None:
        return None
    symbol_image = None
    if symbol_tgs:
        symbol = lottie.load(symbol_tgs)
        if symbol is not None:
            symbol_image = symbol.frame_at(0, 128)
    first = model.frame_at(0, card.MODEL_SIZE)
    base = card.background(spec, symbol_image, first).convert("RGB")

    seconds = min(model.seconds, MAX_SECONDS)
    count = max(int(seconds * FPS), 1)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "card.mp4"
        process = subprocess.Popen(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "rawvideo", "-pix_fmt", "rgb24",
                "-s", f"{card.WIDTH}x{card.HEIGHT}", "-r", str(FPS), "-i", "-",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an",
                str(out),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )  # fmt: skip
        try:
            for i in range(count):
                if time.monotonic() > deadline:
                    process.kill()
                    return None
                frame = card.compose_frame(
                    base, model.frame_at(i / FPS, card.MODEL_SIZE)
                )
                process.stdin.write(frame.tobytes())
            process.stdin.close()
            process.wait(timeout=max(deadline - time.monotonic(), 1))
        except (BrokenPipeError, subprocess.TimeoutExpired):
            process.kill()
            return None
        if process.returncode != 0 or not out.exists():
            return None
        return out.read_bytes(), count / FPS
