"""P5.7–P5.9: doctor search, slots, booking, 409 on double booking, cancel/reschedule, schedule."""

import asyncio
from datetime import datetime

from tests.conftest import login, register
from tests.helpers import any_doctor, first_open_slot, new_client


async def test_specialties_and_doctor_list(client, seeded):
    specs = (await client.get("/api/v1/specialties")).json()
    assert len(specs) == 23
    page = (await client.get("/api/v1/doctors", params={"page_size": 50})).json()
    assert page["total"] >= 60 and len(page["items"]) == 50
    p2 = (await client.get("/api/v1/doctors", params={"page_size": 50, "page": 2})).json()
    assert {d["id"] for d in page["items"]}.isdisjoint({d["id"] for d in p2["items"]})


async def test_filters_and_distance(client, seeded):
    r = (await client.get("/api/v1/doctors", params={"specialty": "cardiology"})).json()
    assert r["total"] >= 2 and all(d["specialty"] == "Cardiology" for d in r["items"])
    # near Raj Nagar, Ghaziabad: sorted by distance, radius respected
    r = (await client.get("/api/v1/doctors", params={"lat": 28.6862, "lng": 77.4462, "radius_km": 10,
                                                      "page_size": 50})).json()
    d = [x["distance_km"] for x in r["items"]]
    assert d == sorted(d) and all(v <= 10 for v in d) and r["total"] >= 1
    q = (await client.get("/api/v1/doctors", params={"q": "ghaziabad"})).json()
    assert q["total"] >= 1 and all(x["city"] == "Ghaziabad" for x in q["items"])
    bad = await client.get("/api/v1/doctors", params={"radius_km": 5})
    assert bad.status_code == 422


async def test_slots_are_future_ist_and_aligned(client, seeded):
    d = await any_doctor(client)
    r = (await client.get(f"/api/v1/doctors/{d['id']}/slots")).json()
    assert r["timezone"] == "Asia/Kolkata" and r["slots"]
    for s in r["slots"]:
        assert s.endswith("+05:30")
        assert datetime.fromisoformat(s) > datetime.now().astimezone()


async def test_booking_cancel_reschedule(app, seeded):
    async with new_client(app) as pat:
        await register(pat, "booker@example.com")
        d = await any_doctor(pat)
        s1 = await first_open_slot(pat, d["id"])
        r = await pat.post("/api/v1/appointments", json={"doctor_id": d["id"], "slot_start": s1,
                                                          "notes": "back pain for a week"})
        assert r.status_code == 201
        appt = r.json()
        assert appt["notes"] == "back pain for a week" and appt["status"] == "scheduled"
        # booked slot disappears from the open list
        slots = (await pat.get(f"/api/v1/doctors/{d['id']}/slots")).json()["slots"]
        assert s1 not in slots
        # not a slot in the schedule
        bad = await pat.post("/api/v1/appointments", json={
            "doctor_id": d["id"], "slot_start": s1.replace(":00+05:30", ":07+05:30")})
        assert bad.status_code == 422
        past = await pat.post("/api/v1/appointments", json={
            "doctor_id": d["id"], "slot_start": "2020-01-06T10:00:00+05:30"})
        assert past.status_code == 422
        # reschedule to the next open slot
        s2 = slots[0]
        r = await pat.patch(f"/api/v1/appointments/{appt['id']}", json={"action": "reschedule",
                                                                         "slot_start": s2})
        assert r.status_code == 200 and r.json()["slot_start"].startswith(s2[:16])
        r = await pat.patch(f"/api/v1/appointments/{appt['id']}", json={"action": "cancel"})
        assert r.json()["status"] == "cancelled"
        # a cancelled slot can be booked again (partial index only covers 'scheduled')
        again = await pat.post("/api/v1/appointments", json={"doctor_id": d["id"], "slot_start": s2})
        assert again.status_code == 201
        lst = (await pat.get("/api/v1/appointments", params={"status": "cancelled"})).json()
        assert [a["id"] for a in lst] == [appt["id"]]


async def test_concurrent_double_booking_one_201_one_409(app, seeded):
    async with new_client(app) as a, new_client(app) as b:
        await register(a, "racer1@example.com")
        await register(b, "racer2@example.com")
        d = await any_doctor(a)
        slot = await first_open_slot(a, d["id"])
        body = {"doctor_id": d["id"], "slot_start": slot}
        r1, r2 = await asyncio.gather(a.post("/api/v1/appointments", json=body),
                                      b.post("/api/v1/appointments", json=body))
        assert sorted([r1.status_code, r2.status_code]) == [201, 409]


async def test_unique_index_blocks_double_scheduled_rows(db_engine, seeded):
    """The database itself (not only the API) refuses two scheduled rows for one slot."""
    import uuid

    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    async with db_engine.begin() as conn:
        did = (await conn.execute(text("SELECT id FROM doctors LIMIT 1"))).scalar()
    ins = text("INSERT INTO appointments (id, doctor_id, slot_start, slot_end, status) VALUES "
               "(:id, :d, '2031-01-06 10:00+05:30', '2031-01-06 10:20+05:30', :s)")
    async with db_engine.begin() as conn:
        await conn.execute(ins, {"id": uuid.uuid4(), "d": did, "s": "cancelled"})
        await conn.execute(ins, {"id": uuid.uuid4(), "d": did, "s": "scheduled"})
    with pytest.raises(IntegrityError):
        async with db_engine.begin() as conn:
            await conn.execute(ins, {"id": uuid.uuid4(), "d": did, "s": "scheduled"})


async def test_doctor_schedule_update(app, seeded):
    async with new_client(app) as doc:
        await login(doc, "doctor.demo@example.com", "doctor-pass-123")
        r = await doc.put("/api/v1/doctor/schedule", json={"items": [
            {"weekday": 0, "start_time": "09:00", "end_time": "10:00", "slot_minutes": 30}]})
        assert r.status_code == 200
        prof = r.json()
        assert prof["schedule"] == [{"weekday": 0, "start_time": "09:00:00", "end_time": "10:00:00",
                                     "slot_minutes": 30}]
        slots = (await doc.get(f"/api/v1/doctors/{prof['id']}/slots",
                               params={"to": "2100-01-01T00:00:00+05:30"})).json()["slots"]
        assert slots and all(datetime.fromisoformat(s).weekday() == 0 for s in slots)
        assert all(datetime.fromisoformat(s).strftime("%H:%M") in ("09:00", "09:30") for s in slots)
        overlap = await doc.put("/api/v1/doctor/schedule", json={"items": [
            {"weekday": 1, "start_time": "09:00", "end_time": "11:00"},
            {"weekday": 1, "start_time": "10:00", "end_time": "12:00"}]})
        assert overlap.status_code == 422
