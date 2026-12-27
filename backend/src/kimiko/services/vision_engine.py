"""Vision engine — image preprocessing and vision model routing."""

from __future__ import annotations

import base64
import io
from typing import Any

import structlog
from PIL import Image

from kimiko.config import get_settings

logger = structlog.get_logger(__name__)

VISION_VRAM_PRESETS: dict[str, dict[str, Any]] = {
    "low": {"max_image_size": (800, 800), "jpeg_quality": 70},
    "medium": {"max_image_size": (1024, 1024), "jpeg_quality": 80},
    "high": {"max_image_size": (1280, 1280), "jpeg_quality": 85},
}


def get_vram_preset(mode: str) -> dict[str, Any]:
    """Return image compression settings for the requested VRAM mode."""
    return VISION_VRAM_PRESETS.get(mode.lower(), VISION_VRAM_PRESETS["medium"])


class VisionEngine:
    """Handles image validation, resizing, and vision model selection."""

    def __init__(
        self,
        max_image_size: tuple[int, int] | None = None,
        default_vision_model: str = "qwen3.5:4b",
        *,
        vram_mode: str | None = None,
        jpeg_quality: int | None = None,
    ) -> None:
        settings = get_settings()
        resolved_mode = vram_mode or getattr(settings.vram_mode, "value", str(settings.vram_mode))
        preset = get_vram_preset(resolved_mode)
        self.vram_mode = resolved_mode.lower()
        self.max_image_size = max_image_size or preset["max_image_size"]
        self.jpeg_quality = jpeg_quality if jpeg_quality is not None else preset["jpeg_quality"]
        self.default_vision_model = default_vision_model

    def validate_and_preprocess(self, base64_image: str) -> str:
        """Validate base64 image and resize if it exceeds max dimensions.

        Returns the processed image as a base64 string.
        """
        try:
            # 1. Decode (strip optional data URL prefix)
            payload = base64_image.split(",", 1)[1] if base64_image.startswith("data:") and "," in base64_image else base64_image
            img_data = base64.b64decode(payload)
            img = Image.open(io.BytesIO(img_data))

            # 2. Ensure RGB mode for JPEG encoding (handles RGBA/P/LA PNGs & WEBPs)
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.split()[3])
                img = background
            elif img.mode != "RGB":
                img = img.convert("RGB")

            # 3. Resize if necessary
            if img.width > self.max_image_size[0] or img.height > self.max_image_size[1]:
                img.thumbnail(self.max_image_size, Image.Resampling.LANCZOS)
                logger.debug("image_resized", size=(img.width, img.height))

            # 4. Encode back to base64
            buffered = io.BytesIO()
            img.save(buffered, format="JPEG", quality=self.jpeg_quality)
            return base64.b64encode(buffered.getvalue()).decode("utf-8")

        except Exception as e:
            logger.error("image_preprocessing_failed", error=str(e))
            raise ValueError(f"Invalid image data: {str(e)}")

    def get_vision_model(self, requested_model: str | None = None) -> str:
        """Determine the best vision model to use."""
        # For now, we always route to the default vision model if images are present
        return requested_model or self.default_vision_model

    def is_vision_payload(self, images: list[str] | None) -> bool:
        """Check if the payload requires vision capabilities."""
        return bool(images and len(images) > 0)
