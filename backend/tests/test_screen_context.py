"""Unit tests for ScreenContextEngine optional deps, OCR modes, and UI traversal."""

from __future__ import annotations

from types import SimpleNamespace

from PIL import Image

from kimiko.os import screen_context as sc
from kimiko.os.screen_context import ScreenContextEngine


def test_extract_text_pil_handles_missing_pytesseract(monkeypatch):
    monkeypatch.setattr(sc, "pytesseract", None)
    img = Image.new("RGBA", (20, 20), (255, 0, 0, 128))
    assert "not installed" in ScreenContextEngine.extract_text_pil(img)


def test_extract_text_pil_converts_rgba_and_uses_pillow_fallback(monkeypatch):
    captured = {}

    class FakeTesseract:
        tesseract_cmd = ""

        @staticmethod
        def image_to_string(gray):
            captured["shape"] = getattr(gray, "size", None)
            captured["mode"] = getattr(gray, "mode", None)
            return "  hello ocr  "

    fake_mod = SimpleNamespace(
        pytesseract=FakeTesseract,
        image_to_string=FakeTesseract.image_to_string,
    )
    monkeypatch.setattr(sc, "pytesseract", fake_mod)
    monkeypatch.setattr(sc, "cv2", None)
    monkeypatch.setattr(sc, "_resolve_tesseract_cmd", lambda: "/usr/bin/tesseract")

    img = Image.new("RGBA", (32, 16), (0, 255, 0, 200))
    assert ScreenContextEngine.extract_text_pil(img) == "hello ocr"
    assert captured == {"mode": "L", "shape": (32, 16)}


def test_get_full_context_handles_missing_uiautomation(monkeypatch):
    monkeypatch.setattr(sc, "auto", None)
    ctx = ScreenContextEngine.get_full_context()
    assert ctx == {"active_app": "Unknown", "visible_text": "", "ui_elements": []}
