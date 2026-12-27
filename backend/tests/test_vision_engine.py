"""Unit tests for VisionEngine."""

import base64
import io
import unittest

import pytest

from kimiko.services.vision_engine import VisionEngine

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402


class TestVisionEngine(unittest.TestCase):
    def setUp(self):
        self.engine = VisionEngine(max_image_size=(100, 100))

    def create_test_image(self, size=(200, 200), format="PNG"):
        file = io.BytesIO()
        image = Image.new("RGB", size, color="red")
        image.save(file, format=format)
        return base64.b64encode(file.getvalue()).decode("utf-8")

    def test_resize_large_image(self):
        # Create a 200x200 image
        b64_img = self.create_test_image(size=(200, 200))

        # Process it (max size is 100x100)
        processed_b64 = self.engine.validate_and_preprocess(b64_img)

        # Decode and check size
        img_data = base64.b64decode(processed_b64)
        img = Image.open(io.BytesIO(img_data))

        self.assertLessEqual(img.width, 100)
        self.assertLessEqual(img.height, 100)
        self.assertEqual(img.format, "JPEG") # Should be converted to JPEG by default

    def test_invalid_image(self):
        with self.assertRaises(ValueError):
            self.engine.validate_and_preprocess("not-a-base64-image")

    def test_vision_payload_detection(self):
        self.assertTrue(self.engine.is_vision_payload(["some-data"]))
        self.assertFalse(self.engine.is_vision_payload([]))
        self.assertFalse(self.engine.is_vision_payload(None))

    def test_low_vram_preset_applies_800x800_and_quality_70(self):
        engine = VisionEngine(vram_mode="low")
        self.assertEqual(engine.max_image_size, (800, 800))
        self.assertEqual(engine.jpeg_quality, 70)

        b64_img = self.create_test_image(size=(1600, 1200))
        processed_b64 = engine.validate_and_preprocess(b64_img)
        img = Image.open(io.BytesIO(base64.b64decode(processed_b64)))
        self.assertLessEqual(img.width, 800)
        self.assertLessEqual(img.height, 800)

    def test_context_builder_caps_history_in_low_vram_mode(self):
        from kimiko.config import Environment, VRAMMode, get_settings
        from kimiko.core.context_builder import ContextBuilder
        from kimiko.models.schemas import Message, Role

        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("KIMIKO_ENV", Environment.DEVELOPMENT.value)
            mp.setenv("KIMIKO_VRAM_MODE", VRAMMode.LOW.value)
            get_settings.cache_clear()
            try:
                builder = ContextBuilder()
                msgs = [Message(role=Role.USER, content=f"msg-{i}") for i in range(10)]
                built = builder.build("latest", "qwen3.5:4b", conversation_history=msgs)
                assert "msg-0" not in built["prompt"]
                assert "msg-3" not in built["prompt"]
                assert "msg-4" in built["prompt"]
                assert "msg-9" in built["prompt"]
            finally:
                get_settings.cache_clear()

if __name__ == "__main__":
    unittest.main()
