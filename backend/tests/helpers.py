"""Small helpers for API tests (separate cookie jars per user)."""

from __future__ import annotations

import contextlib

import httpx


@contextlib.asynccontextmanager
async def new_client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as c:
        yield c


async def first_open_slot(client, doctor_id: str) -> str:
    r = await client.get(f"/api/v1/doctors/{doctor_id}/slots")
    assert r.status_code == 200, r.text
    slots = r.json()["slots"]
    if not slots:
        r = await client.get(f"/api/v1/doctors/{doctor_id}/slots",
                             params={"to": "2100-01-01T00:00:00+05:30"})
        slots = r.json()["slots"]
    assert slots, "doctor has no open slots"
    return slots[0]


async def any_doctor(client, specialty: str | None = None) -> dict:
    params = {"specialty": specialty} if specialty else {}
    r = await client.get("/api/v1/doctors", params=params)
    assert r.status_code == 200, r.text
    return r.json()["items"][0]
