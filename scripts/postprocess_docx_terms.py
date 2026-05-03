from __future__ import annotations

import argparse
import re
from pathlib import Path

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph


EXACT_REPLACEMENTS = {
    "理学学士": "S.CI.B.S",
    "规格": "招标文件",
    "概要": "总目录",
    "概括": "目录",
    "附录": "附件",
    "文件模型": "文件模板",
    "监管行政": "行政法规文件",
    "第四部分": "第四节",
    "REDHIBITORY CRITERION": "否决性标准",
    "NB：": "注：",
    "STAGE 01：": "第一阶段：",
    "A。": "A.",
    "B。": "B.",
    "C。": "C.",
}

SUBSTRING_REPLACEMENTS = {
    "限制性国内和国际招标": "限制性国内及国际招标",
    "一般管理条款表（投标人须知）": "通用行政条款文件（投标人须知）",
    "第二节特殊要求（合同草案）": "第二节 专用技术要求文件（合同草案）",
    "第三节附件具体文件": "第三节 附件及专项文件",
    "一般行政条款": "通用行政条款",
    "录取通知书的可接受性以及评估标准和选择": "中标通知书的受理、评审标准与选择",
}

REGEX_REPLACEMENTS = [
    (re.compile(r"规格(?=的目的)"), "招标文件"),
    (re.compile(r"解除限制标准"), "否决性标准"),
]


def iter_all_paragraphs(doc: Document):
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, doc)
        elif isinstance(child, CT_Tbl):
            table = Table(child, doc)
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        yield paragraph

    for section in doc.sections:
        for paragraph in section.header.paragraphs:
            yield paragraph
        for table in section.header.tables:
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        yield paragraph

        for paragraph in section.footer.paragraphs:
            yield paragraph
        for table in section.footer.tables:
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        yield paragraph


def normalize_text(text: str) -> str:
    stripped = text.strip()
    if stripped in EXACT_REPLACEMENTS:
        leading = text[: len(text) - len(text.lstrip())]
        trailing = text[len(text.rstrip()):]
        text = f"{leading}{EXACT_REPLACEMENTS[stripped]}{trailing}"
    for source, target in SUBSTRING_REPLACEMENTS.items():
        text = text.replace(source, target)
    for pattern, replacement in REGEX_REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return text


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    doc = Document(Path(args.input))
    for paragraph in iter_all_paragraphs(doc):
        if paragraph.text:
            paragraph.text = normalize_text(paragraph.text)
    doc.save(Path(args.output))
    print(args.output)


if __name__ == "__main__":
    main()
