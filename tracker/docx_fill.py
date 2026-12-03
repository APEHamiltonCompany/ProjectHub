"""Fill label paragraphs and tagged content controls in a .docx (standard library only).

The compliance template has plain paragraphs such as "Part Number: ... Barcode: " and
"Description: " with no text fields, so values are written as a run right after the label.
Content controls that carry a w:tag are filled in place instead.
"""
from __future__ import annotations

import os
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

DOCUMENT = "word/document.xml"
SDT_RE = re.compile(r"<w:sdt>.*?</w:sdt>", re.S)
TAG_RE = re.compile(r'<w:tag\s+w:val="([^"]*)"\s*/>')
CONTENT_RE = re.compile(r"<w:sdtContent>(.*?)</w:sdtContent>", re.S)
PLACEHOLDER_RE = re.compile(r"<w:showingPlcHdr\s*/>")
PARAGRAPH_RE = re.compile(r"<w:p(?:\s[^>]*)?>.*?</w:p>", re.S)
RUN_RE = re.compile(r"<w:r(?:\s[^>]*)?>.*?</w:r>", re.S)
RPR_RE = re.compile(r"<w:rPr>.*?</w:rPr>", re.S)
TEXT_RE = re.compile(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", re.S)
BOLD_RE = re.compile(r"<w:b(?:\s[^>]*)?/>|<w:bCs(?:\s[^>]*)?/>")


def _run_text(run: str) -> str:
    return "".join(TEXT_RE.findall(run))


def _rpr(run: str) -> str:
    match = RPR_RE.search(run)
    if match is None:
        return ""
    inner = match.group(0)[len("<w:rPr>"):-len("</w:rPr>")]
    return "<w:rPr>%s</w:rPr>" % BOLD_RE.sub("", inner)


def _fill_tag(xml: str, tag: str, value: str) -> str | None:
    for match in SDT_RE.finditer(xml):
        segment = match.group(0)
        found = TAG_RE.search(segment)
        if found is None or found.group(1) != tag:
            continue
        content = CONTENT_RE.search(segment)
        if content is None:
            continue
        run = RUN_RE.search(content.group(1))
        new_content = '<w:sdtContent><w:r>%s<w:t xml:space="preserve">%s</w:t></w:r></w:sdtContent>' % (
            _rpr(run.group(0)) if run else "",
            escape(value),
        )
        updated = segment[:content.start()] + new_content + segment[content.end():]
        updated = PLACEHOLDER_RE.sub("", updated)
        return xml[:match.start()] + updated + xml[match.end():]
    return None


def _fill_label(xml: str, label: str, value: str) -> str:
    for paragraph in PARAGRAPH_RE.finditer(xml):
        text = "".join(_run_text(run.group(0)) for run in RUN_RE.finditer(paragraph.group(0)))
        stripped = text.lstrip()
        if not stripped.startswith(label):
            continue
        target = len(text) - len(stripped) + len(label)
        total = 0
        insert_at = None
        label_run = ""
        for run in RUN_RE.finditer(paragraph.group(0)):
            total += len(_run_text(run.group(0)))
            if total >= target:
                insert_at = run.end()
                label_run = run.group(0)
                break
        if insert_at is None:
            continue
        new_run = '<w:r>%s<w:t xml:space="preserve"> %s</w:t></w:r>' % (_rpr(label_run), escape(value))
        body = paragraph.group(0)
        updated = body[:insert_at] + new_run + body[insert_at:]
        return xml[:paragraph.start()] + updated + xml[paragraph.end():]
    raise ValueError("label not found: %s" % label)


def fill(path: str | os.PathLike[str], fields: list[tuple[str, str, str]]) -> None:
    """Write (tag, label, value) fields into the document; the tag is tried first, then the label."""
    target = Path(path)
    with zipfile.ZipFile(target) as archive:
        entries = [(info, archive.read(info.filename)) for info in archive.infolist()]
    xml = None
    for info, data in entries:
        if info.filename == DOCUMENT:
            xml = data.decode("utf-8")
    if xml is None:
        raise ValueError("no %s in %s" % (DOCUMENT, target))
    for tag, label, value in fields:
        filled = _fill_tag(xml, tag, value) if tag else None
        xml = filled if filled is not None else _fill_label(xml, label, value)
    tmp = target.with_name("%s.%s.tmp" % (target.name, os.getpid()))
    try:
        with zipfile.ZipFile(tmp, "w") as out:
            for info, data in entries:
                copy = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                copy.compress_type = info.compress_type
                copy.external_attr = info.external_attr
                copy.internal_attr = info.internal_attr
                copy.create_system = info.create_system
                out.writestr(copy, xml.encode("utf-8") if info.filename == DOCUMENT else data)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            os.remove(tmp)
