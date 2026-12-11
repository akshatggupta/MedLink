"""P3.2/P3.3 — parsing and 256/32 MiniLM-token chunking of the knowledge base."""

import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import itertools

from kb_chunk import (
    CHUNK_TOKENS,
    OVERLAP_TOKENS,
    _windows,
    chunk_doc,
    chunk_text,
    n_tokens,
)
from kb_parse import doc_body, parse_topics_xml, parse_topics_zip, strip_html

XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<health-topics total="2">
<health-topic title="Knee Injuries" url="https://medlineplus.gov/kneeinjuries.html" id="1" language="English">
<also-called>Knee pain</also-called>
<full-summary>&lt;p&gt;Your knee is a &lt;a href="x"&gt;joint&lt;/a&gt;.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;One&lt;/li&gt;&lt;li&gt;Two&lt;/li&gt;&lt;/ul&gt;</full-summary>
<group url="g" id="5">Bones, Joints and Muscles</group>
<site title="ency" url="https://medlineplus.gov/ency/article/1.htm"><organization>Medical Encyclopedia</organization></site>
</health-topic>
<health-topic title="Lesiones de rodilla" url="https://medlineplus.gov/spanish/x.html" id="2" language="Spanish">
<full-summary>&lt;p&gt;Rodilla&lt;/p&gt;</full-summary>
</health-topic>
</health-topics>"""


@pytest.fixture(scope="module")
def tok():
    try:
        from kb_chunk import minilm_tokenizer

        return minilm_tokenizer()
    except Exception as exc:  # noqa: BLE001 — offline and not cached
        pytest.skip(f"MiniLM tokenizer unavailable: {exc}")


def test_strip_html():
    assert strip_html("<p>A &amp; B</p>\n\n<p>C <b>d</b></p>") == "A & B\n\nC d"
    assert strip_html("<ul><li>x</li><li>y</li></ul>") == "- x\n- y"


def test_parse_english_only_and_fields():
    docs = parse_topics_xml(XML)
    assert len(docs) == 1
    d = docs[0]
    assert d["doc_id"] == "mplus-1" and d["title"] == "Knee Injuries"
    assert d["url"] == "https://medlineplus.gov/kneeinjuries.html"
    assert d["also_called"] == ["Knee pain"] and d["groups"] == [
        "Bones, Joints and Muscles"
    ]
    assert d["summary"] == "Your knee is a joint.\n\n- One\n- Two"
    assert "ency" not in d["summary"]  # <site> links are never ingested
    assert doc_body(d).startswith("Also called: Knee pain.\n\n")


def test_parse_zip(tmp_path):
    p = tmp_path / "t.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mplus_topics_2026-01-01.xml", XML)
    assert [d["title"] for d in parse_topics_zip(p)] == ["Knee Injuries"]


def test_windows_bounds_and_overlap():
    word_ids = [i // 3 for i in range(2000)]  # every word is 3 word-pieces
    budget = 240
    ws = _windows(word_ids, budget, OVERLAP_TOKENS)
    assert ws[0][0] == 0 and ws[-1][1] == len(word_ids)
    for s, e in ws:
        assert 0 < e - s <= budget
        assert s == 0 or word_ids[s] != word_ids[s - 1]  # starts on a word
        assert e == len(word_ids) or word_ids[e] != word_ids[e - 1]  # ends on a word
    for (_, e0), (s1, _) in itertools.pairwise(ws):
        assert OVERLAP_TOKENS <= e0 - s1 < OVERLAP_TOKENS + 3


def test_short_doc_is_one_chunk(tok):
    d = parse_topics_xml(XML)[0]
    chunks = chunk_doc(tok, d, doc_body(d))
    assert len(chunks) == 1
    c = chunks[0]
    assert c["id"] == "mplus-1#0"
    assert c["text"].startswith("Knee Injuries\n")
    assert {"doc_id", "title", "url", "chunk_index"} <= c["metadata"].keys()


def test_long_doc_chunks_fit_the_embedder(tok):
    body = " ".join(
        f"Sentence {i} explains osteoarthritis and inflammation." for i in range(300)
    )
    chunks = chunk_text(tok, "Osteoarthritis", body)
    assert len(chunks) > 3
    lens = [n_tokens(tok, c) for c in chunks]
    assert max(lens) <= CHUNK_TOKENS  # never truncated by the 256-token embedder
    assert (
        min(lens[:-1]) >= CHUNK_TOKENS - 5
    )  # full chunks use (almost) the whole window
    assert all(c.startswith("Osteoarthritis\n") for c in chunks)
    # consecutive chunks overlap by >= 32 body word-pieces
    for a, b in itertools.pairwise(chunks):
        ta = tok.encode(a.split("\n", 1)[1], add_special_tokens=False).ids
        tb = tok.encode(b.split("\n", 1)[1], add_special_tokens=False).ids
        assert any(ta[-k:] == tb[:k] for k in range(OVERLAP_TOKENS, OVERLAP_TOKENS + 6))


def test_tokenizer_has_no_truncation(tok):
    assert len(tok.encode("word " * 1000).ids) > 1000


def test_manifest_has_no_raw_data_and_sha():
    man = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "data/tables/medlineplus_manifest.json"
        ).read_text()
    )
    assert len(man["sha256"]) == 64 and man["file"].startswith(
        "mplus_topics_compressed_"
    )
