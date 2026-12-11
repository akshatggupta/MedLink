"""P5.15: export, delete (anonymise past appointments), field encryption at rest."""

from sqlalchemy import text

from tests.conftest import register
from tests.helpers import any_doctor, first_open_slot, new_client


async def test_export_and_delete(app, db_engine, seeded):
    async with new_client(app) as pat:
        me = await register(pat, "leaver@example.com", name="Leaving Patient")
        r = await pat.patch("/api/v1/me", json={"phone": "+91 98100 12345"})
        assert r.json()["phone"] == "+91 98100 12345"
        d = await any_doctor(pat)
        slot = await first_open_slot(pat, d["id"])
        appt = (await pat.post("/api/v1/appointments", json={
            "doctor_id": d["id"], "slot_start": slot, "notes": "knee pain note"})).json()

        # at rest the phone and the notes are ciphertext
        async with db_engine.connect() as conn:
            phone = (await conn.execute(text("SELECT phone_enc FROM users WHERE id=:i"),
                                        {"i": me["id"]})).scalar()
            notes = (await conn.execute(text("SELECT notes_enc FROM appointments WHERE id=:i"),
                                        {"i": appt["id"]})).scalar()
        assert b"98100" not in bytes(phone) and b"knee" not in bytes(notes)

        exp = (await pat.get("/api/v1/me/export")).json()
        assert exp["user"]["email"] == "leaver@example.com"
        assert exp["user"]["phone"] == "+91 98100 12345"
        assert exp["appointments"][0]["notes"] == "knee pain note"
        assert "not stored" in exp["chat_messages"]

        assert (await pat.delete("/api/v1/me")).status_code == 200
        assert (await pat.get("/api/v1/me")).status_code == 401

    async with db_engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM users WHERE email='leaver@example.com'"))).scalar() == 0
        row = (await conn.execute(text("SELECT patient_id, notes_enc, status FROM appointments WHERE id=:i"),
                                  {"i": appt["id"]})).one()
    assert row.patient_id is None and row.notes_enc is None
    assert row.status == "cancelled"  # it was in the future
