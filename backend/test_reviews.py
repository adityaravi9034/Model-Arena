"""
End-to-end reviewer tests using in-memory SQLite + fake S3 client.

Tests:
 1. Participant cannot access reviewer queue (403)
 2. Reviewer sees pending challenges
 3. Approve flow — status→active, approved_at set, reviewer_id recorded
 4. Reject flow — status→closed, reviewer_note saved, reviewer_id recorded
 5. Self-review blocked (403)
 6. Double-review blocked (409) — already active
 7. Double-review blocked (409) — already closed
 8. Admin can also review
 9. Reviewer queue is empty after all challenges reviewed
"""

import asyncio
import io
import os
import zipfile
from contextlib import asynccontextmanager

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["MINIO_ENDPOINT"] = "localhost:9000"

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from database import Base, get_db


# ── Fake S3 ───────────────────────────────────────────────
class FakeS3Client:
    def __init__(self):
        self.buckets: dict[str, dict[str, bytes]] = {}

    def head_bucket(self, *, Bucket):
        if Bucket not in self.buckets:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "404"}}, "HeadBucket")

    def create_bucket(self, *, Bucket):
        self.buckets.setdefault(Bucket, {})

    def put_object(self, *, Bucket, Key, Body, ContentLength, ContentType):
        self.buckets.setdefault(Bucket, {})
        self.buckets[Bucket][Key] = Body.read() if hasattr(Body, "read") else Body

    def generate_presigned_url(self, method, Params, ExpiresIn):
        return f"http://fake-minio:9000/{Params['Bucket']}/{Params['Key']}?expires={ExpiresIn}"


fake_s3 = FakeS3Client()

import storage
storage.s3 = fake_s3

from main import app


@asynccontextmanager
async def test_lifespan(app):
    await storage.ensure_buckets()
    yield

app.router.lifespan_context = test_lifespan

# ── Test DB ───────────────────────────────────────────────
test_engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
test_session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def override_get_db():
    async with test_session() as session:
        yield session

app.dependency_overrides[get_db] = override_get_db


def make_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("train.csv", "id,target\n1,0\n2,1\n")
    return buf.getvalue()


async def register(client: AsyncClient, email: str, role: str) -> str:
    """Helper — register a user and return their token."""
    r = await client.post("/auth/register", json={
        "email": email,
        "password": "securepass123",
        "role": role,
    })
    assert r.status_code == 201, f"Register {email} failed: {r.text}"
    return r.json()["access_token"]


async def create_challenge(client: AsyncClient, token: str, title: str) -> dict:
    """Helper — create a pending challenge and return its JSON."""
    r = await client.post(
        "/challenges/",
        data={
            "title": title,
            "description": f"Description for {title}",
            "domain": "tabular",
            "evaluation_metric": "rmse",
            "baseline_score": "0.5",
            "deadline": "2026-06-01T00:00:00+00:00",
        },
        files={"dataset": ("dataset.zip", make_zip_bytes(), "application/zip")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201, f"Create challenge failed: {r.text}"
    return r.json()


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def run_tests():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:

        # Register users
        participant_token = await register(c, "participant@test.com", "participant")
        reviewer_token = await register(c, "reviewer@test.com", "reviewer")
        admin_token = await register(c, "admin@test.com", "admin")
        print("✓ Registered 3 users (participant, reviewer, admin)")

        # Create challenges — participant creates A and B, admin creates C
        ch1 = await create_challenge(c, participant_token, "Challenge A")
        ch2 = await create_challenge(c, participant_token, "Challenge B")
        # Admin creates challenge C (for self-review test — admin can create + review)
        ch3 = await create_challenge(c, admin_token, "Challenge C (admin's own)")
        print(f"✓ Created 3 pending challenges: ids {ch1['id']}, {ch2['id']}, {ch3['id']}")

        # ── 1. Participant cannot access reviewer queue ───
        r = await c.get("/reviewer/challenges", headers=auth(participant_token))
        assert r.status_code == 403
        print("✓ Test 1: Participant gets 403 on GET /reviewer/challenges")

        # ── 2. Reviewer sees all 3 pending challenges ────
        r = await c.get("/reviewer/challenges", headers=auth(reviewer_token))
        assert r.status_code == 200
        pending = r.json()
        assert len(pending) == 3
        # Oldest first
        assert pending[0]["id"] == ch1["id"]
        assert pending[1]["id"] == ch2["id"]
        assert pending[2]["id"] == ch3["id"]
        print(f"✓ Test 2: Reviewer sees 3 pending challenges, oldest first")

        # ── 3. Approve challenge A ────────────────────────
        r = await c.patch(
            f"/reviewer/challenges/{ch1['id']}",
            json={"action": "approve", "reviewer_note": "Looks great!"},
            headers=auth(reviewer_token),
        )
        assert r.status_code == 200, f"Approve failed: {r.text}"
        approved = r.json()
        assert approved["status"] == "active"
        assert approved["approved_at"] is not None
        assert approved["reviewer_note"] == "Looks great!"
        assert approved["reviewer_id"] is not None
        reviewer_user_id = approved["reviewer_id"]
        print(f"✓ Test 3: Approved challenge A → status=active, approved_at set, reviewer_id={reviewer_user_id}")

        # ── 4. Reject challenge B ─────────────────────────
        r = await c.patch(
            f"/reviewer/challenges/{ch2['id']}",
            json={"action": "reject", "reviewer_note": "Dataset too small."},
            headers=auth(reviewer_token),
        )
        assert r.status_code == 200, f"Reject failed: {r.text}"
        rejected = r.json()
        assert rejected["status"] == "closed"
        assert rejected["approved_at"] is None
        assert rejected["reviewer_note"] == "Dataset too small."
        assert rejected["reviewer_id"] == reviewer_user_id
        print(f"✓ Test 4: Rejected challenge B → status=closed, note saved, reviewer_id={reviewer_user_id}")

        # ── 5. Self-review blocked ────────────────────────
        # Admin created ch3, so admin cannot review it
        r = await c.patch(
            f"/reviewer/challenges/{ch3['id']}",
            json={"action": "approve"},
            headers=auth(admin_token),
        )
        assert r.status_code == 403, f"Expected 403, got {r.status_code}: {r.text}"
        assert "own challenge" in r.json()["detail"].lower()
        print("✓ Test 5: Self-review blocked (admin cannot approve own challenge)")

        # ── 6. Double-review blocked — already active ─────
        r = await c.patch(
            f"/reviewer/challenges/{ch1['id']}",
            json={"action": "reject"},
            headers=auth(reviewer_token),
        )
        assert r.status_code == 409, f"Expected 409, got {r.status_code}: {r.text}"
        assert "already" in r.json()["detail"].lower()
        print("✓ Test 6: Double-review blocked on active challenge (409)")

        # ── 7. Double-review blocked — already closed ─────
        r = await c.patch(
            f"/reviewer/challenges/{ch2['id']}",
            json={"action": "approve"},
            headers=auth(reviewer_token),
        )
        assert r.status_code == 409, f"Expected 409, got {r.status_code}: {r.text}"
        assert "already" in r.json()["detail"].lower()
        print("✓ Test 7: Double-review blocked on closed challenge (409)")

        # ── 8. A different reviewer (not the creator) can review ch3
        r = await c.patch(
            f"/reviewer/challenges/{ch3['id']}",
            json={"action": "approve", "reviewer_note": "Reviewer approved"},
            headers=auth(reviewer_token),
        )
        assert r.status_code == 200
        reviewer_approved = r.json()
        assert reviewer_approved["status"] == "active"
        assert reviewer_approved["reviewer_note"] == "Reviewer approved"
        print(f"✓ Test 8: Reviewer (not creator) approved challenge C → status=active")

        # ── 9. Queue is now empty ─────────────────────────
        r = await c.get("/reviewer/challenges", headers=auth(reviewer_token))
        assert r.status_code == 200
        assert r.json() == []
        print("✓ Test 9: Reviewer queue is now empty")

        # ── Verify public /challenges shows only active ───
        r = await c.get("/challenges/")
        active = r.json()
        assert len(active) == 2  # ch1 + ch3 approved; ch2 rejected
        active_ids = {ch["id"] for ch in active}
        assert ch1["id"] in active_ids
        assert ch3["id"] in active_ids
        assert ch2["id"] not in active_ids
        print("✓ Bonus: GET /challenges/ correctly shows 2 active, excludes rejected")

    print("\n══════════════════════════════════════")
    print("  ALL 9 TESTS PASSED (+1 bonus)")
    print("══════════════════════════════════════")


if __name__ == "__main__":
    asyncio.run(run_tests())
