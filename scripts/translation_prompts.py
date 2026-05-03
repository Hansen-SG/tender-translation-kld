from __future__ import annotations

import json
import re


DEFAULT_TARGET_LANGUAGE = "Simplified Chinese"
PLACEHOLDER_RE = re.compile(r"__[A-Za-z0-9]+_[A-Z]+_\d+__")


def estimate_max_tokens(texts: list[str], cap: int) -> int:
    total_chars = sum(len(text) for text in texts)
    return min(cap, max(512, total_chars * 2))


def language_hint(source_lang: str, target_lang: str) -> str:
    source_map = {
        "auto": "Source language may be French, English, Arabic, or mixed tender text.",
        "fr": "Source language is French tender text.",
        "en": "Source language is English tender text.",
        "ar": "Source language is Arabic tender text.",
    }
    target_map = {
        "zh-CN": "Target language is Simplified Chinese.",
        "zh": "Target language is Simplified Chinese.",
    }
    return f"{source_map.get(source_lang, source_map['auto'])} {target_map.get(target_lang, 'Target language is Simplified Chinese.')}"


def translation_system_prompt(target_lang: str) -> str:
    target_name = DEFAULT_TARGET_LANGUAGE if target_lang in {"zh-CN", "zh"} else target_lang
    return (
        f"You are a professional tender translator. Translate French, Arabic, or mixed tender text into {target_name}.\n"
        "Output only the translated text, no extra explain.\n"
        "Never wrap the output in markdown emphasis like **...**, *...*, or backticks."
    )


def single_translation_user_prompt(lang_hint_text: str, text: str) -> str:
    return (
        f"{lang_hint_text}\n"
        "Translate the text into Simplified Chinese.\n"
        "Return only the translated text.\n"
        "If the source is already Chinese or should stay unchanged, return it unchanged.\n"
        "If the source is a fragment, heading, label, or OCR snippet, translate it literally and tersely.\n"
        f"Text:\n{text}"
    )


def normalize_translation_text(text: str) -> str:
    normalized = text.strip()
    while True:
        updated = normalized
        for left, right in (("**", "**"), ("__", "__"), ("*", "*"), ("_", "_"), ("`", "`")):
            if left == "__" and right == "__" and PLACEHOLDER_RE.fullmatch(updated):
                continue
            if updated.startswith(left) and updated.endswith(right) and len(updated) > len(left) + len(right):
                inner = updated[len(left):-len(right)].strip()
                if inner:
                    updated = inner
        if updated == normalized:
            return updated
        normalized = updated


def strip_wrappers(content: str) -> str:
    text = content.strip()
    fenced = re.fullmatch(r"```(?:json|text)?\s*(.*?)\s*```", text, flags=re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        try:
            return normalize_translation_text(json.loads(text))
        except json.JSONDecodeError:
            return normalize_translation_text(text[1:-1])
    return normalize_translation_text(text)


def repair_json_array_text(text: str) -> str:
    repaired = text
    # Common model failure: adjacent JSON strings without commas, e.g. "a" "b".
    repaired = re.sub(r'(?<=")\s+(?=")', ", ", repaired)
    # Remove trailing commas before the closing bracket.
    repaired = re.sub(r",\s*]", "]", repaired)
    return repaired


def parse_json_array(content: str) -> list[str]:
    text = strip_wrappers(content)
    if not text.startswith("["):
        start = text.find("[")
        end = text.rfind("]")
        if start != -1 and end != -1 and end > start:
            text = text[start:end + 1]
    else:
        end = text.rfind("]")
        if end != -1:
            text = text[:end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        repaired = repair_json_array_text(text)
        if repaired != text:
            try:
                data = json.loads(repaired)
            except json.JSONDecodeError:
                raise ValueError(f"Model did not return valid JSON array: {text[:300]}") from exc
        else:
            raise ValueError(f"Model did not return valid JSON array: {text[:300]}") from exc

    if isinstance(data, dict) and "translations" in data:
        data = data["translations"]

    if not isinstance(data, list) or any(not isinstance(item, str) for item in data):
        raise ValueError("Model response was not a JSON array of strings.")
    return [normalize_translation_text(item) for item in data]
