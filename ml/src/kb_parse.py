"""P3.2 — parse MedlinePlus Health Topics XML into plain-text documents.

One document per English <health-topic>: title, URL, "also called" names, the full summary
with HTML stripped, and its groups. Spanish topics are skipped. Only <full-summary> text is
used; <site> links (which point to, among others, the licensed Medical Encyclopedia) are not
followed or ingested.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path

_BLOCK = {
    "p",
    "div",
    "ul",
    "ol",
    "li",
    "br",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "tr",
    "table",
}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "li":
            self.parts.append("\n- ")
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK and tag != "li":
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def strip_html(fragment: str) -> str:
    """HTML fragment -> plain text; paragraphs separated by one blank line, list items '- '."""
    p = _TextExtractor()
    p.feed(fragment)
    p.close()
    text = "".join(p.parts).replace("\xa0", " ")
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in text.split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln:
            out.append(ln)
        elif out and out[-1] != "":
            out.append("")
    # keep list items tight: drop blank lines between consecutive "- " items
    tight: list[str] = []
    for i, ln in enumerate(out):
        if (
            ln == ""
            and i + 1 < len(out)
            and out[i + 1].startswith("- ")
            and tight
            and tight[-1].startswith("- ")
        ):
            continue
        tight.append(ln)
    return "\n".join(tight).strip()


def parse_topics_xml(xml_bytes: bytes) -> list[dict]:
    """Return English health topics as dicts, in file order."""
    root = ET.fromstring(xml_bytes)
    docs: list[dict] = []
    for t in root.iter("health-topic"):
        if t.get("language") != "English":
            continue
        summary_el = t.find("full-summary")
        summary = strip_html(summary_el.text or "") if summary_el is not None else ""
        if not summary:
            continue
        docs.append(
            {
                "doc_id": f"mplus-{t.get('id')}",
                "source": "MedlinePlus",
                "title": (t.get("title") or "").strip(),
                "url": (t.get("url") or "").strip(),
                "also_called": [
                    a.text.strip() for a in t.findall("also-called") if a.text
                ],
                "groups": [g.text.strip() for g in t.findall("group") if g.text],
                "summary": summary,
            }
        )
    return docs


def parse_topics_zip(zip_path: Path) -> list[dict]:
    """Read the single mplus_topics_*.xml inside the compressed zip, without extracting it."""
    with zipfile.ZipFile(zip_path) as z:
        names = [
            n
            for n in z.namelist()
            if n.startswith("mplus_topics_") and n.endswith(".xml")
        ]
        if len(names) != 1:
            raise RuntimeError(
                f"expected one mplus_topics_*.xml in {zip_path}, got {names}"
            )
        return parse_topics_xml(z.read(names[0]))


def doc_body(doc: dict) -> str:
    """The text that gets chunked (the title is added to every chunk separately)."""
    body = doc["summary"]
    if doc.get("also_called"):
        body = f"Also called: {', '.join(doc['also_called'])}.\n\n{body}"
    return body
