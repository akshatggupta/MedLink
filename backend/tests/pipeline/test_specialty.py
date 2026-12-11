"""P2.9 — SpecialtyTable: h of Eq. 3 with a safe fallback."""

import json

import pytest

from app.pipeline.contracts import URGENCY_ORDER, SpecialtyRow
from app.pipeline.specialty import (
    DEFAULT_TABLE_PATH,
    FALLBACK_SPECIALTY,
    REPO,
    SpecialtyTable,
)

DISEASES = json.loads((REPO / "ml/artifacts/diseases.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def table() -> SpecialtyTable:
    return SpecialtyTable.load(DEFAULT_TABLE_PATH)


def test_loads_all_773(table):
    assert len(table) == 773
    assert all(d in table for d in DISEASES)


def test_specialties_closed_taxonomy(table):
    specs = table.specialties()
    assert len(specs) == 23 and FALLBACK_SPECIALTY in specs
    assert {table.lookup(d).specialty for d in DISEASES} <= set(specs)
    assert all(table.icon(s) for s in specs)


@pytest.mark.parametrize(
    "disease,specialty,urgency",
    [
        ("heart attack", "Cardiology", "emergency"),
        ("appendicitis", "General Surgery", "emergency"),
        ("stroke", "Neurology", "emergency"),
        ("common cold", "General Physician", "self_care"),
        ("acne", "Dermatology", "routine"),
        ("migraine", "Neurology", "routine"),
    ],
)
def test_lookup_known(table, disease, specialty, urgency):
    row = table.lookup(disease)
    assert isinstance(row, SpecialtyRow)
    assert (row.specialty, row.urgency) == (specialty, urgency)


def test_lookup_is_case_and_space_insensitive(table):
    assert table.lookup("  Heart   Attack ") == table.lookup("heart attack")


def test_unknown_disease_falls_back(table, caplog):
    with caplog.at_level("WARNING"):
        row = table.lookup("not a real disease")
    assert row.specialty == FALLBACK_SPECIALTY
    assert row.urgency == "routine" and row.self_care_ok is False
    assert "specialty_lookup_fallback" in caplog.text


def test_rows_valid(table):
    for d in DISEASES:
        row = table.lookup(d)
        assert row.urgency in URGENCY_ORDER
        assert not row.self_care_ok or row.urgency == "self_care"


def test_rejects_specialty_outside_taxonomy(tmp_path):
    (tmp_path / "specialties.csv").write_text("name,icon\nGeneral Physician,Stethoscope\n")
    bad = tmp_path / "disease_specialty.csv"
    bad.write_text(
        "disease,specialty,urgency,self_care_ok,reviewed\nflu,Astrology,self_care,true,draft\n"
    )
    with pytest.raises(ValueError, match="not in taxonomy"):
        SpecialtyTable.load(bad)
