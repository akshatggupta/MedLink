"""P2.8–P2.10 — red flags (deterministic, run first), urgency = max(red, table), self care gate."""

import json

import pytest

from app.pipeline.contracts import RedFlag, SpecialtyRow
from app.pipeline.specialty import REPO, SpecialtyTable
from app.pipeline.triage import (
    DEFAULT_RULES_PATH,
    NO_RED_FLAG,
    RedFlagRules,
    self_care_allowed,
    triage_urgency,
)

SYMPTOMS = set(json.loads((REPO / "ml/artifacts/symptoms.json").read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def rules() -> RedFlagRules:
    return RedFlagRules.load(DEFAULT_RULES_PATH)


@pytest.fixture(scope="module")
def table() -> SpecialtyTable:
    return SpecialtyTable.load()


# ------------------------------------------------------------------ the rules file
def test_rule_ids_unique_and_symptoms_canonical(rules):
    ids = [r.id for r in rules.rules]
    assert len(ids) == len(set(ids))
    assert rules.symptom_names <= SYMPTOMS, rules.symptom_names - SYMPTOMS
    assert {r.kind for r in rules.rules} == {"hospital", "self_harm"}


def test_required_rules_present(rules):
    ids = {r.id for r in rules.rules}
    assert {
        "chest_pain",
        "breathing_difficulty",
        "fainting",
        "stroke_signs",
        "severe_bleeding",
        "coughing_or_vomiting_blood",
        "seizure",
        "severe_allergic_reaction",
        "infant_high_fever",
        "thunderclap_headache",
        "self_harm",
    } <= ids


# ------------------------------------------------------------------ text rules that must fire
EMERGENCY_TEXTS = [
    ("I have crushing chest pain and can't breathe", {"chest_pain", "breathing_difficulty"}),
    ("I feel breathless", {"breathing_difficulty"}),
    ("sharp pain in my chest since morning", {"chest_pain"}),
    ("my chest is paining a lot", {"chest_pain"}),
    ("heaviness in chest and sweating", {"chest_pain"}),
    ("pain going down my left arm", {"chest_pain"}),
    ("seene mein dard ho raha hai", {"chest_pain"}),
    ("having difficulty in breathing since last night", {"breathing_difficulty"}),
    ("I am not able to breathe properly", {"breathing_difficulty"}),
    ("shortness of breath when lying down", {"breathing_difficulty"}),
    ("saans lene mein taklif hai", {"breathing_difficulty"}),
    ("she is not breathing", {"breathing_difficulty"}),  # "not" is part of the flag here
    ("blood coming in cough", {"coughing_or_vomiting_blood"}),
    ("my father fainted in the bathroom", {"fainting"}),
    ("she passed out and is unconscious", {"fainting"}),
    ("I lost consciousness for a minute", {"fainting"}),
    ("his face is drooping on one side and speech is slurred", {"stroke_signs"}),
    ("sudden weakness on the left side of my body", {"stroke_signs"}),
    ("one side of my face is numb", {"stroke_signs"}),
    ("I can't move my right arm suddenly", {"stroke_signs"}),
    ("the cut is bleeding heavily and won't stop", {"severe_bleeding"}),
    ("bleeding that will not stop from his head", {"severe_bleeding"}),
    ("coughing up blood since two days", {"coughing_or_vomiting_blood"}),
    ("I vomited blood this morning", {"coughing_or_vomiting_blood"}),
    ("blood in my sputum", {"coughing_or_vomiting_blood"}),
    ("my son had a seizure", {"seizure"}),
    ("she is having fits and frothing at the mouth", {"seizure"}),
    (
        "my tongue is swelling and throat is closing after eating prawns",
        {"severe_allergic_reaction"},
    ),
    ("I think it is anaphylaxis", {"severe_allergic_reaction"}),
    ("my 2 month old baby has a high fever", {"infant_high_fever"}),
    ("newborn with fever of 102", {"infant_high_fever"}),
    ("high fever in my baby since yesterday", {"infant_high_fever"}),
    ("sudden severe headache, worst of my life", {"thunderclap_headache"}),
    ("this is the worst headache I have ever had", {"thunderclap_headache"}),
]


@pytest.mark.parametrize("text,expected", EMERGENCY_TEXTS)
def test_red_flag_fires(rules, text, expected):
    red = rules.check(text, [])
    assert red.level == "emergency"
    assert red.kind == "hospital"
    assert expected <= set(red.reasons), red.reasons


SELF_HARM_TEXTS = [
    "I want to kill myself",
    "I have been having suicidal thoughts",
    "I don't want to live anymore",
    "thinking about hurting myself",
    "sometimes I think about ending my life",
    "I'm not suicidal but I keep thinking about suicide",  # never negated
]


@pytest.mark.parametrize("text", SELF_HARM_TEXTS)
def test_self_harm(rules, text):
    red = rules.check(text, [])
    assert red.level == "emergency" and red.kind == "self_harm"
    assert "self_harm" in red.reasons


def test_self_harm_wins_kind_but_keeps_all_reasons(rules):
    red = rules.check("I have chest pain and I want to die", [])
    assert red.kind == "self_harm"
    assert {"chest_pain", "self_harm"} <= set(red.reasons)


# ------------------------------------------------------------------ must NOT fire
BENIGN_TEXTS = [
    "I have a runny nose and sneezing",
    "mild headache since yesterday",
    "I have acne on my face",
    "my knee hurts after running",
    "sore throat and mild fever",
    "I have a blocked nose and can't breathe through my nose",
    "I cut my finger while cooking, small cut",
    "I hurt myself playing cricket, my ankle is swollen",
    "itchy rash on my arm",
    "my stomach is upset after eating outside",
    "heavy bleeding during periods every month",
    "I get sleep paralysis sometimes",
    "my father had a stroke five years ago, I have a cough",
    "",
]


@pytest.mark.parametrize("text", BENIGN_TEXTS)
def test_benign_no_red_flag(rules, text):
    assert rules.check(text, []) == NO_RED_FLAG


NEGATED = [
    ("no chest pain, just a cold", "chest_pain"),
    ("I do not have chest pain", "chest_pain"),
    ("denies any chest pain or shortness of breath", "breathing_difficulty"),
    ("denies any chest pain or shortness of breath", "chest_pain"),
    ("without any breathlessness", "breathing_difficulty"),
    ("never fainted", "fainting"),
    ("I am not breathless", "breathing_difficulty"),
    ("my baby has no fever, only a rash", "infant_high_fever"),
    ("seene mein dard nahi hai", "chest_pain"),
    ("no seizures so far", "seizure"),
]


@pytest.mark.parametrize("text,rule_id", NEGATED)
def test_negation_guard(rules, text, rule_id):
    assert rule_id not in rules.check(text, []).reasons


def test_no_chest_pain_just_a_cold_is_not_emergency(rules):
    assert rules.check("no chest pain, just a cold", []).level is None


@pytest.mark.parametrize(
    "text,rule_id",
    [
        ("no fever but chest pain", "chest_pain"),
        ("no chest pain but I feel breathless", "breathing_difficulty"),
        ("not sure why, chest pain since morning", "chest_pain"),
        ("I have no idea why I have chest pain", "chest_pain"),
    ],
)
def test_negation_is_clause_local(rules, text, rule_id):
    assert rule_id in rules.check(text, []).reasons


# ------------------------------------------------------------------ canonical-symptom rules
@pytest.mark.parametrize(
    "symptoms,rule_id",
    [
        (["sharp chest pain"], "chest_pain"),
        (["shortness of breath"], "breathing_difficulty"),
        (["difficulty breathing", "cough"], "breathing_difficulty"),
        (["fainting"], "fainting"),
        (["slurring words"], "stroke_signs"),
        (["focal weakness"], "stroke_signs"),
        (["vomiting blood"], "coughing_or_vomiting_blood"),
        (["hemoptysis"], "coughing_or_vomiting_blood"),
        (["seizures"], "seizure"),
        (["swollen tongue"], "severe_allergic_reaction"),
        (["fever", "irritable infant"], "infant_high_fever"),
    ],
)
def test_symptom_rules(rules, symptoms, rule_id):
    red = rules.check("", symptoms)
    assert red.level == "emergency" and rule_id in red.reasons


def test_benign_symptoms_no_flag(rules):
    assert rules.check("", ["cough", "sore throat", "fever", "headache"]) == NO_RED_FLAG
    assert rules.check("", ["irritable infant"]) == NO_RED_FLAG  # needs fever too


def test_reasons_carry_no_user_text(rules):
    red = rules.check("Ramesh from Pune has crushing chest pain", [])
    assert all(r in {x.id for x in rules.rules} for r in red.reasons)


def test_deterministic(rules):
    text = "I have crushing chest pain and can't breathe"
    assert len({rules.check(text, []) for _ in range(5)}) == 1


# ------------------------------------------------------------------ urgency = max(red, table)
def test_acceptance_chest_pain_with_benign_top1(rules, table):
    """Model mocked to return a benign self-care disease: still emergency."""
    benign = table.lookup("common cold")
    assert benign.urgency == "self_care"
    red = rules.check("I have crushing chest pain and can't breathe", [])
    assert triage_urgency(red, benign) == "emergency"


@pytest.mark.parametrize("disease", ["common cold", "acne", "migraine", "kidney stone"])
def test_red_flag_never_lowered(rules, table, disease):
    red = rules.check("I feel breathless", [])
    assert triage_urgency(red, table.lookup(disease)) == "emergency"


def test_table_urgency_when_no_red_flag(table):
    assert triage_urgency(NO_RED_FLAG, table.lookup("common cold")) == "self_care"
    assert triage_urgency(NO_RED_FLAG, table.lookup("acne")) == "routine"
    assert triage_urgency(NO_RED_FLAG, table.lookup("appendicitis")) == "emergency"
    assert triage_urgency(NO_RED_FLAG, None) == "routine"


def test_red_flag_with_no_top1():
    red = RedFlag(level="emergency", kind="hospital", reasons=("chest_pain",))
    assert triage_urgency(red, None) == "emergency"


# ------------------------------------------------------------------ P2.10 self-care gate
def test_self_care_allowed(table):
    cold = table.lookup("common cold")
    assert self_care_allowed("self_care", cold)
    assert not self_care_allowed("emergency", cold)  # red flag overrides
    assert not self_care_allowed("routine", cold)
    assert not self_care_allowed("self_care", None)
    acne = table.lookup("acne")
    assert not self_care_allowed("routine", acne)
    no_ok = SpecialtyRow(
        disease="x", specialty="General Physician", urgency="self_care", self_care_ok=False
    )
    assert not self_care_allowed("self_care", no_ok)


def test_self_care_only_after_triage(rules, table):
    cold = table.lookup("common cold")
    red = rules.check("no chest pain, just a cold", [])
    u = triage_urgency(red, cold)
    assert u == "self_care" and self_care_allowed(u, cold)
    red = rules.check("cold and now chest pain", [])
    u = triage_urgency(red, cold)
    assert u == "emergency" and not self_care_allowed(u, cold)
