"""P3.1 — fetch the MedlinePlus Health Topics compressed XML and write its manifest.

Only the Health Topics file is used. Its summaries are U.S. government works (public domain);
the Medical Encyclopedia, drug monographs and most images on MedlinePlus are licensed
third-party content and are never downloaded or ingested
(https://medlineplus.gov/about/using/usingcontent/).

Usage: python ml/src/kb_fetch.py [--out DIR] [--manifest PATH] [--force]
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
XML_PAGE = "https://medlineplus.gov/xml.html"
DEFAULT_OUT = REPO / "ml/data/raw/medlineplus"
DEFAULT_MANIFEST = REPO / "ml/data/tables/medlineplus_manifest.json"
USER_AGENT = "medlink-kb-builder/0.1"

ATTRIBUTION = (
    "Courtesy of MedlinePlus from the National Library of Medicine (MedlinePlus.gov)."
)
TERMS_URL = "https://medlineplus.gov/about/using/usingcontent/"

_ZIP_RE = re.compile(
    r'href="(https://medlineplus\.gov/xml/mplus_topics_compressed_(\d{4}-\d{2}-\d{2})\.zip)"'
)


def latest_zip_link(page_html: str) -> tuple[str, str]:
    """Return (url, yyyy-mm-dd) of the newest compressed Health Topics zip on the XML page."""
    links = _ZIP_RE.findall(page_html)
    if not links:
        raise RuntimeError(f"no mplus_topics_compressed_*.zip link found on {XML_PAGE}")
    return max(links, key=lambda t: t[1])


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(
    out_dir: Path = DEFAULT_OUT, manifest: Path = DEFAULT_MANIFEST, force: bool = False
) -> dict:
    """Download the newest zip (unless already present) and (re)write the manifest."""
    url, date = latest_zip_link(_get(XML_PAGE).decode("utf-8", "replace"))
    name = url.rsplit("/", 1)[1]
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name
    if force or not path.exists():
        data = _get(url)
        path.write_bytes(data)
    return write_manifest(path, url, date, manifest)


def write_manifest(
    path: Path, url: str, date: str, manifest: Path = DEFAULT_MANIFEST
) -> dict:
    doc = {
        "source": "MedlinePlus Health Topics (compressed XML)",
        "page": XML_PAGE,
        "file": path.name,
        "url": url,
        "file_date": date,
        "downloaded": dt.date.today().isoformat(),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "local_path": str(path.relative_to(REPO))
        if path.is_relative_to(REPO)
        else str(path),
        "licence": (
            "Health topic summaries are U.S. government works (public domain). Encyclopedia, "
            "drug monographs and images are licensed third-party content and are NOT used."
        ),
        "terms": TERMS_URL,
        "attribution": ATTRIBUTION,
    }
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return doc


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument(
        "--force", action="store_true", help="re-download even if the file exists"
    )
    args = ap.parse_args()
    print(json.dumps(fetch(args.out, args.manifest, args.force), indent=2))


if __name__ == "__main__":
    main()
