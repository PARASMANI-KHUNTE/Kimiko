"""Kimiko Screen Context Engine.

Handles:
  - OCR (Text extraction) using pytesseract
  - UI Tree access using uiautomation (Windows)
  - Image preprocessing using OpenCV (with Pillow fallback)
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from typing import Any

from PIL import Image

try:
    import cv2  # type: ignore[import-not-found]
except ImportError:
    cv2 = None  # type: ignore[assignment]

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

try:
    import pytesseract  # type: ignore[import-not-found]
except ImportError:
    pytesseract = None  # type: ignore[assignment]

try:
    import uiautomation as auto  # type: ignore[import-not-found]
except ImportError:
    auto = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Tesseract path configuration (User might need to adjust this)
# Typical Windows path: C:\\Program Files\\Tesseract-OCR\\tesseract.exe
TESSERACT_PATH = os.getenv(
    "KIMIKO_TESSERACT_PATH", r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)
if pytesseract is not None and os.path.exists(TESSERACT_PATH):
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH

_USEFUL_CONTROL_TYPES = frozenset(
    {
        "ButtonControl",
        "EditControl",
        "ListItemControl",
        "MenuItemControl",
        "TextControl",
    }
)
_MAX_UI_ELEMENTS = 50


def _resolve_tesseract_cmd() -> str | None:
    """Return a usable Tesseract executable path, or ``None`` if unavailable."""
    if os.path.exists(TESSERACT_PATH):
        return TESSERACT_PATH
    return shutil.which("tesseract")


class ScreenContextEngine:
    """Extracts semantic information from the current screen."""

    @staticmethod
    def extract_text(image_path: str) -> str:
        """Extract all text from an image file using OCR."""
        try:
            with Image.open(image_path) as img:
                return ScreenContextEngine.extract_text_pil(img)
        except Exception as e:
            logger.error("OCR File Error: %s", e)
            return f"[Error in OCR File: {e}]"

    @staticmethod
    def extract_text_pil(img: Image.Image) -> str:
        """Extract all text from a PIL Image using OCR."""
        try:
            if pytesseract is None:
                return "[Error: pytesseract is not installed.]"
            tesseract_cmd = _resolve_tesseract_cmd()
            if not tesseract_cmd:
                return "[Error: Tesseract-OCR not found.]"
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

            # Convert safely for RGBA/P/LA/L inputs; prefer OpenCV when available.
            if cv2 is not None and np is not None:
                gray = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
            else:
                gray = img.convert("L")
            text = pytesseract.image_to_string(gray)
            return str(text).strip()
        except Exception as e:
            logger.error("OCR PIL Error: %s", e)
            return f"[Error in OCR PIL: {e}]"

    @staticmethod
    def _traverse_ui_elements() -> list[dict[str, Any]]:
        if auto is None:
            return []
        elements: list[dict[str, Any]] = []
        active_window = auto.GetForegroundControl()
        if not active_window:
            return []

        def traverse(control: Any, depth: int = 0) -> None:
            if depth > 2 or len(elements) >= _MAX_UI_ELEMENTS:
                return
            try:
                control_type = control.ControlTypeName
                if control_type in _USEFUL_CONTROL_TYPES:
                    rect = control.BoundingRectangle
                    elements.append(
                        {
                            "name": control.Name,
                            "type": control_type,
                            "rect": [rect.left, rect.top, rect.right, rect.bottom],
                        }
                    )
                if len(elements) >= _MAX_UI_ELEMENTS:
                    return
                for child in control.GetChildren():
                    if len(elements) >= _MAX_UI_ELEMENTS:
                        return
                    traverse(child, depth + 1)
            except Exception as exc:
                logger.debug("Skipping inaccessible UI element: %s", exc)

        traverse(active_window)
        return elements

    @staticmethod
    def get_ui_elements() -> list[dict[str, Any]]:
        """Extract visible UI elements using Windows uiautomation."""
        if auto is None:
            return []
        try:
            initializer = getattr(auto, "UIAutomationInitializerInThread", None)
            if initializer is not None:
                with initializer():
                    return ScreenContextEngine._traverse_ui_elements()
            return ScreenContextEngine._traverse_ui_elements()
        except Exception as e:
            logger.error("UI Automation Error: %s", e)
            return []

    @staticmethod
    def get_full_context(screenshot_path: str | None = None) -> dict[str, Any]:
        """Combine all context sources into a single dictionary."""
        context: dict[str, Any] = {
            "active_app": "Unknown",
            "visible_text": "",
            "ui_elements": [],
        }

        try:
            # 1. Active App
            if auto is not None:
                initializer = getattr(auto, "UIAutomationInitializerInThread", None)
                if initializer is not None:
                    with initializer():
                        active_window = auto.GetForegroundControl()
                        if active_window:
                            context["active_app"] = active_window.Name
                else:
                    active_window = auto.GetForegroundControl()
                    if active_window:
                        context["active_app"] = active_window.Name

            # 2. UI Elements
            context["ui_elements"] = ScreenContextEngine.get_ui_elements()

            # 3. OCR (if screenshot provided)
            if screenshot_path and os.path.exists(screenshot_path):
                context["visible_text"] = ScreenContextEngine.extract_text(screenshot_path)

        except Exception as e:
            logger.error("Screen context extraction failed: %s", e)

        return context


if __name__ == "__main__":
    print("Testing Screen Context Engine...")
    ctx = ScreenContextEngine.get_full_context()
    print(json.dumps(ctx, indent=2))
