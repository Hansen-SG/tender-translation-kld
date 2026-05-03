from __future__ import annotations

import os

from siliconflow_translate import SiliconFlowError, SiliconFlowTranslator


class TranslationBackendError(RuntimeError):
    pass


class TranslatorAdapter:
    def __init__(self, backend):
        self._backend = backend
        self.batch_size_hint = int(getattr(backend, "batch_size_hint", 100))
        self.batch_chars_hint = int(getattr(backend, "batch_chars_hint", 12000))
        self.max_concurrency = int(getattr(backend, "max_concurrency", 1))

    def translate_text(self, text: str, source_lang: str = "auto", target_lang: str = "zh-CN") -> str:
        try:
            return self._backend.translate_text(text, source_lang=source_lang, target_lang=target_lang)
        except SiliconFlowError as exc:
            raise TranslationBackendError(str(exc)) from exc

    def translate_batch(self, texts: list[str], source_lang: str = "auto", target_lang: str = "zh-CN") -> list[str]:
        try:
            return self._backend.translate_batch(texts, source_lang=source_lang, target_lang=target_lang)
        except SiliconFlowError as exc:
            raise TranslationBackendError(str(exc)) from exc

    def get_usage_summary(self) -> dict[str, int | float]:
        if hasattr(self._backend, "get_usage_summary"):
            return self._backend.get_usage_summary()
        return {
            "request_count": 0,
            "translated_characters": 0,
            "translated_segments": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "elapsed_seconds": 0.0,
            "tokens_per_second": 0.0,
        }

    def get_runtime_notes(self) -> list[str]:
        if hasattr(self._backend, "get_runtime_notes"):
            return self._backend.get_runtime_notes()
        return []


def build_translator_from_env() -> TranslatorAdapter:
    provider = os.environ.get("TENDER_TRANSLATION_PROVIDER", "siliconflow").strip().lower()
    if provider not in {"", "siliconflow"}:
        raise TranslationBackendError(
            f"Unsupported TENDER_TRANSLATION_PROVIDER: {provider}. Expected 'siliconflow'."
        )
    return TranslatorAdapter(SiliconFlowTranslator.from_env())
