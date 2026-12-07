"""P5.17: full chat → doctor list → booking → patient and doctor dashboards, in process,
against real PostgreSQL (pgserver) and fakeredis, with the mock LLM path and fake stages."""

from tests.conftest import login
from tests.helpers import new_client


async def test_chat_to_booking_to_dashboards(app, seeded):
    async with new_client(app) as pat:
        await login(pat, "patient.demo@example.com", "patient-pass-123")
        chat = (await pat.post("/api/v1/chat", json={
            "message": "I have had a fever, sore throat and a cough for two days",
            "lat": 28.64, "lng": 77.37})).json()
        assert chat["status"] == "ok" and chat["recommended_doctors"]
        spec = chat["specialty"]
        lst = (await pat.get("/api/v1/doctors", params={"specialty": spec, "lat": 28.64,
                                                         "lng": 77.37})).json()
        assert lst["items"] and lst["items"][0]["specialty"] == spec
        rec = chat["recommended_doctors"][0]
        booked = await pat.post("/api/v1/appointments", json={
            "doctor_id": rec["id"], "slot_start": rec["next_slot"]})
        assert booked.status_code == 201, booked.text
        mine = (await pat.get("/api/v1/appointments")).json()
        assert [a["id"] for a in mine] == [booked.json()["id"]]
        assert mine[0]["status"] == "scheduled"
        doctor_id = rec["id"]

    # the doctor who owns that profile sees the booking; link the demo doctor to it for the test
    async with new_client(app) as admin:
        await login(admin, "admin.demo@example.com", "admin-pass-123")
    from sqlalchemy import text

    async with app.state.engine.begin() as conn:
        uid = (await conn.execute(text(
            "SELECT id FROM users WHERE email='doctor.demo@example.com'"))).scalar()
        await conn.execute(text("UPDATE doctors SET user_id=NULL WHERE user_id=:u"), {"u": uid})
        await conn.execute(text("UPDATE doctors SET user_id=:u WHERE id=:d"), {"u": uid, "d": doctor_id})
    async with new_client(app) as doc:
        await login(doc, "doctor.demo@example.com", "doctor-pass-123")
        dash = (await doc.get("/api/v1/doctor/appointments")).json()
        assert [a["id"] for a in dash] == [booked.json()["id"]]
        assert dash[0]["patient_name"].startswith("Demo Patient")
