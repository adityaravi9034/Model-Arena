"""
End-to-end auth test using an in-memory SQLite database.
Tests: register → login → /me (protected) → /admin-only (role-gated).
"""

import asyncio
import sys

# Override DATABASE_URL before any app imports
import os
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from database import Base, get_db
from main import app

# ── Test DB setup ─────────────────────────────────────────
test_engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
test_session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def override_get_db():
    async with test_session() as session:
        yield session


app.dependency_overrides[get_db] = override_get_db


async def run_tests():
    # Create tables
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:

        # ── 1. Health check ───────────────────────────────
        r = await client.get("/")
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}
        print("✓ GET / health check passed")

        # ── 2. Register a participant ─────────────────────
        r = await client.post("/auth/register", json={
            "email": "alice@example.com",
            "password": "securepass123",
        })
        assert r.status_code == 201, f"Register failed: {r.text}"
        data = r.json()
        assert "access_token" in data
        participant_token = data["access_token"]
        print(f"✓ POST /auth/register → got token: {participant_token[:20]}...")

        # ── 3. Duplicate registration → 409 ──────────────
        r = await client.post("/auth/register", json={
            "email": "alice@example.com",
            "password": "securepass123",
        })
        assert r.status_code == 409
        print("✓ Duplicate registration correctly returns 409")

        # ── 4. Login ──────────────────────────────────────
        r = await client.post("/auth/login", json={
            "email": "alice@example.com",
            "password": "securepass123",
        })
        assert r.status_code == 200
        login_token = r.json()["access_token"]
        print(f"✓ POST /auth/login → got token: {login_token[:20]}...")

        # ── 5. Wrong password → 401 ──────────────────────
        r = await client.post("/auth/login", json={
            "email": "alice@example.com",
            "password": "wrongpassword",
        })
        assert r.status_code == 401
        print("✓ Wrong password correctly returns 401")

        # ── 6. GET /me (protected) ────────────────────────
        r = await client.get("/me", headers={"Authorization": f"Bearer {login_token}"})
        assert r.status_code == 200
        user_data = r.json()
        assert user_data["email"] == "alice@example.com"
        assert user_data["role"] == "participant"
        assert "id" in user_data
        assert "created_at" in user_data
        print(f"✓ GET /me → {user_data}")

        # ── 7. GET /me without token → 401 ───────────────
        r = await client.get("/me")
        assert r.status_code == 401
        print("✓ GET /me without token correctly returns 401")

        # ── 8. GET /admin-only as participant → 403 ──────
        r = await client.get("/admin-only", headers={"Authorization": f"Bearer {login_token}"})
        assert r.status_code == 403
        print("✓ GET /admin-only as participant correctly returns 403")

        # ── 9. Register an admin and access admin route ──
        r = await client.post("/auth/register", json={
            "email": "admin@example.com",
            "password": "adminpass123",
            "role": "admin",
        })
        assert r.status_code == 201
        admin_token = r.json()["access_token"]

        r = await client.get("/admin-only", headers={"Authorization": f"Bearer {admin_token}"})
        assert r.status_code == 200
        assert "Hello admin" in r.json()["message"]
        print(f"✓ GET /admin-only as admin → {r.json()}")

    print("\n══════════════════════════════════════")
    print("  ALL 9 TESTS PASSED")
    print("══════════════════════════════════════")


if __name__ == "__main__":
    asyncio.run(run_tests())
