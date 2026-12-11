"""P2.7 — the disease -> specialty table h (Eq. 3) is complete and closed over the taxonomy."""

import csv
import json
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TABLES = REPO / "ml/data/tables"
DISEASES = json.loads((REPO / "ml/artifacts/diseases.json").read_text(encoding="utf-8"))
URGENCIES = ("emergency", "urgent", "routine", "self_care")
COLUMNS = ["disease", "specialty", "urgency", "self_care_ok", "reviewed"]
# never "human"/"clinician": no human reviewed this table
REVIEW_VALUES = {"draft", "agent_second_pass"}


def _read(name: str) -> tuple[list[str], list[dict[str, str]]]:
    with open(TABLES / name, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


@pytest.fixture(scope="module")
def taxonomy() -> list[str]:
    cols, rows = _read("specialties.csv")
    assert cols == ["name", "icon"]
    return [r["name"] for r in rows]


@pytest.fixture(scope="module")
def table() -> list[dict[str, str]]:
    cols, rows = _read("disease_specialty.csv")
    assert cols == COLUMNS
    return rows


def test_taxonomy_has_23_unique_specialties_with_icons(taxonomy):
    _, rows = _read("specialties.csv")
    assert len(taxonomy) == 23 and len(set(taxonomy)) == 23
    assert "General Physician" in taxonomy  # lookup fallback target
    assert all(r["icon"].strip() and r["icon"][0].isupper() for r in rows)


def test_every_disease_has_exactly_one_row(table):
    counts = Counter(r["disease"] for r in table)
    assert len(table) == len(DISEASES) == 773
    assert set(counts) == set(DISEASES)
    assert max(counts.values()) == 1


def test_no_blank_cells(table):
    for r in table:
        assert all(r[c] is not None and r[c].strip() for c in COLUMNS), r


def test_specialties_in_taxonomy(table, taxonomy):
    assert {r["specialty"] for r in table} <= set(taxonomy)


def test_urgency_and_flags_valid(table):
    for r in table:
        assert r["urgency"] in URGENCIES, r
        assert r["self_care_ok"] in ("true", "false"), r
        assert r["reviewed"] in REVIEW_VALUES, r
        if r["self_care_ok"] == "true":  # self care only for self-limiting minor rows
            assert r["urgency"] == "self_care", r


def test_review_covers_every_emergency_row_and_ten_percent(table):
    em = [r for r in table if r["urgency"] == "emergency"]
    assert all(r["reviewed"] == "agent_second_pass" for r in em)
    others = [r for r in table if r["urgency"] != "emergency"]
    reviewed_others = sum(r["reviewed"] == "agent_second_pass" for r in others)
    assert reviewed_others >= 0.10 * len(others)


@pytest.mark.parametrize(
    "disease,urgency",
    [
        ("heart attack", "emergency"),
        ("appendicitis", "emergency"),
        ("stroke", "emergency"),
        ("common cold", "self_care"),
        ("acne", "routine"),
    ],
)
def test_anchor_rows(table, disease, urgency):
    row = next(r for r in table if r["disease"] == disease)
    assert row["urgency"] == urgency


def test_summary_report_matches_table(table):
    summary = json.loads(
        (REPO / "ml/reports/specialty_table_summary.json").read_text(encoding="utf-8")
    )
    assert summary["n_rows"] == len(table)
    assert summary["per_specialty"] == dict(Counter(r["specialty"] for r in table))
    assert summary["per_urgency"] == {
        u: sum(r["urgency"] == u for r in table) for u in URGENCIES
    }
    rev = sum(r["reviewed"] == "agent_second_pass" for r in table)
    assert summary["reviewed"]["agent_second_pass"] == rev
    assert summary["reviewed"]["draft"] == len(table) - rev
