"""
End-to-end submission review tests using in-memory SQLite + fake S3.

Tests:
 1. Participant blocked from reviewer submission routes (403)
 2. Reviewer sees pending submissions (oldest first, with challenge title + email)
 3. Approve moves status to 'grading'
 4. Reject saves note and sets status to 'rejected'
 5. Self-review blocked (403) — reviewer cannot review own submission
 6. Double-review blocked (409) — already grading
 7. Double-review blocked (409) — already rejected
 8. Download solution presigned URL works
 9. Download csv presigned URL works
10. Queue is empty after all submissions reviewed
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

# Patch grade_submission.delay so the approval route doesn't hit Redis
import sandbox.runner as _runner_mod
_runner_mod.grade_submission.delay = lambda submission_id: None


@asynccontextmanager
async def test_lifespan(app):
    await storage.ensure_buckets()
    yield

app.router.lifespan_context = test_lifespan

test_engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
test_session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def override_get_db():
    async with test_session() as session:
        yield session

app.dependency_overrides[get_db] = override_get_db


# ── Helpers ───────────────────────────────────────────────
def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def make_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("train.csv", "id,target\n1,0\n2,1\n")
    return buf.getvalue()


GOOD_SOLUTION = b"import pandas as pd\ndf = pd.read_csv('/workspace/test.csv')\ndf['prediction'] = 0\ndf.to_csv('/workspace/output.csv', index=False)\n"
GOOD_CSV = b"id,prediction\n1,0\n2,1\n3,0\n"


async def register(c, email, role):
    r = await c.post("/auth/register", json={"email": email, "password": "securepass123", "role": role})
    assert r.status_code == 201, f"Register {email} failed: {r.text}"
    return r.json()["access_token"]


async def create_active_challenge(c, p_token, rev_token, title) -> int:
    r = await c.post(
        "/challenges/",
        data={"title": title, "description": f"Desc {title}", "domain": "tabular",
              "evaluation_metric": "rmse", "baseline_score": "0.5",
              "deadline": "2026-06-01T00:00:00+00:00"},
        files={"dataset": ("dataset.zip", make_zip(), "application/zip")},
        headers=auth(p_token),
    )
    assert r.status_code == 201
    cid = r.json()["id"]
    r = await c.patch(f"/reviewer/challenges/{cid}", json={"action": "approve"}, headers=auth(rev_token))
    assert r.status_code == 200
    return cid


async def submit(c, token, challenge_id) -> dict:
    r = await c.post(
        "/submissions/",
        data={"challenge_id": str(challenge_id)},
        files=[
            ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
            ("submission_csv", ("submission.csv", GOOD_CSV, "text/csv")),
        ],
        headers=auth(token),
    )
    assert r.status_code == 201, f"Submit failed: {r.text}"
    return r.json()


async def run_tests():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:

        # Setup users
        p1_token = await register(c, "p1@test.com", "participant")
        p2_token = await register(c, "p2@test.com", "participant")
        rev_token = await register(c, "rev@test.com", "reviewer")
        admin_token = await register(c, "admin@test.com", "admin")
        print("✓ Setup: 4 users registered")

        # Setup: create 2 active challenges (created by p1, approved by rev)
        cid1 = await create_active_challenge(c, p1_token, rev_token, "Challenge Alpha")
        cid2 = await create_active_challenge(c, p1_token, rev_token, "Challenge Beta")
        print(f"✓ Setup: 2 active challenges ({cid1}, {cid2})")

        # Submit: p2 submits to challenge 1 and 2
        sub1 = await submit(c, p2_token, cid1)
        sub2 = await submit(c, p2_token, cid2)
        # p1 also submits to challenge 2 (for self-review test — p1 is a participant,
        # but we'll need a participant who is also a reviewer for the self-review test)
        sub3_p1 = await submit(c, p1_token, cid2)
        print(f"✓ Setup: 3 submissions created (ids {sub1['id']}, {sub2['id']}, {sub3_p1['id']})")

        # For the self-review test, we need a user who is both a submitter and a reviewer.
        # Since roles are fixed, we'll use the admin: admin creates a submission to cid1.
        # Actually, only participants can submit. So for self-review we need a different approach.
        # The self-review guard prevents a reviewer from reviewing a submission where
        # submission.user_id == reviewer.id. Since reviewers can't submit, we'll
        # manually insert a submission attributed to the reviewer user in the DB.
        async with test_session() as db:
            from models.submission import Submission, SubmissionStatus
            fake_sub = Submission(
                challenge_id=cid1,
                user_id=3,  # rev@test.com is user id 3
                solution_file_s3_key=f"{cid1}/999/solution.py",
                csv_file_s3_key=f"{cid1}/999/submission.csv",
                status=SubmissionStatus.pending_review,
            )
            db.add(fake_sub)
            await db.commit()
            await db.refresh(fake_sub)
            rev_own_sub_id = fake_sub.id
        print(f"✓ Setup: inserted fake submission id={rev_own_sub_id} attributed to reviewer")

        # ── 1. Participant blocked from reviewer routes ───
        r = await c.get("/reviewer/submissions", headers=auth(p1_token))
        assert r.status_code == 403
        print("✓ Test 1: Participant blocked from GET /reviewer/submissions (403)")

        r = await c.patch(
            f"/reviewer/submissions/{sub1['id']}",
            json={"action": "approve"},
            headers=auth(p1_token),
        )
        assert r.status_code == 403
        print("✓ Test 1b: Participant blocked from PATCH /reviewer/submissions (403)")

        r = await c.get(f"/reviewer/submissions/{sub1['id']}/download/solution", headers=auth(p1_token))
        assert r.status_code == 403
        print("✓ Test 1c: Participant blocked from download routes (403)")

        # ── 2. Reviewer sees pending submissions ──────────
        r = await c.get("/reviewer/submissions", headers=auth(rev_token))
        assert r.status_code == 200
        queue = r.json()
        assert len(queue) == 4  # sub1, sub2, sub3_p1, rev_own_sub
        # Check oldest first ordering
        ids_in_order = [item["id"] for item in queue]
        assert ids_in_order == sorted(ids_in_order), f"Not oldest first: {ids_in_order}"
        # Check rich fields are present
        first = queue[0]
        assert "challenge_title" in first
        assert first["challenge_title"] == "Challenge Alpha"
        assert "submitter_email" in first
        assert first["submitter_email"] == "p2@test.com"
        assert "solution_file_s3_key" in first
        assert "csv_file_s3_key" in first
        print(f"✓ Test 2: Reviewer sees {len(queue)} pending submissions, oldest first, with rich fields")

        # ── 3. Approve sub1 → status becomes 'grading' ───
        r = await c.patch(
            f"/reviewer/submissions/{sub1['id']}",
            json={"action": "approve", "reviewer_note": "Code looks clean"},
            headers=auth(rev_token),
        )
        assert r.status_code == 200, f"Approve failed: {r.text}"
        approved = r.json()
        assert approved["status"] == "grading"
        assert approved["reviewer_note"] == "Code looks clean"
        print(f"✓ Test 3: Approved sub {sub1['id']} → status=grading, note saved")

        # ── 4. Reject sub2 → status becomes 'rejected' ───
        r = await c.patch(
            f"/reviewer/submissions/{sub2['id']}",
            json={"action": "reject", "reviewer_note": "Hardcoded predictions"},
            headers=auth(rev_token),
        )
        assert r.status_code == 200
        rejected = r.json()
        assert rejected["status"] == "rejected"
        assert rejected["reviewer_note"] == "Hardcoded predictions"
        print(f"✓ Test 4: Rejected sub {sub2['id']} → status=rejected, note='Hardcoded predictions'")

        # ── 5. Self-review blocked ────────────────────────
        r = await c.patch(
            f"/reviewer/submissions/{rev_own_sub_id}",
            json={"action": "approve"},
            headers=auth(rev_token),
        )
        assert r.status_code == 403, f"Expected 403, got {r.status_code}: {r.text}"
        assert "own submission" in r.json()["detail"].lower()
        print(f"✓ Test 5: Self-review blocked — reviewer cannot approve own submission (403)")

        # ── 6. Double-review blocked — already grading ────
        r = await c.patch(
            f"/reviewer/submissions/{sub1['id']}",
            json={"action": "reject"},
            headers=auth(rev_token),
        )
        assert r.status_code == 409, f"Expected 409, got {r.status_code}: {r.text}"
        assert "already" in r.json()["detail"].lower()
        print(f"✓ Test 6: Double-review blocked on grading submission (409)")

        # ── 7. Double-review blocked — already rejected ───
        r = await c.patch(
            f"/reviewer/submissions/{sub2['id']}",
            json={"action": "approve"},
            headers=auth(rev_token),
        )
        assert r.status_code == 409, f"Expected 409, got {r.status_code}: {r.text}"
        assert "already" in r.json()["detail"].lower()
        print(f"✓ Test 7: Double-review blocked on rejected submission (409)")

        # ── 8. Download solution presigned URL ────────────
        r = await c.get(
            f"/reviewer/submissions/{sub1['id']}/download/solution",
            headers=auth(rev_token),
        )
        assert r.status_code == 200
        url_data = r.json()
        assert "url" in url_data
        assert "solution.py" in url_data["url"]
        assert url_data["expires_in"] == 3600
        print(f"✓ Test 8: Download solution URL → {url_data['url'][:70]}...")

        # ── 9. Download csv presigned URL ─────────────────
        r = await c.get(
            f"/reviewer/submissions/{sub1['id']}/download/csv",
            headers=auth(rev_token),
        )
        assert r.status_code == 200
        url_data = r.json()
        assert "url" in url_data
        assert "submission.csv" in url_data["url"]
        assert url_data["expires_in"] == 3600
        print(f"✓ Test 9: Download csv URL → {url_data['url'][:70]}...")

        # ── 10. Admin approves remaining submissions, queue empty
        # Approve sub3_p1 via admin
        r = await c.patch(
            f"/reviewer/submissions/{sub3_p1['id']}",
            json={"action": "approve"},
            headers=auth(admin_token),
        )
        assert r.status_code == 200
        assert r.json()["status"] == "grading"
        print(f"✓ Test 10a: Admin approved sub {sub3_p1['id']} → grading")

        # Approve rev's own submission via admin (admin != reviewer, so no self-review issue)
        r = await c.patch(
            f"/reviewer/submissions/{rev_own_sub_id}",
            json={"action": "approve"},
            headers=auth(admin_token),
        )
        assert r.status_code == 200
        assert r.json()["status"] == "grading"
        print(f"✓ Test 10b: Admin approved reviewer's submission → grading")

        # Queue should be empty
        r = await c.get("/reviewer/submissions", headers=auth(rev_token))
        assert r.status_code == 200
        assert r.json() == []
        print("✓ Test 10c: Reviewer submission queue is now empty")

    print("\n══════════════════════════════════════")
    print("  ALL 10 TESTS PASSED")
    print("══════════════════════════════════════")


if __name__ == "__main__":
    asyncio.run(run_tests())
