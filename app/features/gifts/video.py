"""Карточка -> MP4. Синхронный код: вызывать в потоке (`asyncio.to_thread`)."""

import subprocess
import tempfile
import time
from pathlib import Path

from app.features.gifts import card, lottie

FPS = 24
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
    size = f"{card.MODEL_SIZE}x{card.MODEL_SIZE}"
    x, y = (c - card.MODEL_SIZE // 2 for c in card.MODEL_CENTER)
    # фон читается один раз, по трубе идёт только область подарка: в разы меньше работы
    graph = (
        f"[0]format=yuv420p,loop=loop=-1:size=1,fps={FPS}[bg];"
        f"[bg][1]overlay={x}:{y}:shortest=1"
    )

    seconds = min(model.seconds, MAX_SECONDS)
    count = max(int(seconds * FPS), 1)
    with tempfile.TemporaryDirectory() as tmp:
        out, still = Path(tmp) / "card.mp4", Path(tmp) / "base.png"
        base.save(still, compress_level=1)
        process = subprocess.Popen(
            [
                "ffmpeg", "-y", "-loglevel", "error", "-i", str(still),
                "-f", "rawvideo", "-pix_fmt", "rgba", "-s", size,
                "-r", str(FPS), "-i", "-", "-filter_complex", graph, "-threads", "1",
                "-c:v", "libx264", "-preset", "superfast", "-crf", "22",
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
                frame = model.frame_at(i / FPS, card.MODEL_SIZE)
                process.stdin.write(frame.convert("RGBA").tobytes())
            process.stdin.close()
            process.wait(timeout=max(deadline - time.monotonic(), 1))
        except (BrokenPipeError, subprocess.TimeoutExpired):
            process.kill()
            return None
        if process.returncode != 0 or not out.exists():
            return None
        return out.read_bytes(), count / FPS
