"""
End-to-end submission tests using in-memory SQLite + fake S3.

Tests:
 1. Successful upload — both files saved to S3, status=pending_review
 2. Wrong solution filename rejected (400)
 3. Wrong csv filename rejected (400)
 4. CSV missing required columns rejected (400)
 5. Challenge not active → rejected (400)
 6. Challenge not found → 404
 7. Duplicate submission → 409
 8. Participant cannot see another's submission (403)
 9. Reviewer/admin can see any submission
10. Non-participant role blocked from submitting (403)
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


# ── Helpers ───────────────────────────────────────────────
def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def make_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("train.csv", "id,target\n1,0\n2,1\n")
    return buf.getvalue()


GOOD_SOLUTION = b"import pandas as pd\ndf = pd.read_csv('/workspace/test.csv')\ndf['prediction'] = 0\ndf.to_csv('/workspace/output.csv', index=False)\n"
GOOD_CSV = b"id,prediction\n1,0\n2,1\n3,0\n"
BAD_CSV_COLUMNS = b"idx,pred\n1,0\n2,1\n"


async def register(client: AsyncClient, email: str, role: str) -> str:
    r = await client.post("/auth/register", json={
        "email": email,
        "password": "securepass123",
        "role": role,
    })
    assert r.status_code == 201, f"Register {email} failed: {r.text}"
    return r.json()["access_token"]


async def create_and_activate_challenge(client, participant_token, reviewer_token, title) -> int:
    """Create a challenge as participant, approve as reviewer, return challenge id."""
    r = await client.post(
        "/challenges/",
        data={
            "title": title,
            "description": f"Desc for {title}",
            "domain": "tabular",
            "evaluation_metric": "rmse",
            "baseline_score": "0.5",
            "deadline": "2026-06-01T00:00:00+00:00",
        },
        files={"dataset": ("dataset.zip", make_zip_bytes(), "application/zip")},
        headers=auth(participant_token),
    )
    assert r.status_code == 201
    cid = r.json()["id"]

    # Approve it
    r = await client.patch(
        f"/reviewer/challenges/{cid}",
        json={"action": "approve"},
        headers=auth(reviewer_token),
    )
    assert r.status_code == 200
    assert r.json()["status"] == "active"
    return cid


async def run_tests():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:

        # Setup: register users
        p1_token = await register(c, "participant1@test.com", "participant")
        p2_token = await register(c, "participant2@test.com", "participant")
        reviewer_token = await register(c, "reviewer@test.com", "reviewer")
        admin_token = await register(c, "admin@test.com", "admin")
        print("✓ Setup: registered 4 users")

        # Setup: create and activate a challenge
        active_cid = await create_and_activate_challenge(c, p1_token, reviewer_token, "Active Challenge")
        print(f"✓ Setup: challenge {active_cid} is active")

        # Also create a pending (not active) challenge
        r = await c.post(
            "/challenges/",
            data={
                "title": "Pending Challenge",
                "description": "Not yet approved",
                "domain": "nlp",
                "evaluation_metric": "f1",
                "baseline_score": "0.7",
                "deadline": "2026-07-01T00:00:00+00:00",
            },
            files={"dataset": ("dataset.zip", make_zip_bytes(), "application/zip")},
            headers=auth(p1_token),
        )
        assert r.status_code == 201
        pending_cid = r.json()["id"]
        print(f"✓ Setup: challenge {pending_cid} is pending_review")

        # ── 1. Successful upload ──────────────────────────
        r = await c.post(
            "/submissions/",
            data={"challenge_id": str(active_cid)},
            files=[
                ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
                ("submission_csv", ("submission.csv", GOOD_CSV, "text/csv")),
            ],
            headers=auth(p2_token),
        )
        assert r.status_code == 201, f"Submit failed: {r.text}"
        sub = r.json()
        sub_id = sub["id"]
        assert sub["status"] == "pending_review"
        assert sub["challenge_id"] == active_cid
        assert sub["score"] is None

        # Verify files in fake S3
        sol_key = f"{active_cid}/{sub_id}/solution.py"
        csv_key = f"{active_cid}/{sub_id}/submission.csv"
        assert sol_key in fake_s3.buckets["submissions"]
        assert csv_key in fake_s3.buckets["submissions"]
        assert fake_s3.buckets["submissions"][sol_key] == GOOD_SOLUTION
        assert fake_s3.buckets["submissions"][csv_key] == GOOD_CSV
        print(f"✓ Test 1: Successful upload → sub_id={sub_id}, both files in S3, status=pending_review")

        # ── 2. Wrong solution filename ────────────────────
        r = await c.post(
            "/submissions/",
            data={"challenge_id": str(active_cid)},
            files=[
                ("solution", ("model.py", GOOD_SOLUTION, "text/x-python")),
                ("submission_csv", ("submission.csv", GOOD_CSV, "text/csv")),
            ],
            headers=auth(p1_token),
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
        assert "solution.py" in r.json()["detail"]
        print("✓ Test 2: Wrong solution filename → 400")

        # ── 3. Wrong csv filename ─────────────────────────
        r = await c.post(
            "/submissions/",
            data={"challenge_id": str(active_cid)},
            files=[
                ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
                ("submission_csv", ("predictions.csv", GOOD_CSV, "text/csv")),
            ],
            headers=auth(p1_token),
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
        assert "submission.csv" in r.json()["detail"]
        print("✓ Test 3: Wrong csv filename → 400")

        # ── 4. CSV missing required columns ───────────────
        r = await c.post(
            "/submissions/",
            data={"challenge_id": str(active_cid)},
            files=[
                ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
                ("submission_csv", ("submission.csv", BAD_CSV_COLUMNS, "text/csv")),
            ],
            headers=auth(p1_token),
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
        assert "id" in r.json()["detail"].lower() and "prediction" in r.json()["detail"].lower()
        print("✓ Test 4: CSV missing 'id' and 'prediction' columns → 400")

        # ── 5. Challenge not active → 400 ────────────────
        r = await c.post(
            "/submissions/",
            data={"challenge_id": str(pending_cid)},
            files=[
                ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
                ("submission_csv", ("submission.csv", GOOD_CSV, "text/csv")),
            ],
            headers=auth(p1_token),
        )
        assert r.status_code == 400, f"Expected 400, got {r.status_code}: {r.text}"
        assert "not active" in r.json()["detail"].lower()
        print("✓ Test 5: Submitting to non-active challenge → 400")

        # ── 6. Challenge not found → 404 ─────────────────
        r = await c.post(
            "/submissions/",
            data={"challenge_id": "999"},
            files=[
                ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
                ("submission_csv", ("submission.csv", GOOD_CSV, "text/csv")),
            ],
            headers=auth(p1_token),
        )
        assert r.status_code == 404
        print("✓ Test 6: Non-existent challenge → 404")

        # ── 7. Duplicate submission → 409 ─────────────────
        r = await c.post(
            "/submissions/",
            data={"challenge_id": str(active_cid)},
            files=[
                ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
                ("submission_csv", ("submission.csv", GOOD_CSV, "text/csv")),
            ],
            headers=auth(p2_token),
        )
        assert r.status_code == 409, f"Expected 409, got {r.status_code}: {r.text}"
        assert "already submitted" in r.json()["detail"].lower()
        print("✓ Test 7: Duplicate submission → 409")

        # ── 8. Participant cannot see another's submission ─
        # p1 tries to view p2's submission
        r = await c.get(f"/submissions/{sub_id}", headers=auth(p1_token))
        assert r.status_code == 403, f"Expected 403, got {r.status_code}: {r.text}"
        assert "own submissions" in r.json()["detail"].lower()
        print("✓ Test 8: Participant cannot see another's submission → 403")

        # ── 9. Reviewer can see any submission ────────────
        r = await c.get(f"/submissions/{sub_id}", headers=auth(reviewer_token))
        assert r.status_code == 200
        assert r.json()["id"] == sub_id
        print("✓ Test 9: Reviewer can view any submission")

        # Admin too
        r = await c.get(f"/submissions/{sub_id}", headers=auth(admin_token))
        assert r.status_code == 200
        print("✓ Test 9b: Admin can view any submission")

        # ── 10. Non-participant role cannot submit ────────
        r = await c.post(
            "/submissions/",
            data={"challenge_id": str(active_cid)},
            files=[
                ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
                ("submission_csv", ("submission.csv", GOOD_CSV, "text/csv")),
            ],
            headers=auth(reviewer_token),
        )
        assert r.status_code == 403
        print("✓ Test 10: Reviewer role blocked from submitting → 403")

        # ── 11. Owner can view own submission ─────────────
        r = await c.get(f"/submissions/{sub_id}", headers=auth(p2_token))
        assert r.status_code == 200
        assert r.json()["id"] == sub_id
        print("✓ Test 11: Submission owner can view their own")

    print("\n══════════════════════════════════════")
    print("  ALL 11 TESTS PASSED")
    print("══════════════════════════════════════")


if __name__ == "__main__":
    asyncio.run(run_tests())
