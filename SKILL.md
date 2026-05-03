---
name: tender-translation-kld
description: Professional French (Algerian context), English, and Chinese tender translation and QA for engineering and oil & gas. Use when translating bid/tender Word documents (.docx) or HTML files (.html, .htm) to Chinese with strict term consistency, structure preservation, Sonatrach-style formal technical wording, and explicit post-translation QA.
---

# Tender Translation QA

Use this skill for low-freedom FR/EN to ZH tender translation. Prefer the bundled scripts over manual paragraph-by-paragraph translation.

## Required Workflow

1. Check the environment first.
   Confirm `Python 3.10+`, `python-docx` for `.docx`, and `beautifulsoup4` for `.html` or `.htm` are available.
   This skill is cloud-only and uses a single translation provider selected by `TENDER_TRANSLATION_PROVIDER`.
   `siliconflow` uses `tencent/Hunyuan-MT-7B` through `https://api.siliconflow.cn/v1/chat/completions` and requires `SILICONFLOW_API_KEY`.
   Keep this skill on a single SiliconFlow model path only. Do not add secondary cloud engines, and do not add or use local `transformers`, GPTQ, GGUF, or any other quantized on-device translation path for this skill.
2. Confirm the input format and direction.
   Accept `.docx`, `.html`, or `.htm` source files. Default direction is French or English to Chinese.
3. Inspect the source structure before translating.
   For `.docx`, note headings, tables, headers, footers, numbering, TOC-like lines, OCR noise, and dotted abbreviations.
   For `.html`, note visible text regions, metadata, repeated navigation text, legal notices, and whether the file contains embedded scripts or styles that must remain untouched.
4. Prefer user-provided terminology.
   If the user supplies a glossary, use it first. If no glossary is available and the user still wants to proceed, continue with an empty glossary and state that terminology can be normalized later.
5. Run the correct translation script.
   For `.docx`, run `scripts/translate_docx.py`.
   For `.html` or `.htm`, run `scripts/translate_html.py`.
   Both scripts read `TENDER_TRANSLATION_PROVIDER` and route to the configured cloud backend.
6. Review the script summary before delivery.
   Pay attention to `translated`, `fallbacks`, `latin_only`, and `garble_like`.
   If `translated=0`, if `latin_only` is abnormally high, if placeholders leak into output, or if large sections remain untranslated, do not deliver yet.
7. Apply post-processing cautiously.
   Use `scripts/postprocess_docx_terms.py` only for `.docx`, and only when its terminology fixes clearly match the current project scope.
8. Perform manual QA.
   Check headings, body text, tables, headers, footers, numbering, units, company names, standard references, and any residual English or French.
   For HTML, also check page title, `meta` description or keywords, `alt`, `title`, `placeholder`, and `aria-label` text when present.
9. Deliver the translated file in the same structural format.
   Output `.docx` for `.docx` input and `.html` for `.html` or `.htm` input. Preserve structure and report any unresolved terminology or QA issues.

## Format-Specific Rules

### DOCX

- Preserve paragraph order, table structure, numbering, headers, and footers.
- Do not merge paragraphs or rewrite the document layout.

### HTML

- Preserve DOM structure, tag order, IDs, classes, links, image sources, and form wiring.
- Translate only user-facing text and selected user-facing attributes.
- Do not translate inside `script`, `style`, `noscript`, `code`, `pre`, `svg`, or `math`.
- Do not alter `href`, `src`, `srcset`, inline event handlers, CSS class names, or data attributes unless the user explicitly requests broader localization work.

## Non-Negotiable Rules

- Do not treat "an output file exists" as proof that translation succeeded.
- Do not silently return the original source as if it were a translation.
- Do not delete sections, renumber lists, flatten tables, or change the order of content blocks.
- Do not mistranslate URLs, email addresses, units, dotted abbreviations, bid codes, or already-defined acronyms.
- Keep numbers, units, standard codes, and specification references unchanged unless the source itself is wrong.
- On first occurrence, prefer `Sonatrach` plus a Chinese gloss; later occurrences may keep `Sonatrach`.
- Do not introduce local model backends for this skill. Translation must stay on the configured cloud model path unless the user explicitly asks to redesign the skill around a different cloud provider.

## Scripts

- `scripts/translate_docx.py`
  Primary `.docx` translator. Use for body text, tables, headers, footers, protected abbreviations, and summary-based QA checks.
- `scripts/translate_html.py`
  Primary `.html` or `.htm` translator. Use for visible text nodes plus user-facing attributes such as `title`, `alt`, `placeholder`, `aria-label`, and `meta[name=description|keywords][content]`, while preserving DOM structure.
- `scripts/siliconflow_translate.py`
  Shared SiliconFlow translation client. Defaults to model `tencent/Hunyuan-MT-7B`, reads `SILICONFLOW_API_KEY`, and sends batch or single translation requests to SiliconFlow chat completions.
- `scripts/translation_backend.py`
  Cloud backend selector. Reads `TENDER_TRANSLATION_PROVIDER` and routes all translation through SiliconFlow `tencent/Hunyuan-MT-7B`.
- `scripts/postprocess_docx_terms.py`
  Optional `.docx` post-processing for known terminology or OCR or punctuation cleanup. Do not use it blindly on unrelated projects.

## Failure Modes To Guard Against

- The translation service fails and the script falls back to source text for most segments.
- Placeholder tokens leak into the output file.
- HTML structure is preserved but the visible text remains largely untranslated.
- Scripts, styles, or non-user-facing attributes are accidentally modified in HTML.
- OCR noise, dotted abbreviations, or tender codes are mistranslated.
- Company or legal entity names become inconsistent across the file.

## QA Notes

- State explicitly whether issues were found. If none were found, say so.
- If residual English or French remains, point to the exact paragraph, table cell, heading, or HTML fragment instead of describing it vaguely.
- For HTML, open the result and spot-check the title, headings, tables, forms, and image alt text after translation.
