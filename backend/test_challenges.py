"""
End-to-end challenge tests using in-memory SQLite + fake S3 client.
Tests: create challenge, list active, get detail, presigned URL, role gating.
"""

import asyncio
import io
import os
import zipfile
from contextlib import asynccontextmanager

# Override env before any app imports
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["MINIO_ENDPOINT"] = "localhost:9000"

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from database import Base, get_db

# ── Fake S3 client ────────────────────────────────────────
# Replaces the real boto3 client in storage.py so tests run without MinIO.

class FakeS3Client:
    """In-memory S3-compatible stub."""

    def __init__(self):
        self.buckets: dict[str, dict[str, bytes]] = {}

    def head_bucket(self, *, Bucket: str):
        if Bucket not in self.buckets:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "404"}}, "HeadBucket")

    def create_bucket(self, *, Bucket: str):
        self.buckets.setdefault(Bucket, {})

    def put_object(self, *, Bucket: str, Key: str, Body, ContentLength: int, ContentType: str):
        self.buckets.setdefault(Bucket, {})
        if hasattr(Body, "read"):
            self.buckets[Bucket][Key] = Body.read()
        else:
            self.buckets[Bucket][Key] = Body

    def generate_presigned_url(self, method: str, Params: dict, ExpiresIn: int):
        bucket = Params["Bucket"]
        key = Params["Key"]
        return f"http://fake-minio:9000/{bucket}/{key}?expires={ExpiresIn}"


fake_s3 = FakeS3Client()

# Patch storage module to use the fake client
import storage
storage.s3 = fake_s3

# Now import the app (after patching storage)
from main import app

# ── Override lifespan to use fake S3 ──────────────────────
@asynccontextmanager
async def test_lifespan(app):
    await storage.ensure_buckets()
    yield

app.router.lifespan_context = test_lifespan

# ── Test DB setup ─────────────────────────────────────────
test_engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
test_session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def override_get_db():
    async with test_session() as session:
        yield session


app.dependency_overrides[get_db] = override_get_db


def make_zip_bytes() -> bytes:
    """Create a minimal in-memory ZIP file for upload."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("train.csv", "id,target\n1,0\n2,1\n3,0\n")
        zf.writestr("test.csv", "id\n4\n5\n6\n")
    return buf.getvalue()


async def run_tests():
    # Create tables
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:

        # ── 1. Register a participant ─────────────────────
        r = await client.post("/auth/register", json={
            "email": "alice@example.com",
            "password": "securepass123",
            "role": "participant",
        })
        assert r.status_code == 201, f"Register failed: {r.text}"
        participant_token = r.json()["access_token"]
        print("✓ Registered participant")

        # ── 2. Register a company user (should NOT be able to create challenges)
        r = await client.post("/auth/register", json={
            "email": "company@example.com",
            "password": "securepass123",
            "role": "company",
        })
        assert r.status_code == 201
        company_token = r.json()["access_token"]
        print("✓ Registered company user")

        # ── 3. Company user tries to create challenge → 403
        zip_bytes = make_zip_bytes()
        r = await client.post(
            "/challenges/",
            data={
                "title": "Forbidden Challenge",
                "description": "Should fail",
                "domain": "tabular",
                "evaluation_metric": "rmse",
                "baseline_score": "0.5",
                "deadline": "2026-06-01T00:00:00+00:00",
            },
            files={"dataset": ("dataset.zip", zip_bytes, "application/zip")},
            headers={"Authorization": f"Bearer {company_token}"},
        )
        assert r.status_code == 403, f"Expected 403, got {r.status_code}: {r.text}"
        print("✓ Company user correctly rejected from creating challenge (403)")

        # ── 4. Participant creates a challenge ────────────
        r = await client.post(
            "/challenges/",
            data={
                "title": "Titanic Survival Prediction",
                "description": "Predict passenger survival on the Titanic.",
                "domain": "tabular",
                "evaluation_metric": "accuracy",
                "baseline_score": "0.78",
                "deadline": "2026-06-01T00:00:00+00:00",
            },
            files={"dataset": ("dataset.zip", zip_bytes, "application/zip")},
            headers={"Authorization": f"Bearer {participant_token}"},
        )
        assert r.status_code == 201, f"Create failed: {r.text}"
        challenge = r.json()
        challenge_id = challenge["id"]
        assert challenge["title"] == "Titanic Survival Prediction"
        assert challenge["status"] == "pending_review"
        assert challenge["domain"] == "tabular"
        assert challenge["evaluation_metric"] == "accuracy"
        assert challenge["baseline_score"] == 0.78
        print(f"✓ Created challenge id={challenge_id}: {challenge['title']}")

        # ── 5. Verify file was uploaded to fake S3 ────────
        s3_key = f"datasets/{challenge_id}/dataset.zip"
        assert "datasets" in fake_s3.buckets
        assert s3_key in fake_s3.buckets["datasets"]
        stored = fake_s3.buckets["datasets"][s3_key]
        assert stored == zip_bytes
        print(f"✓ Dataset uploaded to S3: s3://datasets/{s3_key} ({len(stored)} bytes)")

        # ── 6. List challenges — should be empty (pending_review)
        r = await client.get("/challenges/")
        assert r.status_code == 200
        assert r.json() == [], f"Expected empty list, got {r.json()}"
        print("✓ GET /challenges/ returns [] (no active challenges yet)")

        # ── 7. Manually activate the challenge in DB ──────
        async with test_session() as db:
            from sqlalchemy import update
            from models.challenge import Challenge, ChallengeStatus
            await db.execute(
                update(Challenge)
                .where(Challenge.id == challenge_id)
                .values(status=ChallengeStatus.active)
            )
            await db.commit()
        print("✓ Activated challenge in DB (simulating reviewer approval)")

        # ── 8. List challenges — now returns 1 ────────────
        r = await client.get("/challenges/")
        assert r.status_code == 200
        challenges = r.json()
        assert len(challenges) == 1
        assert challenges[0]["id"] == challenge_id
        assert challenges[0]["status"] == "active"
        print(f"✓ GET /challenges/ returns 1 active challenge")

        # ── 9. Get challenge detail ───────────────────────
        r = await client.get(f"/challenges/{challenge_id}")
        assert r.status_code == 200
        detail = r.json()
        assert detail["title"] == "Titanic Survival Prediction"
        assert detail["description"] == "Predict passenger survival on the Titanic."
        print(f"✓ GET /challenges/{challenge_id} returns full detail")

        # ── 10. Get challenge 999 → 404 ──────────────────
        r = await client.get("/challenges/999")
        assert r.status_code == 404
        print("✓ GET /challenges/999 correctly returns 404")

        # ── 11. Get presigned URL (authenticated) ─────────
        r = await client.get(
            f"/challenges/{challenge_id}/dataset",
            headers={"Authorization": f"Bearer {participant_token}"},
        )
        assert r.status_code == 200
        url_data = r.json()
        assert "url" in url_data
        assert "fake-minio" in url_data["url"]
        assert f"datasets/{challenge_id}/dataset.zip" in url_data["url"]
        assert url_data["expires_in"] == 3600
        print(f"✓ GET /challenges/{challenge_id}/dataset → presigned URL: {url_data['url'][:60]}...")

        # ── 12. Get presigned URL without token → 401 ────
        r = await client.get(f"/challenges/{challenge_id}/dataset")
        assert r.status_code == 401
        print("✓ GET /challenges/{id}/dataset without token → 401")

        # ── 13. Create a second challenge (pending) and confirm list still shows 1
        r = await client.post(
            "/challenges/",
            data={
                "title": "Sentiment Analysis",
                "description": "Classify movie review sentiment.",
                "domain": "nlp",
                "evaluation_metric": "f1",
                "baseline_score": "0.82",
                "deadline": "2026-07-01T00:00:00+00:00",
            },
            files={"dataset": ("dataset.zip", zip_bytes, "application/zip")},
            headers={"Authorization": f"Bearer {participant_token}"},
        )
        assert r.status_code == 201
        assert r.json()["status"] == "pending_review"
        assert r.json()["domain"] == "nlp"
        print("✓ Created second challenge (pending_review, nlp)")

        r = await client.get("/challenges/")
        assert len(r.json()) == 1  # still only the first (active) one
        print("✓ GET /challenges/ still returns only 1 active challenge")

    print("\n══════════════════════════════════════")
    print("  ALL 13 TESTS PASSED")
    print("══════════════════════════════════════")


if __name__ == "__main__":
    asyncio.run(run_tests())
