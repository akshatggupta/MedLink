"""P5.5: register (consent), login, refresh rotation, logout, rate limit, cookie flags."""

from tests.conftest import login, register
from tests.helpers import new_client


async def test_register_requires_consent(client, seeded):
    r = await client.post("/api/v1/auth/register", json={
        "email": "a@example.com", "password": "longenough1", "name": "A", "role": "patient",
        "consent": False})
    assert r.status_code == 422
    r = await client.post("/api/v1/auth/register", json={
        "email": "a@example.com", "password": "longenough1", "name": "A", "role": "patient"})
    assert r.status_code == 422


async def test_register_sets_cookies_and_consent(client, seeded):
    r = await client.post("/api/v1/auth/register", json={
        "email": "New.User@Example.com", "password": "longenough1", "name": "New", "role": "patient",
        "consent": True})
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "new.user@example.com"
    assert body["consent_at"] and body["consent_version"]
    cookies = r.headers.get_list("set-cookie")
    access = next(c for c in cookies if c.startswith("medlink_access="))
    refresh = next(c for c in cookies if c.startswith("medlink_refresh="))
    for c in (access, refresh):
        low = c.lower()
        assert "httponly" in low and "samesite=lax" in low
        assert "secure" not in low  # localhost
    assert "max-age=900" in access.lower()
    assert "max-age=604800" in refresh.lower() and "path=/api/v1/auth" in refresh.lower()
    me = await client.get("/api/v1/me")
    assert me.status_code == 200 and me.json()["role"] == "patient"
    dup = await client.post("/api/v1/auth/register", json={
        "email": "new.user@example.com", "password": "longenough1", "name": "N", "consent": True})
    assert dup.status_code == 409


async def test_register_cannot_create_admin(client, seeded):
    r = await client.post("/api/v1/auth/register", json={
        "email": "x@example.com", "password": "longenough1", "name": "X", "role": "admin", "consent": True})
    assert r.status_code == 422


async def test_login_refresh_logout(app, seeded):
    async with new_client(app) as c:
        await login(c, "patient.demo@example.com", "patient-pass-123")
        assert (await c.get("/api/v1/me")).status_code == 200
        old_refresh = c.cookies.get("medlink_refresh")
        r = await c.post("/api/v1/auth/refresh")
        assert r.status_code == 200
        # rotated: the old refresh token is now revoked
        async with new_client(app) as c2:
            c2.cookies.set("medlink_refresh", old_refresh, path="/api/v1/auth")
            assert (await c2.post("/api/v1/auth/refresh")).status_code == 401
        assert (await c.post("/api/v1/auth/logout")).status_code == 200
        assert (await c.get("/api/v1/me")).status_code == 401


async def test_wrong_password_and_rate_limit(client, seeded):
    for _ in range(5):
        r = await client.post("/api/v1/auth/login", json={
            "email": "patient.demo@example.com", "password": "nope"})
        assert r.status_code == 401
    r = await client.post("/api/v1/auth/login", json={
        "email": "patient.demo@example.com", "password": "patient-pass-123"})
    assert r.status_code == 429 and "retry-after" in r.headers


async def test_self_registered_doctor_is_hidden_until_verified(app, seeded):
    async with new_client(app) as doc:
        body = await register(doc, "newdoc@example.com", role="doctor", name="Dr. New (fictitious)")
        assert body["doctor_id"]
        did = body["doctor_id"]
        assert (await doc.get(f"/api/v1/doctors/{did}")).status_code == 404
    async with new_client(app) as admin:
        await login(admin, "admin.demo@example.com", "admin-pass-123")
        r = await admin.patch(f"/api/v1/admin/doctors/{did}", json={"verified": True})
        assert r.status_code == 200
    async with new_client(app) as anon:
        assert (await anon.get(f"/api/v1/doctors/{did}")).status_code == 200
