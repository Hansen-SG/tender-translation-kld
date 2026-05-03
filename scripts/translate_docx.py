from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from translation_backend import TranslationBackendError, build_translator_from_env


URL_RE = re.compile(r"https?://\S+|www\.\S+")
EMAIL_RE = re.compile(r"[\w.+'-]+@[\w-]+\.[\w.-]+")
UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s?(?:%|degC|degF|km|m|mm|cm|kg|g|t|MPa|kPa|Pa|psi|bar|kW|MW|W|V|kV|A|Hz|m3|m\^3|L|ml|s|min|h|d|ppm|ppb)\b"
)
ABBR_RE = re.compile(r"\b[A-Z][A-Z0-9&/\-]{1,}\b")
DOTTED_ABBR_RE = re.compile(r"\b[A-Z0-9]+(?:\.[A-Z0-9]+){1,}\b")
NUMERIC_SECTION_RE = re.compile(r"^\d+(?:\.\d+)+$")
TOC_PAGE_RE = re.compile(r"^[\s.\u00A0\u2007\u202F]*[0-9IVXLC]+[\s.\u00A0\u2007\u202F]*$")
SECTION_LINE_RE = re.compile(r"\bSection\s+[IVXLC0-9]+\b", re.IGNORECASE)
LEGAL_ENTITY_RE = re.compile(
    r"\b(?:SARL|EURL|SPA|SNC|GROUPE|GROUP)\b(?:[\s\-'/,]+[A-Za-zÀ-ÖØ-öø-ÿ0-9.]+){1,8}",
    re.IGNORECASE,
)
ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")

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

PHRASE_MAP = {
    "APPEL D'OFFRES": "招标",
    "Dossier technique": "技术文件",
    "CAHIER DES CHARGES": "招标文件",
    "REDHIBITORY CRITERION": "否决性标准",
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
    "DEVIS QUANTITATIF ET ESTIMATIF DETAILLE POUR LES SOUMISSIONNAIRES ETRANGERS": "国外投标人详细数量估算报价明细",
    "DEVIS QUANTITATIF ET ESTIMATIF DETAILLE POUR LES SOUMISSIONAIRES ETRANGERS": "国外投标人详细数量估算报价明细",
}

_SPACE_EQUIV = {" ", "\u00A0", "\u2007", "\u202F"}


@dataclass
class TranslationStats:
    total_non_empty: int = 0
    translatable: int = 0
    translated: int = 0
    fallbacks: int = 0
    latin_only_paragraphs: list[tuple[int, str]] = field(default_factory=list)
    garble_like_paragraphs: list[tuple[int, str]] = field(default_factory=list)
    fallback_details: list[str] = field(default_factory=list)
    runtime_notes: list[str] = field(default_factory=list)
    usage_summary: dict[str, int | float] = field(default_factory=dict)


@dataclass
class ParagraphEntry:
    paragraph: Paragraph
    scope_id: str


def _ensure_utf8_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _normalize_spaces(s: str) -> str:
    return "".join(" " if ch in _SPACE_EQUIV else ch for ch in s)


def resolve_path(path_str: str) -> Path:
    path = Path(path_str)
    if path.exists():
        return path

    normalized = Path(_normalize_spaces(path_str))
    if normalized.exists():
        return normalized

    parent = path.parent if str(path.parent) else Path(".")
    if not parent.exists():
        return path

    target_name = _normalize_spaces(path.name).casefold()
    try:
        for child in parent.iterdir():
            if child.is_file() and _normalize_spaces(child.name).casefold() == target_name:
                return child
    except OSError:
        pass
    return path


def iter_block_items(parent):
    for child in parent.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, parent)
        elif isinstance(child, CT_Tbl):
            yield Table(child, parent)


def protect(text: str, abbr_set: set[str], prefix: str = "") -> tuple[str, dict[str, str]]:
    placeholders: dict[str, str] = {}
    idx = 0
    normalized_prefix = re.sub(r"[^A-Za-z0-9]", "", prefix) or "P"

    def placeholder_key(kind: str) -> str:
        nonlocal idx
        key = f"__{normalized_prefix}_{kind}_{idx}__"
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


def should_translate(text: str) -> bool:
    return bool(text and text.strip() and (re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", text) or ARABIC_RE.search(text)))


def split_sections_into_lines(line: str) -> list[str]:
    matches = list(SECTION_LINE_RE.finditer(line))
    if len(matches) < 2:
        return [line]

    out: list[str] = []
    prefix = line[:matches[0].start()].strip()
    if prefix:
        out.append(prefix)
    for i, match in enumerate(matches):
        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(line)
        segment = line[start:end].strip()
        if segment:
            out.append(segment)
    return out


def load_abbr_set(path: str | None) -> set[str]:
    if not path:
        return set()
    file_path = Path(path)
    if not file_path.exists():
        raise SystemExit(f"Abbreviation list not found: {file_path}")

    items: set[str] = set()
    for line in file_path.read_text(encoding="utf-8").splitlines():
        token = line.strip()
        if token and not token.startswith("#"):
            items.add(token)
    return items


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
    stripped = text.strip()
    normalized_annex = normalize_known_annex_title(text)
    if normalized_annex is not None:
        return normalized_annex
    if re.fullmatch(r"Participants\s*:\s*Un\s*\(01\)\s*groupe\s*de\s*douze\s*\(12\)\s*personnes\.?", stripped, re.IGNORECASE):
        return "参与者：1组，每组12人。"
    if re.fullmatch(
        r"Participants\s*:\s*deux\s*\(02\)\s*groupes\s*de\s*douze\s*\(12\)\s*personnes\.?\s*\(Vingt-quatre\s*\(24\)\s*personnes\s*au\s*total\)\.?",
        stripped,
        re.IGNORECASE,
    ):
        return "参与者：2组，每组12人（共24人）。"
    if re.fullmatch(r"Dur[ée]e\s*:\s*Dix\s*\(10\)\s*jours\s*par\s*groupe\.?", stripped, re.IGNORECASE):
        return "培训时长：每组10天。"
    for source, target in PHRASE_MAP.items():
        text = re.sub(re.escape(source), target, text, flags=re.IGNORECASE)
    return text


def collect_all_paragraph_entries(doc: Document) -> list[ParagraphEntry]:
    entries: list[ParagraphEntry] = []

    for block_index, block in enumerate(iter_block_items(doc)):
        if isinstance(block, Paragraph):
            entries.append(ParagraphEntry(paragraph=block, scope_id="body_text"))
        else:
            for row_index, row in enumerate(block.rows):
                for cell_index, cell in enumerate(row.cells):
                    scope_id = f"body_table_{block_index}_r{row_index}_c{cell_index}"
                    for paragraph in cell.paragraphs:
                        entries.append(ParagraphEntry(paragraph=paragraph, scope_id=scope_id))

    for section_index, section in enumerate(doc.sections):
        for paragraph in section.header.paragraphs:
            entries.append(ParagraphEntry(paragraph=paragraph, scope_id=f"section_{section_index}_header_text"))
        for table_index, table in enumerate(section.header.tables):
            for row_index, row in enumerate(table.rows):
                for cell_index, cell in enumerate(row.cells):
                    scope_id = f"section_{section_index}_header_table_{table_index}_r{row_index}_c{cell_index}"
                    for paragraph in cell.paragraphs:
                        entries.append(ParagraphEntry(paragraph=paragraph, scope_id=scope_id))

        for paragraph in section.footer.paragraphs:
            entries.append(ParagraphEntry(paragraph=paragraph, scope_id=f"section_{section_index}_footer_text"))
        for table_index, table in enumerate(section.footer.tables):
            for row_index, row in enumerate(table.rows):
                for cell_index, cell in enumerate(row.cells):
                    scope_id = f"section_{section_index}_footer_table_{table_index}_r{row_index}_c{cell_index}"
                    for paragraph in cell.paragraphs:
                        entries.append(ParagraphEntry(paragraph=paragraph, scope_id=scope_id))

    return entries


def collect_qa_stats(paragraphs: list[Paragraph]) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    latin_only: list[tuple[int, str]] = []
    garble_like: list[tuple[int, str]] = []
    for idx, paragraph in enumerate(paragraphs):
        text = paragraph.text.strip()
        if not text:
            continue
        has_cn = bool(re.search(r"[\u4e00-\u9fff]", text))
        has_latin = bool(re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", text))
        if has_latin and not has_cn and len(latin_only) < 20:
            latin_only.append((idx, text[:180]))
        if ("???" in text or "\ufffd" in text) and len(garble_like) < 20:
            garble_like.append((idx, text[:180]))
    return latin_only, garble_like


def restore_document_placeholders(paragraphs: list[Paragraph], placeholders: dict[str, str]) -> int:
    restored_count = 0
    for paragraph in paragraphs:
        original = paragraph.text
        restored = restore(original, placeholders)
        if restored != original:
            paragraph.text = restored
            restored_count += 1
    return restored_count


def translate_docx(src: Path, dst: Path, abbr_set: set[str], source_lang: str) -> TranslationStats:
    doc = Document(src)
    entries = collect_all_paragraph_entries(doc)
    paragraphs = [entry.paragraph for entry in entries]
    translator = build_translator_from_env()
    cache: dict[str, str] = {}
    global_placeholders: dict[str, str] = {}
    company_seen: set[str] = set()
    stats = TranslationStats()
    batch_size_limit = translator.batch_size_hint
    batch_chars_limit = translator.batch_chars_hint
    max_concurrency = max(1, translator.max_concurrency)
    pending_sources: set[str] = set()
    pending_aliases: dict[str, list[Paragraph]] = {}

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

    def translate_single(src_text: str, idx: int) -> str:
        if src_text in cache:
            return cache[src_text]
        if not should_translate(src_text):
            result = apply_exact_replacements(apply_company_rules(src_text))
            cache[src_text] = result
            return result

        leading_ws = src_text[: len(src_text) - len(src_text.lstrip())]
        trailing_ws = src_text[len(src_text.rstrip()):]
        core = src_text.strip()
        protected, placeholders = protect(core, abbr_set, prefix=f"S{idx}_")
        global_placeholders.update(placeholders)
        translated, success = safe_translate(protected)
        if not success:
            stats.fallbacks += 1
        restored = restore(translated, placeholders)
        restored = restore(restored, global_placeholders)
        restored = apply_exact_replacements(apply_company_rules(restored))
        result = f"{leading_ws}{restored}{trailing_ws}"
        cache[src_text] = result
        if success and restored != core:
            stats.translated += 1
        return result

    def translate_preserving_separators(src_text: str, idx: int) -> str:
        output: list[str] = []
        for line_i, line in enumerate(src_text.split("\n")):
            for sub_i, sub_line in enumerate(split_sections_into_lines(line)):
                if "\t" not in sub_line:
                    output.append(translate_single(sub_line, idx + line_i + sub_i))
                    continue

                translated_parts: list[str] = []
                for part_i, part in enumerate(sub_line.split("\t")):
                    if TOC_PAGE_RE.match(part):
                        translated_parts.append(part)
                    else:
                        translated_parts.append(translate_single(part, idx + line_i + sub_i + part_i))
                output.append("\t".join(translated_parts))
        return "\n".join(output)

    batch_items: list[dict[str, object]] = []
    batch_chars = 0
    translated_count = 0
    saved_count = 0
    request_batches: list[list[dict[str, object]]] = []
    current_batch_scope: str | None = None

    def flush_batch() -> None:
        nonlocal batch_items, batch_chars, current_batch_scope
        if not batch_items:
            return
        request_batches.append(batch_items)
        batch_items = []
        batch_chars = 0
        current_batch_scope = None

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

    for idx, entry in enumerate(entries):
        paragraph = entry.paragraph
        scope_id = entry.scope_id
        src_text = paragraph.text
        if not src_text or not src_text.strip():
            continue
        stats.total_non_empty += 1
        if src_text in cache:
            paragraph.text = cache[src_text]
            continue
        if src_text in pending_sources:
            pending_aliases.setdefault(src_text, []).append(paragraph)
            continue
        if "\t" in src_text or "\n" in src_text:
            flush_batch()
            stats.translatable += 1
            paragraph.text = translate_preserving_separators(src_text, idx)
            translated_count += 1
            continue
        if not should_translate(src_text):
            paragraph.text = apply_exact_replacements(apply_company_rules(src_text))
            cache[src_text] = paragraph.text
            continue

        stats.translatable += 1
        protected, placeholders = protect(src_text.strip(), abbr_set, prefix=f"P{idx}_")
        global_placeholders.update(placeholders)
        item_len = len(protected)
        if batch_items and current_batch_scope != scope_id:
            flush_batch()
        if batch_items and (len(batch_items) >= batch_size_limit or batch_chars + item_len > batch_chars_limit):
            flush_batch()

        batch_items.append(
            {
                "paragraph": paragraph,
                "src": src_text,
                "protected": protected,
                "placeholders": placeholders,
                "scope_id": scope_id,
            }
        )
        current_batch_scope = scope_id
        pending_sources.add(src_text)
        batch_chars += item_len

    flush_batch()

    if request_batches:
        with ThreadPoolExecutor(max_workers=max_concurrency) as executor:
            batch_results = list(executor.map(translate_batch_payload, request_batches))
        for items, parts, local_fallbacks, local_details in batch_results:
            stats.fallbacks += local_fallbacks
            stats.fallback_details.extend(local_details[:50])
            for item, translated in zip(items, parts):
                result = apply_exact_replacements(
                    apply_company_rules(restore(translated, dict(item["placeholders"])))
                )
                result = restore(result, global_placeholders)
                item["paragraph"].text = result
                cache[str(item["src"])] = result
                for alias_paragraph in pending_aliases.pop(str(item["src"]), []):
                    alias_paragraph.text = result
                pending_sources.discard(str(item["src"]))
                translated_count += 1
                if result != item["src"]:
                    stats.translated += 1
                if translated_count % 100 == 0:
                    print(f"translated {translated_count} paragraphs...")
            if len(parts) < len(items):
                for item in items[len(parts):]:
                    src_text = str(item["src"])
                    item["paragraph"].text = src_text
                    cache[src_text] = src_text
                    for alias_paragraph in pending_aliases.pop(src_text, []):
                        alias_paragraph.text = src_text
                    pending_sources.discard(src_text)
            if translated_count - saved_count >= 200:
                doc.save(dst)
                saved_count = translated_count

    restore_document_placeholders(paragraphs, global_placeholders)
    doc.save(dst)
    stats.latin_only_paragraphs, stats.garble_like_paragraphs = collect_qa_stats(paragraphs)
    stats.runtime_notes = translator.get_runtime_notes()
    stats.usage_summary = translator.get_usage_summary()
    return stats


def main() -> None:
    _ensure_utf8_stdout()
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Path to input .docx")
    parser.add_argument("--output", required=True, help="Path to output .docx")
    parser.add_argument("--abbr-file", help="Optional file with abbreviations to preserve.")
    parser.add_argument("--source", default="auto", help="Source language: auto, en, fr, ar.")
    args = parser.parse_args()

    src = resolve_path(args.input)
    if not src.exists():
        raise SystemExit(f"Input not found: {src}")

    stats = translate_docx(
        src=src,
        dst=Path(args.output),
        abbr_set=load_abbr_set(args.abbr_file),
        source_lang=args.source,
    )
    if stats.translatable and stats.translated == 0:
        raise SystemExit("Translation failed: no translatable paragraph produced a changed output.")
    print(
        f"summary total_non_empty={stats.total_non_empty} "
        f"translatable={stats.translatable} translated={stats.translated} "
        f"fallbacks={stats.fallbacks} latin_only={len(stats.latin_only_paragraphs)} "
        f"garble_like={len(stats.garble_like_paragraphs)}"
    )
    if stats.latin_only_paragraphs:
        print("latin_only_samples=")
        for idx, text in stats.latin_only_paragraphs[:10]:
            print(f"{idx}\t{text}")
    if stats.garble_like_paragraphs:
        print("garble_like_samples=")
        for idx, text in stats.garble_like_paragraphs[:10]:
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
