"""P3.5 fallback — MedQuAD (NIH question–answer pairs) as a second knowledge source.

Used only when MedlinePlus alone covers fewer than 70 % of the disease names at the 0.40
cut-off. Licence: CC BY 4.0 (https://github.com/abachaa/MedQuAD, readme.txt / LICENSE.txt).
Subsets 10–12 (A.D.A.M. encyclopedia, MedlinePlus drugs, herbs/supplements) had their answers
removed by the authors for copyright reasons and are skipped entirely. The repository archive is
read in memory from the zip; nothing is extracted.
"""

from __future__ import annotations

import hashlib
import re
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ARCHIVE_URL = "https://codeload.github.com/abachaa/MedQuAD/zip/refs/heads/master"
DEFAULT_ZIP = REPO / "ml/data/raw/medquad/MedQuAD-master.zip"
SKIP_SUBSETS = ("10_MPlus_ADAM_QA", "11_MPlusDrugs_QA", "12_MPlusHerbsSupplements_QA")
ATTRIBUTION = (
    "MedQuAD, Ben Abacha & Demner-Fushman, BMC Bioinformatics 2019 — CC BY 4.0 "
    "(https://github.com/abachaa/MedQuAD)"
)


def _download(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        ARCHIVE_URL, headers={"User-Agent": "medlink-kb-builder/0.1"}
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        path.write_bytes(r.read())


def _clean(s: str | None) -> str:
    return re.sub(r"[ \t]+", " ", (s or "")).strip()


def parse_medquad_xml(xml_bytes: bytes) -> dict | None:
    root = ET.fromstring(xml_bytes)
    focus = _clean(root.findtext("Focus"))
    pairs = []
    for qa in root.iter("QAPair"):
        q, a = _clean(qa.findtext("Question")), _clean(qa.findtext("Answer"))
        if q and a:
            pairs.append(f"Q: {q}\nA: {a}")
    if not focus or not pairs:
        return None
    return {
        "doc_id": f"medquad-{root.get('id')}",
        "source": "MedQuAD",
        "title": focus,
        "url": root.get("url", ""),
        "also_called": [],
        "groups": [root.get("source", "")],
        "summary": "\n\n".join(pairs),
    }


def load_medquad(zip_path: Path = DEFAULT_ZIP) -> tuple[list[dict], dict]:
    if not zip_path.exists():
        _download(zip_path)
    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    docs, seen = [], set()
    with zipfile.ZipFile(zip_path) as z:
        for name in sorted(z.namelist()):
            if not name.endswith(".xml") or any(f"/{s}/" in name for s in SKIP_SUBSETS):
                continue
            d = parse_medquad_xml(z.read(name))
            if d and d["doc_id"] not in seen:
                seen.add(d["doc_id"])
                docs.append(d)
    info = {
        "name": "MedQuAD",
        "file": zip_path.name,
        "url": ARCHIVE_URL,
        "sha256": sha,
        "skipped_subsets": list(SKIP_SUBSETS),
        "licence": "CC BY 4.0",
        "attribution": ATTRIBUTION,
    }
    return docs, info
