"""Basic internationalization helpers for Kimiko prompts and messages (#126)."""

from __future__ import annotations

from kimiko.config import get_settings

TRANSLATIONS: dict[str, dict[str, str]] = {
    "en": {
        "greeting": "Hello! I'm Kimiko, your AI assistant.",
        "error": "An unexpected error occurred. Please try again.",
        "system_prompt_header": "You are Kimiko, a grounded AI assistant.",
    },
    "es": {
        "greeting": "¡Hola! Soy Kimiko, tu asistente de IA.",
        "error": "Ocurrió un error inesperado. Por favor, inténtalo de nuevo.",
        "system_prompt_header": "Eres Kimiko, un asistente de IA fundamentado.",
    },
    "ja": {
        "greeting": "こんにちは！AIアシスタントのKimikoです。",
        "error": "予期しないエラーが発生しました。もう一度お試しください。",
        "system_prompt_header": "あなたはKimiko、根拠に基づくAIアシスタントです。",
    },
}


def get_language() -> str:
    """Return the configured language code, falling back to English."""
    code = (get_settings().language or "en").strip().lower()
    return code if code in TRANSLATIONS else "en"


def t(key: str, *, language: str | None = None, **kwargs: object) -> str:
    """Look up a localized string by ``key``, falling back to English."""
    code = (language or get_language()).strip().lower()
    table = TRANSLATIONS.get(code, TRANSLATIONS["en"])
    template = table.get(key) or TRANSLATIONS["en"].get(key, key)
    return template.format(**kwargs) if kwargs else template
