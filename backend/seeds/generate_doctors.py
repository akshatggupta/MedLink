"""Generate ``seeds/doctors.json`` — FICTITIOUS doctors for the demo (P5.4).

Run once from backend/:  python -m seeds.generate_doctors
Output is deterministic (fixed seed) and committed, so the seed command needs neither this
script nor the web app's ``public/data/doctors.json`` at run time (the API image has neither).

Starts from the five profiles in ``public/data/doctors.json`` and adds invented ones until
there are 66, with every specialty of ``ml/data/tables/specialties.csv`` covered at least
twice. Names, clinics and street addresses are invented; localities are real Ghaziabad /
Delhi NCR neighbourhoods and the coordinates are fixed points near their centres. No real
person or clinic is described.
"""

from __future__ import annotations

import csv
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = HERE / "doctors.json"
SEED = 319  # the paper's ID; any fixed number would do
TARGET = 66

FALLBACK_SPECIALTIES = [
    "General Physician", "Cardiology", "Dermatology", "Neurology", "Orthopedics", "Pediatrics",
    "Psychiatry", "ENT", "Gastroenterology", "Pulmonology", "Endocrinology", "Nephrology",
    "Urology", "Gynecology & Obstetrics", "Ophthalmology", "Oncology", "Rheumatology",
    "Infectious Disease", "Dentistry", "General Surgery", "Hematology", "Allergy & Immunology",
    "Emergency Medicine",
]
# extra doctors beyond two per specialty go to the most-used specialties
EXTRA = ["General Physician"] * 6 + ["Pediatrics"] * 3 + ["Gynecology & Obstetrics"] * 3 + [
    "Orthopedics", "Dermatology", "Cardiology", "ENT", "Dentistry", "Psychiatry",
]
LEGACY_SPECIALTY = {"Cardiologist": "Cardiology", "Dermatologist": "Dermatology",
                    "Pediatrician": "Pediatrics", "Orthopedic": "Orthopedics",
                    "Neurologist": "Neurology"}

QUALIFICATIONS = {
    "General Physician": "MBBS, MD (General Medicine)",
    "Cardiology": "MBBS, MD (Medicine), DM (Cardiology)",
    "Dermatology": "MBBS, MD (Dermatology)",
    "Neurology": "MBBS, MD (Medicine), DM (Neurology)",
    "Orthopedics": "MBBS, MS (Orthopaedics)",
    "Pediatrics": "MBBS, MD (Paediatrics)",
    "Psychiatry": "MBBS, MD (Psychiatry)",
    "ENT": "MBBS, MS (ENT)",
    "Gastroenterology": "MBBS, MD (Medicine), DM (Gastroenterology)",
    "Pulmonology": "MBBS, MD (Pulmonary Medicine)",
    "Endocrinology": "MBBS, MD (Medicine), DM (Endocrinology)",
    "Nephrology": "MBBS, MD (Medicine), DM (Nephrology)",
    "Urology": "MBBS, MS (Surgery), MCh (Urology)",
    "Gynecology & Obstetrics": "MBBS, MS (Obstetrics & Gynaecology)",
    "Ophthalmology": "MBBS, MS (Ophthalmology)",
    "Oncology": "MBBS, MD (Medicine), DM (Medical Oncology)",
    "Rheumatology": "MBBS, MD (Medicine), DM (Rheumatology)",
    "Infectious Disease": "MBBS, MD (Medicine), Fellowship (Infectious Diseases)",
    "Dentistry": "BDS, MDS",
    "General Surgery": "MBBS, MS (General Surgery)",
    "Hematology": "MBBS, MD (Medicine), DM (Clinical Haematology)",
    "Allergy & Immunology": "MBBS, MD (Medicine), Fellowship (Allergy & Immunology)",
    "Emergency Medicine": "MBBS, MD (Emergency Medicine)",
}
FOCUS = {
    "General Physician": "family medicine and preventive care",
    "Cardiology": "heart disease management and preventive cardiology",
    "Dermatology": "skin, hair and nail conditions",
    "Neurology": "headache, epilepsy and stroke follow-up",
    "Orthopedics": "joint, bone and sports injuries",
    "Pediatrics": "child health and vaccination",
    "Psychiatry": "anxiety, depression and sleep problems",
    "ENT": "ear, nose and throat conditions",
    "Gastroenterology": "digestive and liver conditions",
    "Pulmonology": "asthma, COPD and breathing problems",
    "Endocrinology": "diabetes and thyroid conditions",
    "Nephrology": "kidney health and dialysis care",
    "Urology": "urinary tract and prostate conditions",
    "Gynecology & Obstetrics": "women's health and pregnancy care",
    "Ophthalmology": "eye care and vision problems",
    "Oncology": "cancer care and follow-up",
    "Rheumatology": "arthritis and autoimmune conditions",
    "Infectious Disease": "fevers, infections and travel medicine",
    "Dentistry": "dental and oral health",
    "General Surgery": "general and laparoscopic surgery",
    "Hematology": "blood disorders and anaemia",
    "Allergy & Immunology": "allergies and immune conditions",
    "Emergency Medicine": "urgent and emergency care",
}
FEE_RANGE = {"General Physician": (300, 600), "Dentistry": (300, 700),
             "Emergency Medicine": (500, 900)}

# Real localities, invented street addresses; (locality, city, lat, lng) near the centre.
LOCALITIES = [
    ("Raj Nagar", "Ghaziabad", 28.6862, 77.4462),
    ("Indirapuram", "Ghaziabad", 28.6415, 77.3712),
    ("Vaishali", "Ghaziabad", 28.6449, 77.3398),
    ("Vasundhara", "Ghaziabad", 28.6602, 77.3609),
    ("Kaushambi", "Ghaziabad", 28.6413, 77.3247),
    ("Raj Nagar Extension", "Ghaziabad", 28.7049, 77.4300),
    ("Kavi Nagar", "Ghaziabad", 28.6741, 77.4485),
    ("Crossings Republik", "Ghaziabad", 28.6286, 77.4427),
    ("Sector 18", "Noida", 28.5708, 77.3261),
    ("Sector 62", "Noida", 28.6273, 77.3725),
    ("Laxmi Nagar", "Delhi", 28.6304, 77.2773),
    ("Mayur Vihar Phase 1", "Delhi", 28.6046, 77.2943),
    ("Preet Vihar", "Delhi", 28.6417, 77.2953),
    ("Karol Bagh", "Delhi", 28.6519, 77.1909),
    ("Lajpat Nagar", "Delhi", 28.5677, 77.2433),
    ("Dwarka Sector 10", "Delhi", 28.5810, 77.0574),
    ("Rohini Sector 7", "Delhi", 28.7158, 77.1153),
    ("DLF Phase 3", "Gurugram", 28.4916, 77.0930),
]
CLINIC_WORDS = ["Care", "Health", "Wellness", "Clinic", "Medical Centre", "Polyclinic", "Healthcare"]
CLINIC_PREFIX = ["Shanti", "Arogya", "Sanjeevani", "Jeevan", "Navjeevan", "Sparsh", "Aastha",
                 "Prakash", "Udaan", "Sahyog", "Kalyan", "Swasthya", "Asha", "Disha"]
FIRST = ["Aarav", "Ananya", "Vikram", "Meera", "Rohan", "Kavya", "Arjun", "Isha", "Siddharth",
         "Nisha", "Karan", "Pooja", "Aditya", "Sneha", "Rahul", "Divya", "Manish", "Shreya",
         "Varun", "Neha", "Amit", "Ritika", "Sanjay", "Tanvi", "Harsh", "Pallavi", "Nikhil",
         "Swati", "Gaurav", "Aditi", "Deepak", "Priyanka", "Vivek", "Simran", "Ashok", "Lata",
         "Mohit", "Kiran", "Rajat", "Shalini", "Yash", "Bhavna", "Tarun", "Rekha", "Sameer",
         "Anjali", "Kunal", "Monika", "Abhishek", "Garima"]
LAST = ["Agarwal", "Bansal", "Chauhan", "Dixit", "Goel", "Jain", "Kapoor", "Khanna", "Malhotra",
        "Mehta", "Mittal", "Nair", "Pandey", "Rastogi", "Saxena", "Sethi", "Singhal", "Tiwari",
        "Verma", "Yadav", "Bhatia", "Chopra", "Garg", "Iyer", "Joshi", "Kulkarni", "Rao",
        "Srivastava", "Tyagi", "Arora"]
LANGS = [["English", "Hindi"], ["English", "Hindi"], ["English", "Hindi", "Punjabi"],
         ["English", "Hindi", "Urdu"], ["English", "Hindi", "Bengali"], ["English", "Hindi", "Tamil"]]
SCHEDULE_PATTERNS = [
    # (weekdays, blocks [(start, end)], slot minutes)
    ([0, 1, 2, 3, 4, 5], [("10:00", "13:00"), ("17:00", "20:00")], 20),
    ([0, 1, 2, 3, 4], [("09:00", "14:00")], 30),
    ([0, 2, 4, 5], [("11:00", "15:00")], 15),
    ([1, 3, 5], [("16:00", "20:00")], 30),
    ([0, 1, 2, 3, 4, 5], [("18:00", "21:00")], 15),
    ([0, 1, 3, 4, 6], [("10:00", "14:00")], 20),
]


def load_specialties() -> list[str]:
    p = REPO / "ml" / "data" / "tables" / "specialties.csv"
    if p.exists():
        with open(p, encoding="utf-8", newline="") as f:
            return [r["name"].strip() for r in csv.DictReader(f) if r.get("name")]
    return FALLBACK_SPECIALTIES


def main() -> None:
    rng = random.Random(SEED)
    specialties = load_specialties()
    legacy = json.loads((REPO / "public" / "data" / "doctors.json").read_text(encoding="utf-8"))

    plan: list[str] = []
    for s in specialties:
        plan += [s, s]
    plan += [s for s in EXTRA if s in specialties]
    plan = plan[: max(TARGET, len(specialties) * 2)]

    doctors = []
    used_names: set[str] = set()
    # 1) the five legacy profiles keep their names, specialty, fee, experience, languages
    for i, d in enumerate(legacy):
        spec = LEGACY_SPECIALTY.get(d["specialty"], d["specialty"])
        if spec not in specialties:
            spec = "General Physician"
        plan.remove(spec)
        doctors.append({"key": f"legacy-{d['id']}", "name": d["name"], "specialty": spec,
                        "experience_years": int(d.get("experience", 5)), "fee_inr": int(d.get("fees", 500)),
                        "languages": d.get("languages", ["English", "Hindi"]),
                        "rating": float(d.get("rating", 4.5)), "city_hint": d.get("location")})
        used_names.add(d["name"])
    # 2) invented profiles for the rest
    n = 0
    for spec in plan:
        while True:
            name = f"Dr. {rng.choice(FIRST)} {rng.choice(LAST)}"
            if name not in used_names:
                break
        used_names.add(name)
        n += 1
        lo, hi = FEE_RANGE.get(spec, (500, 1200))
        doctors.append({"key": f"gen-{n:03d}", "name": name, "specialty": spec,
                        "experience_years": rng.randint(4, 28),
                        "fee_inr": rng.randrange(lo, hi + 1, 50),
                        "languages": rng.choice(LANGS), "rating": round(rng.uniform(4.0, 4.9), 1),
                        "city_hint": None})

    out = []
    for i, d in enumerate(doctors):
        locs = [loc for loc in LOCALITIES if d["city_hint"] in (None, loc[1])] or LOCALITIES
        loc_name, city, lat, lng = locs[i % len(locs)] if d["city_hint"] else rng.choice(LOCALITIES)
        # fixed offset of up to ~1 km so clinics in one locality do not overlap on the map
        lat = round(lat + rng.uniform(-0.009, 0.009), 5)
        lng = round(lng + rng.uniform(-0.009, 0.009), 5)
        clinic = f"{rng.choice(CLINIC_PREFIX)} {rng.choice(CLINIC_WORDS)}"
        address = f"{rng.randint(1, 250)}, Block {rng.choice('ABCDEFGHJK')}, {loc_name}, {city}"
        days, blocks, slot = SCHEDULE_PATTERNS[i % len(SCHEDULE_PATTERNS)]
        schedule = [{"weekday": wd, "start_time": a, "end_time": b, "slot_minutes": slot}
                    for wd in days for a, b in blocks]
        spec = d["specialty"]
        out.append({
            "key": d["key"],
            "name": d["name"],
            "specialty": spec,
            "qualifications": QUALIFICATIONS.get(spec, "MBBS"),
            "bio": (f"Fictitious profile for the MedLink demo. {d['experience_years']} years of "
                    f"experience in {FOCUS.get(spec, spec.lower())}."),
            "experience_years": d["experience_years"],
            "fee_inr": d["fee_inr"],
            "clinic_name": clinic,
            "address": address,
            "city": city,
            "lat": lat,
            "lng": lng,
            "languages": d["languages"],
            "rating": d["rating"],
            "image_url": "/placeholder.svg?height=300&width=300",
            "schedule": schedule,
        })
    OUT.write_text(json.dumps({"_note": "FICTITIOUS demo data generated by seeds/generate_doctors.py; "
                               "no real doctor, clinic or address.", "doctors": out},
                              indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    counts: dict[str, int] = {}
    for d in out:
        counts[d["specialty"]] = counts.get(d["specialty"], 0) + 1
    print(f"wrote {len(out)} doctors to {OUT}; min per specialty = {min(counts.values())}")


if __name__ == "__main__":
    main()
