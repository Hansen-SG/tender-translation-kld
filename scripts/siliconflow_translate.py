from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from threading import Lock

from translation_prompts import (
    estimate_max_tokens,
    language_hint,
    parse_json_array,
    single_translation_user_prompt,
    strip_wrappers,
    translation_system_prompt,
)


DEFAULT_BASE_URL = "https://api.siliconflow.cn/v1"
DEFAULT_MODEL = "tencent/Hunyuan-MT-7B"
DEFAULT_MAX_TOKENS_CAP = 12000
DEFAULT_TEMPERATURE = 0.1
DEFAULT_TOP_P = 0.2
DEFAULT_BATCH_SIZE_HINT = 60
DEFAULT_BATCH_CHARS_HINT = 10000
DEFAULT_MAX_CONCURRENCY = 20


class SiliconFlowError(RuntimeError):
    pass


ORPHAN_UPPER_RE = re.compile(r"^[A-ZÀ-ÖØ-Þ0-9][A-ZÀ-ÖØ-Þ0-9\s'’\-_/]{0,24}$")


@dataclass
class TranslationUsage:
    request_count: int = 0
    translated_characters: int = 0
    translated_segments: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    elapsed_seconds: float = 0.0

    @property
    def tokens_per_second(self) -> float:
        if self.elapsed_seconds <= 0:
            return 0.0
        return self.total_tokens / self.elapsed_seconds

    def to_dict(self) -> dict[str, int | float]:
        data = asdict(self)
        data["tokens_per_second"] = round(self.tokens_per_second, 2)
        data["elapsed_seconds"] = round(self.elapsed_seconds, 2)
        return data


@dataclass
class SiliconFlowTranslator:
    api_key: str
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE_URL
    timeout: int = 120
    max_retries: int = 3
    batch_size_hint: int = DEFAULT_BATCH_SIZE_HINT
    batch_chars_hint: int = DEFAULT_BATCH_CHARS_HINT
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY
    usage: TranslationUsage = field(default_factory=TranslationUsage)
    usage_lock: Lock = field(default_factory=Lock, repr=False)
    runtime_notes: list[str] = field(default_factory=list)
    notes_lock: Lock = field(default_factory=Lock, repr=False)

    @classmethod
    def from_env(cls) -> "SiliconFlowTranslator":
        api_key = os.environ.get("SILICONFLOW_API_KEY", "").strip()
        if not api_key:
            raise SiliconFlowError("Missing SILICONFLOW_API_KEY environment variable.")

        model = os.environ.get("SILICONFLOW_TRANSLATION_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
        base_url = os.environ.get("SILICONFLOW_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
        return cls(
            api_key=api_key,
            model=model,
            base_url=base_url.rstrip("/"),
            timeout=int(os.environ.get("SILICONFLOW_TIMEOUT", "120")),
            batch_size_hint=int(os.environ.get("SILICONFLOW_BATCH_SIZE_HINT", str(DEFAULT_BATCH_SIZE_HINT))),
            batch_chars_hint=int(os.environ.get("SILICONFLOW_BATCH_CHARS_HINT", str(DEFAULT_BATCH_CHARS_HINT))),
            max_concurrency=int(os.environ.get("SILICONFLOW_MAX_CONCURRENCY", str(DEFAULT_MAX_CONCURRENCY))),
        )

    def translate_text(self, text: str, source_lang: str = "auto", target_lang: str = "zh-CN") -> str:
        lang_hint_text = language_hint(source_lang, target_lang)
        messages = [
            {"role": "system", "content": translation_system_prompt(target_lang)},
            {"role": "user", "content": single_translation_user_prompt(lang_hint_text, text)},
        ]
        content = self._chat(
            messages=messages,
            max_tokens=estimate_max_tokens([text], DEFAULT_MAX_TOKENS_CAP),
            source_texts=[text],
        )
        return strip_wrappers(content)

    def translate_batch(
        self,
        texts: list[str],
        source_lang: str = "auto",
        target_lang: str = "zh-CN",
        allow_window_retry: bool = True,
    ) -> list[str]:
        if not texts:
            return []

        lang_hint_text = language_hint(source_lang, target_lang)
        payload_json = json.dumps(texts, ensure_ascii=False)
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a strict translation machine for tender documents.\n"
                    "Translate into Simplified Chinese.\n"
                    "Your output must be a 100% valid JSON array of strings.\n"
                    "Do not output any explanations, prefixes, suffixes, or Markdown code block markers."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"{lang_hint_text}\n"
                    "Translate every item in the JSON array into Simplified Chinese.\n"
                    "Hard constraints:\n"
                    f"1. Number of input items: {len(texts)}.\n"
                    f"2. Output array length: must be exactly {len(texts)} items.\n"
                    "3. Return ONLY one JSON array of strings.\n"
                    "4. Each input item must map to exactly one output item.\n"
                    "5. Merging, splitting, omitting, adding, or reordering items is strictly prohibited.\n"
                    "6. Do not output any text before or after the JSON array.\n"
                    "7. For headings, labels, fragments, and OCR snippets, return the best literal translation for that item.\n"
                    f"JSON array:\n{payload_json}"
                ),
            },
        ]
        content = self._chat(
            messages=messages,
            max_tokens=estimate_max_tokens(texts, DEFAULT_MAX_TOKENS_CAP),
            source_texts=texts,
        )
        try:
            translations = parse_json_array(content)
        except ValueError as exc:
            raise SiliconFlowError(str(exc)) from exc
        if len(translations) != len(texts):
            if abs(len(translations) - len(texts)) <= 2:
                repaired, repaired_action = self._repair_short_fragment_alignment(
                    translations,
                    texts,
                    source_lang=source_lang,
                    target_lang=target_lang,
                )
                if repaired is not None:
                    self._add_runtime_note(
                        f"tolerated_length_mismatch expected={len(texts)} actual={len(translations)} action={repaired_action}"
                    )
                    return repaired
                if allow_window_retry:
                    repaired, repaired_action = self._repair_localized_mismatch_window(
                        translations,
                        texts,
                        source_lang=source_lang,
                        target_lang=target_lang,
                    )
                    if repaired is not None:
                        self._add_runtime_note(
                            f"tolerated_length_mismatch expected={len(texts)} actual={len(translations)} action={repaired_action}"
                        )
                        return repaired
                normalized, action = self._normalize_batch_length(
                    translations,
                    texts,
                    source_lang=source_lang,
                    target_lang=target_lang,
                )
                self._add_runtime_note(
                    f"tolerated_length_mismatch expected={len(texts)} actual={len(translations)} action={action}"
                )
                return normalized
            preview = json.dumps(translations[:5], ensure_ascii=False)[:300]
            raise SiliconFlowError(
                f"Batch translation length mismatch: expected {len(texts)}, got {len(translations)}. preview={preview}"
            )
        return translations

    def get_usage_summary(self) -> dict[str, int | float]:
        return self.usage.to_dict()

    def get_runtime_notes(self) -> list[str]:
        with self.notes_lock:
            return list(self.runtime_notes)

    def _chat(self, messages: list[dict[str, str]], max_tokens: int, source_texts: list[str]) -> str:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": DEFAULT_TEMPERATURE,
            "top_p": DEFAULT_TOP_P,
            "stream": False,
            "max_tokens": max_tokens,
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                started_at = time.perf_counter()
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = json.load(response)
                elapsed = time.perf_counter() - started_at
                self._record_usage(data, source_texts, elapsed)
                return data["choices"][0]["message"]["content"]
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                last_error = SiliconFlowError(f"HTTP {exc.code}: {detail}")
                if exc.code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    time.sleep(1.5 * attempt)
                    continue
                raise last_error
            except (urllib.error.URLError, TimeoutError, KeyError, ValueError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(1.5 * attempt)
                    continue
                raise SiliconFlowError(f"SiliconFlow request failed: {exc}") from exc

        raise SiliconFlowError(f"SiliconFlow request failed: {last_error}")

    def _record_usage(self, data: dict, source_texts: list[str], elapsed_seconds: float) -> None:
        usage = data.get("usage") or {}
        with self.usage_lock:
            self.usage.request_count += 1
            self.usage.translated_segments += len(source_texts)
            self.usage.translated_characters += sum(len(text) for text in source_texts)
            self.usage.prompt_tokens += int(usage.get("prompt_tokens") or 0)
            self.usage.completion_tokens += int(usage.get("completion_tokens") or 0)
            self.usage.total_tokens += int(usage.get("total_tokens") or 0)
            self.usage.elapsed_seconds += elapsed_seconds

    def _normalize_batch_length(
        self,
        translations: list[str],
        texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> tuple[list[str], str]:
        if len(translations) > len(texts):
            return translations[: len(texts)], "truncated_extra_items"
        if len(translations) < len(texts):
            missing = len(texts) - len(translations)
            repaired_tail: list[str] = []
            action = "padded_tail_with_single_retry"
            for missing_text in texts[-missing:]:
                try:
                    repaired_tail.append(self.translate_text(missing_text, source_lang=source_lang, target_lang=target_lang))
                except SiliconFlowError:
                    repaired_tail.append(missing_text)
                    action = "padded_tail_with_single_retry_fallback_to_source"
            return translations + repaired_tail, action
        return translations, "unchanged"

    def _repair_localized_mismatch_window(
        self,
        translations: list[str],
        texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> tuple[list[str], str] | tuple[None, None]:
        if len(translations) >= len(texts):
            return None, None

        diff = len(texts) - len(translations)
        if diff <= 0 or diff > 2:
            return None, None

        candidate = self._find_mismatch_window(texts, translations, diff)
        if candidate is None:
            return None, None

        text_start, text_count = candidate
        trans_count = text_count - diff
        window_texts = texts[text_start : text_start + text_count]
        if not window_texts:
            return None, None

        try:
            retried = self.translate_batch(
                window_texts,
                source_lang=source_lang,
                target_lang=target_lang,
                allow_window_retry=False,
            )
            retry_action = "window_retry_batch"
        except SiliconFlowError:
            retried = []
            retry_action = "window_retry_single"
        if len(retried) != len(window_texts):
            retried = []
            retry_action = "window_retry_single"
        if retry_action == "window_retry_single":
            for window_text in window_texts:
                try:
                    retried.append(self.translate_text(window_text, source_lang=source_lang, target_lang=target_lang))
                except SiliconFlowError:
                    return None, None

        if len(retried) != len(window_texts):
            return None, None

        rebuilt = translations[:text_start] + retried + translations[text_start + trans_count :]
        if len(rebuilt) != len(texts):
            return None, None
        return rebuilt, f"localized_mismatch_window start={text_start} size={text_count} action={retry_action}"

    def _find_mismatch_window(
        self,
        texts: list[str],
        translations: list[str],
        diff: int,
    ) -> tuple[int, int] | None:
        suspicious_anchors = self._find_suspicious_anchors(texts)
        if suspicious_anchors:
            anchored = self._find_anchored_mismatch_window(texts, translations, diff, suspicious_anchors)
            if anchored is not None:
                return anchored

        best_candidate: tuple[int, int] | None = None
        best_score = 0
        max_window = min(6, len(texts))

        for text_start in range(len(texts)):
            for text_count in range(diff + 1, max_window + 1):
                text_end = text_start + text_count
                if text_end > len(texts):
                    break
                trans_count = text_count - diff
                trans_end = text_start + trans_count
                if trans_end > len(translations):
                    break

                score = self._score_mismatch_window(
                    texts[text_start:text_end],
                    translations[text_start:trans_end],
                )
                if score <= 0:
                    continue
                if score > best_score:
                    best_score = score
                    best_candidate = (text_start, text_count)
                elif score == best_score and best_candidate is not None:
                    current_distance = self._window_distance_from_suspicious_anchor(texts, text_start, text_count)
                    best_distance = self._window_distance_from_suspicious_anchor(texts, best_candidate[0], best_candidate[1])
                    if current_distance < best_distance or (
                        current_distance == best_distance and text_count < best_candidate[1]
                    ):
                        best_candidate = (text_start, text_count)

        if best_score < 4:
            return None
        return best_candidate

    def _find_anchored_mismatch_window(
        self,
        texts: list[str],
        translations: list[str],
        diff: int,
        anchors: list[int],
    ) -> tuple[int, int] | None:
        best_candidate: tuple[int, int] | None = None
        best_score = 0
        max_window = min(6, len(texts))

        for anchor in anchors:
            anchor_text = texts[anchor].strip()
            for text_count in range(diff + 1, max_window + 1):
                if anchor_text.endswith(":"):
                    start_min = max(0, anchor)
                    start_max = min(anchor, len(texts) - text_count)
                else:
                    start_min = max(0, anchor - min(diff, 1))
                    start_max = min(anchor - 1, len(texts) - text_count)
                if start_max < start_min:
                    continue
                for text_start in range(start_min, start_max + 1):
                    text_end = text_start + text_count
                    trans_count = text_count - diff
                    trans_end = text_start + trans_count
                    if trans_end > len(translations):
                        continue

                    score = self._score_mismatch_window(
                        texts[text_start:text_end],
                        translations[text_start:trans_end],
                    )
                    if score <= 0:
                        continue
                    score += 4
                    score -= abs(anchor - text_start)
                    score -= 2 * max(0, text_count - (diff + 1))
                    if anchor == text_end - 1:
                        score += 3
                    if self._is_strong_orphan_anchor(texts[text_end - 1].strip()):
                        score += 2
                    if score > best_score:
                        best_score = score
                        best_candidate = (text_start, text_count)
                    elif score == best_score and best_candidate is not None and text_count < best_candidate[1]:
                        best_candidate = (text_start, text_count)

        if best_score < 6:
            return None
        return best_candidate

    def _find_suspicious_anchors(self, texts: list[str]) -> list[int]:
        anchors: list[int] = []
        for idx, raw_text in enumerate(texts):
            text = raw_text.strip()
            if not text:
                continue
            if idx > 0 and self._is_strong_orphan_anchor(text):
                anchors.append(idx)
                continue
            if idx + 1 < len(texts) and text.endswith(":"):
                anchors.append(idx)
        return anchors

    def _is_strong_orphan_anchor(self, text: str) -> bool:
        stripped = text.strip()
        if not stripped:
            return False
        if stripped.upper().startswith("N.B"):
            return True
        if stripped.endswith(":"):
            return True
        if len(stripped) <= 2:
            return True
        if ORPHAN_UPPER_RE.fullmatch(stripped):
            return " " not in stripped or len(stripped) <= 12
        return False

    def _score_mismatch_window(self, text_window: list[str], translation_window: list[str]) -> int:
        stripped = [text.strip() for text in text_window if text.strip()]
        if len(stripped) < 2:
            return 0

        short_count = sum(1 for text in stripped if len(text) <= 4)
        orphan_count = sum(1 for text in stripped[1:] if self._is_orphan_fragment(text))
        colon_count = sum(1 for text in stripped[:-1] if text.endswith(":"))
        uppercase_tail_count = sum(1 for text in stripped[1:] if bool(ORPHAN_UPPER_RE.fullmatch(text)))
        compact_group = sum(len(text) for text in stripped) <= 96

        score = short_count
        score += orphan_count * 3
        score += colon_count * 2
        score += uppercase_tail_count * 2
        if compact_group:
            score += 1

        avg_source_len = max(1, sum(len(text) for text in stripped) // len(stripped))
        for item in translation_window:
            if "\n" in item:
                score += 1
            if item.count("：") + item.count(":") >= 2:
                score += 1
            if len(item.strip()) >= avg_source_len * 2:
                score += 1
        return score

    def _window_distance_from_suspicious_anchor(self, texts: list[str], text_start: int, text_count: int) -> int:
        window = [text.strip() for text in texts[text_start : text_start + text_count]]
        best = text_count + 1
        for idx, text in enumerate(window):
            if self._is_orphan_fragment(text):
                best = min(best, idx)
            elif idx > 0 and text and ORPHAN_UPPER_RE.fullmatch(text):
                best = min(best, idx)
        return best

    def _repair_short_fragment_alignment(
        self,
        translations: list[str],
        texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> tuple[list[str], str] | tuple[None, None]:
        if len(translations) >= len(texts):
            return None, None

        diff = len(texts) - len(translations)
        if diff <= 0 or diff > 2:
            return None, None

        aligned: list[str] = []
        text_idx = 0
        trans_idx = 0

        while trans_idx < len(translations) and text_idx < len(texts):
            remaining_texts = len(texts) - text_idx
            remaining_trans = len(translations) - trans_idx
            extra_needed = remaining_texts - remaining_trans
            current_text = texts[text_idx]
            current_translation = translations[trans_idx]

            if extra_needed > 0:
                repaired = self._split_or_cover_short_group(
                    current_translation,
                    texts[text_idx : text_idx + extra_needed + 1],
                    source_lang=source_lang,
                    target_lang=target_lang,
                )
                if repaired is not None:
                    aligned.extend(repaired)
                    text_idx += len(repaired)
                    trans_idx += 1
                    continue

            aligned.append(current_translation)
            text_idx += 1
            trans_idx += 1

        if trans_idx != len(translations):
            return None, None
        if text_idx != len(texts):
            return None, None
        if len(aligned) != len(texts):
            return None, None
        return aligned, "repaired_short_fragment_alignment"

    def _split_or_cover_short_group(
        self,
        translation: str,
        group_texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> list[str] | None:
        if len(group_texts) < 2 or len(group_texts) > 3:
            return None

        stripped_group = [text.strip() for text in group_texts]
        first = stripped_group[0]
        second = stripped_group[1]

        lines = [line.strip() for line in translation.splitlines() if line.strip()]
        if len(lines) == len(group_texts):
            return lines

        if first.endswith(":") and len(group_texts) == 2:
            for sep in ("：", ":"):
                pos = translation.find(sep)
                if 0 < pos < len(translation) - 1:
                    head = translation[: pos + 1].strip()
                    tail = translation[pos + 1 :].strip()
                    if head and tail:
                        return [head, tail]

        if self._is_orphan_fragment(second):
            tail_values: list[str] = []
            for orphan in stripped_group[1:]:
                tail_values.append(self._translate_orphan_fragment(orphan, source_lang, target_lang))
            return [translation] + tail_values

        return None

    def _is_orphan_fragment(self, text: str) -> bool:
        if not text:
            return False
        if len(text) <= 4:
            return True
        if text.upper().startswith("N.B"):
            return True
        if text.endswith(":"):
            return True
        return bool(ORPHAN_UPPER_RE.fullmatch(text))

    def _translate_orphan_fragment(self, text: str, source_lang: str, target_lang: str) -> str:
        stripped = text.strip()
        if not stripped:
            return stripped
        if stripped.upper().startswith("N.B"):
            try:
                return self.translate_text(text, source_lang=source_lang, target_lang=target_lang)
            except SiliconFlowError:
                return text
        if stripped.endswith(":"):
            try:
                return self.translate_text(text, source_lang=source_lang, target_lang=target_lang)
            except SiliconFlowError:
                return text
        if len(stripped) <= 2:
            return stripped
        return ""

    def _add_runtime_note(self, message: str) -> None:
        with self.notes_lock:
            self.runtime_notes.append(message)
