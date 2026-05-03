from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from bs4 import BeautifulSoup, Comment, Doctype, NavigableString

from translation_backend import TranslationBackendError, build_translator_from_env
from translation_prompts import strip_wrappers


URL_RE = re.compile(r"https?://\S+|www\.\S+")
EMAIL_RE = re.compile(r"[\w.+'-]+@[\w-]+\.[\w.-]+")
UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s?(?:%|degC|degF|km|m|mm|cm|kg|g|t|MPa|kPa|Pa|psi|bar|kW|MW|W|V|kV|A|Hz|m3|m\^3|L|ml|s|min|h|d|ppm|ppb)\b"
)
ABBR_RE = re.compile(r"\b[A-Z][A-Z0-9&/\-]{1,}\b")
DOTTED_ABBR_RE = re.compile(r"\b[A-Z0-9]+(?:\.[A-Z0-9]+){1,}\b")
NUMERIC_SECTION_RE = re.compile(r"^\d+(?:\.\d+)+$")
LEGAL_ENTITY_RE = re.compile(
    r"\b(?:SARL|EURL|SPA|SNC|GROUPE|GROUP)\b(?:[\s\-'/,]+[A-Za-zÀ-ÖØ-öø-ÿ0-9.]+){1,8}",
    re.IGNORECASE,
)
ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")

NO_TRANSLATE_TAGS = {"script", "style", "noscript", "code", "pre", "svg", "math"}
TEXT_ATTRS = {"title", "alt", "placeholder", "aria-label", "aria-placeholder"}
META_NAME_ATTRS = {"description", "keywords"}

COMPANY_MAP = {
    "Sonatrach": "阿尔及利亚国家石油公司",
}

ANNEX_TITLE_MAP = {
    "01": "廉洁声明",
    "02": "投标申请声明",
    "03": "待签署声明",
    "04": "投标函",
    "05": "本地投标人单价清单",
    "06": "本地投标人数量估算报价明细",
    "07": "签署授权委托书",
    "08": "履行期限承诺函",
    "09": "质保期限承诺函",
    "10": "技术方案 — 企业信息登记表",
    "11": "已完成类似项目清单",
    "12": "国外投标人设备运输方式说明",
    "13": "国外投标人单价清单",
    "14": "国外投标人详细数量估算报价明细",
}

NUMBERED_HEADING_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)*\.?)\s*([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ\s'’/_.(),-]{0,160})\s*$"
)
HEADING_TERM_MAP = {
    "OBJET": "项目内容",
    "ETENDU": "服务范围",
    "ESSAI": "设备检验",
    "ESSAIE": "设备检验",
    "EXIGENCE": "通用条款",
    "VISITE": "现场安装",
    "GARANTIE": "质保",
    "EMBALLAGE": "标识要求",
}

PHRASE_MAP = {
    "APPEL D'OFFRES": "招标",
    "Dossier technique": "技术文件",
    "CAHIER DES CLAUSES ADMINISTRATIVES GENERALES": "通用行政条款文件",
    "INSTRUCTIONS AUX SOUMISSIONNAIRES": "投标须知",
    "CAHIER DES PRESCRIPTIONS SPECIALES": "专用技术要求文件",
    "PROJET DE CONTRAT": "合同草案",
    "ANNEXES DOCUMENTS SPECIFIQUES": "特定文件附件",
    "ETUDE, FOURNITURE, INSTALLATION ET MISE EN SERVICE": "研究、供货、安装及投运",
    "SYSTEME CONTROLE COMMANDE": "控制与指令系统",
    "GESTION DE L'ENERGIE": "能源管理",
    "DECLARATION DE PROBITE": "廉洁声明",
    "DECLARATION DE CANDIDATURE": "投标申请声明",
    "DECLARATION A SOUSERIRE": "待签署声明",
    "LETTRE DE SOUMISSION": "投标函",
    "BORDEREAU DES PRIX UNITAIRES POUR LES SOUMISSIONNAIRES LOCAUX": "本地投标人单价清单",
    "DEVIS QUANTITATIF ET ESTIMATE POUR LES SOUMISSIONNAIRES LOCAUX": "本地投标人数量估算报价明细",
    "DEVIS QUANTITATIF ET ESTIMATIF POUR LES SOUMISSIONNAIRES LOCAUX": "本地投标人数量估算报价明细",
    "DELEGATION DU POUVOIR DE SIGNATURE": "签署授权委托书",
    "LETTRE D'ENGAGEMENT SUR LE DELAI D'EXECUTION DES PRESTATIONS": "履行期限承诺函",
    "LETTRE D'ENGAGEMENT SUR LE DELAI DE GARANTIE": "质保期限承诺函",
    "LETTRE D’ENGAGEMENT SUR LE DELAI DE GARANTIE": "质保期限承诺函",
    "MEMOIRE TECHNIQUE- FICHE D'IDENTIFICATION DE L'ENTREPRISE": "技术方案 — 企业信息登记表",
    "LISTE DES PROJETS SIMILAIRES REALISÉS": "已完成类似项目清单",
    "LISTE DES PROJETS SIMILAIRES REALISES": "已完成类似项目清单",
    "MODE D’ACHEMINEMENT DES EQUIPEMENTS POUR LES SOUMISSIONNAIRES ETRANGERS": "国外投标人设备运输方式说明",
    "MODE D'ACHEMINEMENT DES EQUIPEMENTS POUR LES SOUMISSIONNAIRES ETRANGERS": "国外投标人设备运输方式说明",
    "BORDEREAU DES PRIX UNITAIRES POUR LES SOUMISSIONAIRES ETRANGERS": "国外投标人单价清单",
    "BORDEREAU DES PRIX UNITAIRES POUR LES SOUMISSIONNAIRES ETRANGERS": "国外投标人单价清单",
    "DEVIS QUANTITATIF ET ESTIMATIF DETAILLE POUR LES SOUMISSIONAIRES ETRANGERS": "国外投标人详细数量估算报价明细",
    "DEVIS QUANTITATIF ET ESTIMATIF DETAILLE POUR LES SOUMISSIONNAIRES ETRANGERS": "国外投标人详细数量估算报价明细",
}


@dataclass
class TranslationStats:
    total_non_empty: int = 0
    translatable: int = 0
    translated: int = 0
    fallbacks: int = 0
    latin_only_segments: list[tuple[int, str]] = field(default_factory=list)
    garble_like_segments: list[tuple[int, str]] = field(default_factory=list)
    fallback_details: list[str] = field(default_factory=list)
    runtime_notes: list[str] = field(default_factory=list)
    usage_summary: dict[str, int | float] = field(default_factory=dict)


@dataclass
class TextUnit:
    kind: str
    source: str
    node: NavigableString | None = None
    tag: object | None = None
    attr_name: str | None = None


def _ensure_utf8_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def resolve_path(path_str: str) -> Path:
    path = Path(path_str)
    return path if path.exists() else path


def load_abbr_set(path: str | None) -> set[str]:
    if not path:
        return set()

    abbr_path = Path(path)
    if not abbr_path.exists():
        raise SystemExit(f"Abbreviation list not found: {abbr_path}")

    items: set[str] = set()
    for line in abbr_path.read_text(encoding="utf-8").splitlines():
        token = line.strip()
        if token and not token.startswith("#"):
            items.add(token)
    return items


def should_translate(text: str) -> bool:
    return bool(text and text.strip() and (re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", text) or ARABIC_RE.search(text)))


def normalize_known_annex_title(text: str) -> str | None:
    stripped = text.strip()
    match = re.search(r"(?:ANNEXE|\u9644\u4ef6)\s*0?(\d{1,2})", stripped, re.IGNORECASE)
    if not match:
        return None
    annex_no = match.group(1).zfill(2)
    title = ANNEX_TITLE_MAP.get(annex_no)
    if not title:
        return None
    if title in stripped and ("ANNEXE" in stripped.upper() or "(" in stripped or ")" in stripped):
        return f"\u9644\u4ef6{annex_no}\uff1a{title}"
    return None


def apply_exact_replacements(text: str) -> str:
    normalized_annex = normalize_known_annex_title(text)
    if normalized_annex is not None:
        return normalized_annex
    stripped = text.strip()
    for source, target in PHRASE_MAP.items():
        text = re.sub(re.escape(source), target, text, flags=re.IGNORECASE)
    return text


def protect(text: str, abbr_set: set[str], prefix: str) -> tuple[str, dict[str, str]]:
    placeholders: dict[str, str] = {}
    idx = 0

    def placeholder_key(kind: str) -> str:
        nonlocal idx
        key = f"__{prefix}_{kind}_{idx}__"
        idx += 1
        return key

    def repl(match: re.Match[str]) -> str:
        key = placeholder_key("PH")
        placeholders[key] = match.group(0)
        return key

    for company_name in COMPANY_MAP:
        def company_repl(match: re.Match[str]) -> str:
            key = placeholder_key("COMP")
            placeholders[key] = match.group(0)
            return key

        text = re.sub(re.escape(company_name), company_repl, text, flags=re.IGNORECASE)

    text = LEGAL_ENTITY_RE.sub(repl, text)
    for pattern in (URL_RE, EMAIL_RE, UNIT_RE):
        text = pattern.sub(repl, text)

    def dotted_abbr_repl(match: re.Match[str]) -> str:
        token = match.group(0)
        if NUMERIC_SECTION_RE.fullmatch(token):
            return token
        return repl(match)

    text = DOTTED_ABBR_RE.sub(dotted_abbr_repl, text)

    if abbr_set:
        def abbr_repl(match: re.Match[str]) -> str:
            token = match.group(0)
            return repl(match) if token in abbr_set else token

        text = ABBR_RE.sub(abbr_repl, text)

    return text, placeholders


def restore(text: str, placeholders: dict[str, str]) -> str:
    for key, value in placeholders.items():
        text = text.replace(key, value)
    for key, value in placeholders.items():
        match = re.fullmatch(r"__(.+?)_([A-Z]+)_(\d+)__", key)
        if not match:
            continue
        prefix, _kind, index = match.groups()
        loose_pattern = re.compile(rf"__{re.escape(prefix)}_[^_]+_{re.escape(index)}__")
        text = loose_pattern.sub(value, text)
        broken_pattern = re.compile(
            rf"(?<![A-Za-z0-9])_{{0,2}}{re.escape(prefix)}_[A-Z]+_{re.escape(index)}_{{0,2}}(?![A-Za-z0-9])"
        )
        text = broken_pattern.sub(value, text)
    return text


def collect_units(soup: BeautifulSoup) -> list[TextUnit]:
    units: list[TextUnit] = []

    for node in soup.find_all(string=True):
        if isinstance(node, (Comment, Doctype)):
            continue
        parent = getattr(node, "parent", None)
        if parent is None:
            continue
        parent_name = getattr(parent, "name", None)
        if parent_name and parent_name.lower() in NO_TRANSLATE_TAGS:
            continue
        text = str(node)
        if text.strip():
            units.append(TextUnit(kind="text", source=text, node=node))

    for tag in soup.find_all(True):
        tag_name = tag.name.lower()
        for attr_name in TEXT_ATTRS:
            value = tag.get(attr_name)
            if isinstance(value, str) and value.strip():
                units.append(TextUnit(kind="attr", source=value, tag=tag, attr_name=attr_name))

        if tag_name == "meta":
            meta_name = str(tag.get("name", "")).strip().lower()
            content = tag.get("content")
            if meta_name in META_NAME_ATTRS and isinstance(content, str) and content.strip():
                units.append(TextUnit(kind="attr", source=content, tag=tag, attr_name="content"))

    return units


def collect_qa_stats(units: list[TextUnit]) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    latin_only: list[tuple[int, str]] = []
    garble_like: list[tuple[int, str]] = []

    for idx, unit in enumerate(units):
        text = unit.source.strip()
        if not text:
            continue
        has_cn = bool(re.search(r"[\u4e00-\u9fff]", text))
        has_latin = bool(re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", text))
        if has_latin and not has_cn and len(latin_only) < 20:
            latin_only.append((idx, text[:180]))
        if ("???" in text or "\ufffd" in text) and len(garble_like) < 20:
            garble_like.append((idx, text[:180]))
    return latin_only, garble_like


def restore_all_unit_placeholders(units: list[TextUnit], placeholders: dict[str, str]) -> None:
    for unit in units:
        restored = restore(unit.source, placeholders)
        restored = apply_exact_replacements(restored)
        if restored != unit.source:
            write_unit(unit, restored)


def write_unit(unit: TextUnit, value: str) -> None:
    if unit.kind == "text":
        assert unit.node is not None
        unit.node.replace_with(value)
    else:
        assert unit.tag is not None and unit.attr_name is not None
        unit.tag[unit.attr_name] = value
    unit.source = value


def translate_html(src: Path, dst: Path, abbr_set: set[str], source_lang: str) -> TranslationStats:
    soup = BeautifulSoup(src.read_text(encoding="utf-8"), "html.parser")
    translator = build_translator_from_env()
    stats = TranslationStats()
    cache: dict[str, str] = {}
    global_placeholders: dict[str, str] = {}
    company_seen: set[str] = set()
    translated_count = 0
    batch_size_limit = translator.batch_size_hint
    batch_chars_limit = translator.batch_chars_hint
    max_concurrency = max(1, translator.max_concurrency)
    pending_sources: set[str] = set()
    pending_aliases: dict[str, list[TextUnit]] = {}

    def apply_company_rules(text: str) -> str:
        for name, zh in COMPANY_MAP.items():
            pattern = re.compile(rf"\b{re.escape(name)}\b")
            if pattern.search(text):
                replacement = f"{name}({zh})" if name not in company_seen else name
                text = pattern.sub(replacement, text)
                company_seen.add(name)
        return text

    def safe_translate(text: str) -> tuple[str, bool]:
        try:
            translated = translator.translate_text(text, source_lang=source_lang, target_lang="zh-CN")
            return translated, True
        except TranslationBackendError:
            return text, False

    def normalize_heading_translation(src_text: str, translated_text: str) -> str:
        src_match = NUMBERED_HEADING_RE.fullmatch(src_text.strip())
        if not src_match:
            return translated_text

        number, source_heading = src_match.groups()
        translated_stripped = translated_text.strip()
        translated_match = re.match(r"^\s*(\d+(?:\.\d+)*\.?)\s*(.*)$", translated_stripped)
        if translated_match:
            number = translated_match.group(1)
            body = translated_match.group(2).strip()
        else:
            body = translated_stripped

        chinese_match = re.search(r"[\u4e00-\u9fff]", body)
        if chinese_match:
            prefix = body[: chinese_match.start()]
            if re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", prefix):
                cleaned = body[chinese_match.start() :].strip()
                if cleaned:
                    return f"{number} {cleaned}"
            return translated_text

        normalized_source_heading = re.sub(r"\s+", " ", source_heading).strip().upper()
        mapped_heading = HEADING_TERM_MAP.get(normalized_source_heading)
        if mapped_heading:
            return f"{number} {mapped_heading}"

        if re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", body):
            retried, success = safe_translate(source_heading)
            retried = apply_exact_replacements(strip_wrappers(retried)).strip()
            if success and re.search(r"[\u4e00-\u9fff]", retried):
                return f"{number} {retried}"
        return translated_text

    def classify_fallback_reason(message: str) -> str:
        lowered = message.lower()
        if "did not return valid json array" in lowered or "json array" in lowered:
            return "json_parse"
        if "length mismatch" in lowered:
            return "length_mismatch"
        if "http 429" in lowered:
            return "http_429"
        if "http 500" in lowered:
            return "http_500"
        if "http 502" in lowered:
            return "http_502"
        if "http 503" in lowered:
            return "http_503"
        if "http 504" in lowered:
            return "http_504"
        if "timed out" in lowered or "timeout" in lowered:
            return "timeout"
        return "network_or_other"

    def finalize_translation(src_text: str, translated_core: str, placeholders: dict[str, str]) -> str:
        leading_ws = src_text[: len(src_text) - len(src_text.lstrip())]
        trailing_ws = src_text[len(src_text.rstrip()):]
        restored = restore(translated_core, placeholders)
        restored = restore(restored, global_placeholders)
        restored = apply_exact_replacements(apply_company_rules(restored))
        restored = normalize_heading_translation(src_text, restored)
        return f"{leading_ws}{restored}{trailing_ws}"

    units = collect_units(soup)
    batch_items: list[dict[str, object]] = []
    batch_chars = 0
    request_batches: list[list[dict[str, object]]] = []

    def flush_batch() -> None:
        nonlocal batch_items, batch_chars
        if not batch_items:
            return
        request_batches.append(batch_items)
        batch_items = []
        batch_chars = 0

    def translate_batch_payload(
        items: list[dict[str, object]]
    ) -> tuple[list[dict[str, object]], list[str], int, list[str]]:
        def translate_resilient(sub_items: list[dict[str, object]]) -> tuple[list[str], int, list[str]]:
            protected_texts = [str(item["protected"]) for item in sub_items]
            try:
                return translator.translate_batch(
                    protected_texts,
                    source_lang=source_lang,
                    target_lang="zh-CN",
                ), 0, []
            except TranslationBackendError as exc:
                compact = " ".join(str(exc).split())[:300]
                detail = (
                    f"reason={classify_fallback_reason(str(exc))} "
                    f"batch_size={len(sub_items)} chars={sum(len(text) for text in protected_texts)} "
                    f"detail={compact}"
                )
                if len(sub_items) == 1:
                    translated, success = safe_translate(str(sub_items[0]["protected"]))
                    return [translated], 0 if success else 1, [detail]
                mid = len(sub_items) // 2
                left_parts, left_fallbacks, left_details = translate_resilient(sub_items[:mid])
                right_parts, right_fallbacks, right_details = translate_resilient(sub_items[mid:])
                return (
                    left_parts + right_parts,
                    left_fallbacks + right_fallbacks + 1,
                    [detail] + left_details + right_details,
                )

        parts, local_fallbacks, local_details = translate_resilient(items)
        return items, parts, local_fallbacks, local_details

    for idx, unit in enumerate(units):
        if not unit.source.strip():
            continue
        stats.total_non_empty += 1
        if unit.source in cache:
            write_unit(unit, cache[unit.source])
            continue
        if unit.source in pending_sources:
            pending_aliases.setdefault(unit.source, []).append(unit)
            continue
        if not should_translate(unit.source):
            result = apply_exact_replacements(apply_company_rules(unit.source))
            cache[unit.source] = result
            write_unit(unit, result)
            continue

        stats.translatable += 1
        core = unit.source.strip()
        protected, placeholders = protect(core, abbr_set, prefix=f"H{idx}")
        global_placeholders.update(placeholders)
        item_len = len(protected)
        if batch_items and (len(batch_items) >= batch_size_limit or batch_chars + item_len > batch_chars_limit):
            flush_batch()

        batch_items.append(
            {
                "unit": unit,
                "src": unit.source,
                "protected": protected,
                "placeholders": placeholders,
            }
        )
        pending_sources.add(unit.source)
        batch_chars += item_len

    flush_batch()

    if request_batches:
        with ThreadPoolExecutor(max_workers=max_concurrency) as executor:
            batch_results = list(executor.map(translate_batch_payload, request_batches))
        for items, parts, local_fallbacks, local_details in batch_results:
            stats.fallbacks += local_fallbacks
            stats.fallback_details.extend(local_details[:50])
            for item, translated in zip(items, parts):
                src_text = str(item["src"])
                result = finalize_translation(
                    src_text=src_text,
                    translated_core=translated,
                    placeholders=dict(item["placeholders"]),
                )
                cache[src_text] = result
                write_unit(item["unit"], result)
                for alias_unit in pending_aliases.pop(src_text, []):
                    write_unit(alias_unit, result)
                pending_sources.discard(src_text)
                translated_count += 1
                if result != src_text:
                    stats.translated += 1
                if translated_count % 100 == 0:
                    print(f"translated {translated_count} html segments...")
            if len(parts) < len(items):
                for item in items[len(parts):]:
                    src_text = str(item["src"])
                    write_unit(item["unit"], src_text)
                    cache[src_text] = src_text
                    for alias_unit in pending_aliases.pop(src_text, []):
                        write_unit(alias_unit, src_text)
                    pending_sources.discard(src_text)

    restore_all_unit_placeholders(units, global_placeholders)
    dst.write_text(str(soup), encoding="utf-8")
    stats.latin_only_segments, stats.garble_like_segments = collect_qa_stats(units)
    stats.runtime_notes = translator.get_runtime_notes()
    stats.usage_summary = translator.get_usage_summary()
    return stats


def main() -> None:
    _ensure_utf8_stdout()
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Path to input .html or .htm")
    parser.add_argument("--output", required=True, help="Path to output .html or .htm")
    parser.add_argument("--abbr-file", help="Optional file with abbreviations to preserve.")
    parser.add_argument("--source", default="auto", help="Source language: auto, en, fr, ar.")
    args = parser.parse_args()

    src = resolve_path(args.input)
    if not src.exists():
        raise SystemExit(f"Input not found: {src}")

    stats = translate_html(
        src=src,
        dst=Path(args.output),
        abbr_set=load_abbr_set(args.abbr_file),
        source_lang=args.source,
    )
    if stats.translatable and stats.translated == 0:
        raise SystemExit("Translation failed: no translatable HTML segment produced a changed output.")

    print(
        f"summary total_non_empty={stats.total_non_empty} "
        f"translatable={stats.translatable} translated={stats.translated} "
        f"fallbacks={stats.fallbacks} latin_only={len(stats.latin_only_segments)} "
        f"garble_like={len(stats.garble_like_segments)}"
    )
    if stats.latin_only_segments:
        print("latin_only_samples=")
        for idx, text in stats.latin_only_segments[:10]:
            print(f"{idx}\t{text}")
    if stats.garble_like_segments:
        print("garble_like_samples=")
        for idx, text in stats.garble_like_segments[:10]:
            print(f"{idx}\t{text}")
    if stats.fallback_details:
        print("fallback_samples=")
        for detail in stats.fallback_details[:20]:
            print(detail)
    if stats.runtime_notes:
        print("runtime_notes=")
        for note in stats.runtime_notes[:20]:
            print(note)
    if stats.usage_summary:
        print(
            "usage "
            f"requests={stats.usage_summary.get('request_count', 0)} "
            f"characters={stats.usage_summary.get('translated_characters', 0)} "
            f"segments={stats.usage_summary.get('translated_segments', 0)} "
            f"prompt_tokens={stats.usage_summary.get('prompt_tokens', 0)} "
            f"completion_tokens={stats.usage_summary.get('completion_tokens', 0)} "
            f"total_tokens={stats.usage_summary.get('total_tokens', 0)} "
            f"elapsed_seconds={stats.usage_summary.get('elapsed_seconds', 0.0)} "
            f"tokens_per_second={stats.usage_summary.get('tokens_per_second', 0.0)}"
        )
    print(args.output)


if __name__ == "__main__":
    main()
