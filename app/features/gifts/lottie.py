"""TGS (gzip-Lottie) -> кадры Pillow через rlottie. Только синхронный код: вызывать в потоке."""

import gzip
import io
import logging
from dataclasses import dataclass

from PIL import Image
from rlottie_python import LottieAnimation

logger = logging.getLogger("bot.gifts")

MAX_SOURCE_BYTES = 1024 * 1024  # TGS стикера — до 64 КБ; больше — не наш случай
MAX_JSON_BYTES = (
    4 * 1024 * 1024
)  # после распаковки: тяжёлый Lottie съедает всю память Render


@dataclass
class Clip:
    """Загруженная анимация: кадры берём по времени, а не по номеру исходного кадра."""

    anim: LottieAnimation
    fps: float
    frames: int

    @property
    def seconds(self) -> float:
        return self.frames / self.fps if self.fps else 0.0

    def frame_at(self, t: float, size: int) -> Image.Image:
        """RGBA-кадр квадрата `size` в момент `t` секунд (зацикленно)."""
        number = int(t * self.fps) % max(self.frames, 1)
        image = self.anim.render_pillow_frame(number, width=size, height=size)
        return image.convert("RGBA")


def load(tgs: bytes) -> Clip | None:
    """Clip или None, если это не читаемый TGS."""
    if not tgs or len(tgs) > MAX_SOURCE_BYTES:
        logger.warning("Анимация не взята: %s байт", len(tgs or b""))
        return None
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(tgs)) as packed:
            raw = packed.read(MAX_JSON_BYTES + 1)
        if len(raw) > MAX_JSON_BYTES:
            logger.warning("Анимация не взята: распакованный JSON слишком большой")
            return None
        data = raw.decode("utf-8")
        anim = LottieAnimation.from_data(data)
        fps = float(anim.lottie_animation_get_framerate())
        frames = int(anim.lottie_animation_get_totalframe())
    except Exception as exc:  # битый файл — «нет анимации», а не сбой уведомления
        logger.warning("Анимация не прочитана (%s)", type(exc).__name__)
        return None
    if fps <= 0 or frames <= 0:
        return None
    return Clip(anim, fps, frames)
