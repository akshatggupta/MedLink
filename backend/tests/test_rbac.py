"""P5.6 / P7.8: role checks and object-level checks."""

from tests.conftest import login, register
from tests.helpers import any_doctor, first_open_slot, new_client


async def test_anonymous_cannot_book_or_read(client, seeded):
    d = await any_doctor(client)
    slot = await first_open_slot(client, d["id"])
    r = await client.post("/api/v1/appointments", json={"doctor_id": d["id"], "slot_start": slot})
    assert r.status_code == 401
    assert (await client.get("/api/v1/appointments")).status_code == 401
    assert (await client.get("/api/v1/doctor/appointments")).status_code == 401
    assert (await client.get("/api/v1/me/export")).status_code == 401


async def test_role_gates(app, seeded):
    async with new_client(app) as doc:
        await login(doc, "doctor.demo@example.com", "doctor-pass-123")
        d = await any_doctor(doc)
        slot = await first_open_slot(doc, d["id"])
        r = await doc.post("/api/v1/appointments", json={"doctor_id": d["id"], "slot_start": slot})
        assert r.status_code == 403  # doctors do not book as patients
        assert (await doc.get("/api/v1/admin/doctors")).status_code == 403
    async with new_client(app) as pat:
        await login(pat, "patient.demo@example.com", "patient-pass-123")
        assert (await pat.get("/api/v1/doctor/appointments")).status_code == 403
        assert (await pat.put("/api/v1/doctor/schedule", json={"items": []})).status_code == 403
        assert (await pat.get("/api/v1/admin/doctors")).status_code == 403


async def test_patient_cannot_touch_another_patients_appointment(app, seeded):
    async with new_client(app) as p1:
        await register(p1, "p1@example.com")
        d = await any_doctor(p1)
        slot = await first_open_slot(p1, d["id"])
        r = await p1.post("/api/v1/appointments", json={"doctor_id": d["id"], "slot_start": slot,
                                                         "notes": "private note"})
        assert r.status_code == 201
        appt_id = r.json()["id"]
    async with new_client(app) as p2:
        await register(p2, "p2@example.com")
        assert (await p2.get("/api/v1/appointments")).json() == []
        r = await p2.patch(f"/api/v1/appointments/{appt_id}", json={"action": "cancel"})
        assert r.status_code == 404


async def test_doctor_sees_only_own_appointments(app, seeded):
    # patient books with the demo doctor's profile and with another doctor
    async with new_client(app) as doc:
        await login(doc, "doctor.demo@example.com", "doctor-pass-123")
        prof = (await doc.get("/api/v1/doctor/profile")).json()
    async with new_client(app) as pat:
        await register(pat, "p3@example.com", name="Patient Three")
        own_slot = await first_open_slot(pat, prof["id"])
        r1 = await pat.post("/api/v1/appointments", json={"doctor_id": prof["id"], "slot_start": own_slot})
        assert r1.status_code == 201
        others = (await pat.get("/api/v1/doctors", params={"page_size": 50})).json()["items"]
        other = next(o for o in others if o["id"] != prof["id"])
        r2 = await pat.post("/api/v1/appointments", json={
            "doctor_id": other["id"], "slot_start": await first_open_slot(pat, other["id"])})
        assert r2.status_code == 201
    async with new_client(app) as doc:
        await login(doc, "doctor.demo@example.com", "doctor-pass-123")
        mine = (await doc.get("/api/v1/doctor/appointments")).json()
        assert [a["id"] for a in mine] == [r1.json()["id"]]
        assert mine[0]["patient_name"] == "Patient Three"
        r = await doc.patch(f"/api/v1/doctor/appointments/{r2.json()['id']}", json={"status": "completed"})
        assert r.status_code == 404
        r = await doc.patch(f"/api/v1/doctor/appointments/{r1.json()['id']}", json={"status": "completed"})
        assert r.status_code == 200 and r.json()["status"] == "completed"
