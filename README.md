# Tender Translation KLD

## Agent Skill / 智能体技能

这是一个面向 Codex/AI agent 工作流的 agent skill。`SKILL.md` 定义了触发场景、执行步骤、QA 规则和不可跳过的交付检查，脚本目录提供 agent 可调用的自动化实现。

This repository is an agent skill for Codex/AI-agent workflows. `SKILL.md` defines when to use it, the required execution workflow, QA rules, and delivery checks; the scripts provide the automation an agent can run.

## 中文简介

`tender-translation-kld` 是面向工程、油气和采购标书场景的低自由度翻译 Skill。它用于将法语或英语标书 Word 文档（`.docx`）以及 HTML 文件（`.html` / `.htm`）翻译为中文，同时尽量保留原始结构、编号、表格、页眉页脚和用户可见的 HTML 属性。

该 Skill 默认使用 SiliconFlow 上的 `tencent/Hunyuan-MT-7B` 翻译路径，并通过脚本输出 QA 指标，避免“文件生成了但内容未真正翻译”的交付风险。

## English Overview

`tender-translation-kld` is a low-freedom tender translation skill for engineering, oil and gas, and procurement documents. It translates French or English tender Word files (`.docx`) and HTML files (`.html` / `.htm`) into Chinese while preserving document structure, numbering, tables, headers, footers, and user-facing HTML attributes.

The skill uses the SiliconFlow `tencent/Hunyuan-MT-7B` translation path by default and reports QA metrics so generated files are not mistaken for successful translations without validation.

## 适用场景 / Use Cases

- 法语或英语标书、询价文件、采购文件翻译成中文。
- Word 标书结构保留：标题、段落、编号、表格、页眉页脚。
- HTML 标书或网页内容本地化：可见文本、标题、alt、placeholder、aria-label。
- Sonatrach、阿尔及利亚油气采购语境下的正式技术中文表达。

- Translate French or English tender, bidding, and procurement files into Chinese.
- Preserve Word structure: headings, paragraphs, numbering, tables, headers, and footers.
- Localize HTML tender content: visible text, title, alt, placeholder, and aria-label attributes.
- Keep formal technical wording suitable for Sonatrach and Algerian oil and gas procurement contexts.

## Contents

- `SKILL.md` - Codex skill instructions and QA rules.
- `agents/openai.yaml` - Skill metadata for Codex-style invocation.
- `scripts/translate_docx.py` - Structure-preserving DOCX translator.
- `scripts/translate_html.py` - DOM-preserving HTML translator.
- `scripts/siliconflow_translate.py` - SiliconFlow translation client.
- `scripts/translation_backend.py` - Translation backend selector.
- `scripts/translation_prompts.py` - Prompt and token helpers.
- `scripts/postprocess_docx_terms.py` - Optional DOCX terminology cleanup.

## 安装 / Installation

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Set the translation provider and API key:

```powershell
$env:TENDER_TRANSLATION_PROVIDER = "siliconflow"
$env:SILICONFLOW_API_KEY = "your-api-key"
```

## 使用方法 / Usage

Translate a DOCX file:

```powershell
python .\scripts\translate_docx.py --input "C:\path\to\source.docx" --output "C:\path\to\source.zh.docx"
```

Translate an HTML file:

```powershell
python .\scripts\translate_html.py --input "C:\path\to\source.html" --output "C:\path\to\source.zh.html"
```

## QA 要求 / QA Requirements

交付前检查脚本摘要中的 `translated`、`fallbacks`、`latin_only` 和 `garble_like`。如果 `translated=0`、大量内容仍为拉丁字符、占位符泄漏或核心章节仍未翻译，不应交付。

Before delivery, inspect the script summary fields `translated`, `fallbacks`, `latin_only`, and `garble_like`. Do not deliver if `translated=0`, large sections remain in Latin text, placeholders leak into output, or key sections are still untranslated.

## Notes

This repository intentionally keeps translation on a cloud provider path. It does not include local quantized model backends.
