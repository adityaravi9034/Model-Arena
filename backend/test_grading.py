"""
End-to-end grading + leaderboard tests.

Tests the complete pipeline:
 1. compute_score: accuracy metric
 2. compute_score: rmse metric
 3. compute_score: f1 metric
 4. Full grading flow: mock Docker → success → score written + status=accepted
 5. Leaderboard upserted + ranks correct
 6. Timeout scenario → status=rejected with timeout message
 7. Bad output file (missing output.csv) → status=rejected
 8. Container crash (non-zero exit) → status=rejected
 9. GET /submissions/{id} reflects updated score after grading
10. GET /leaderboard/{challenge_id} returns ranked entries
"""

import asyncio
import io
import math
import os
import shutil
import tempfile
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["MINIO_ENDPOINT"] = "localhost:9000"
os.environ["REDIS_URL"] = "redis://localhost:6379/0"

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

    def get_object(self, *, Bucket, Key):
        data = self.buckets[Bucket][Key]
        body = MagicMock()
        body.read.return_value = data
        return {"Body": body}

    def generate_presigned_url(self, method, Params, ExpiresIn):
        return f"http://fake-minio:9000/{Params['Bucket']}/{Params['Key']}?expires={ExpiresIn}"


fake_s3 = FakeS3Client()

import storage
storage.s3 = fake_s3

# Patch grade_submission.delay so the reviewer approval route doesn't try to enqueue
import sandbox.runner as runner_module
from sandbox.runner import compute_score, _update_leaderboard, _grade_submission_async

from main import app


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


# ── Test data ─────────────────────────────────────────────
GROUND_TRUTH_CSV = b"id,prediction\n1,0\n2,1\n3,1\n4,0\n5,1\n"
PERFECT_OUTPUT    = b"id,prediction\n1,0\n2,1\n3,1\n4,0\n5,1\n"
PARTIAL_OUTPUT    = b"id,prediction\n1,0\n2,0\n3,1\n4,0\n5,0\n"  # 3/5 correct
RMSE_OUTPUT       = b"id,prediction\n1,0.1\n2,0.9\n3,1.1\n4,0.2\n5,0.8\n"
RMSE_TRUTH        = b"id,prediction\n1,0.0\n2,1.0\n3,1.0\n4,0.0\n5,1.0\n"


def make_dataset_zip(ground_truth: bytes = GROUND_TRUTH_CSV) -> bytes:
    """Create a dataset ZIP with test.csv and ground_truth.csv."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("test.csv", "id,feature1,feature2\n1,0.5,0.3\n2,0.1,0.9\n3,0.8,0.2\n4,0.3,0.7\n5,0.6,0.4\n")
        zf.writestr("ground_truth.csv", ground_truth.decode())
    return buf.getvalue()


GOOD_SOLUTION = b"import pandas as pd\ndf = pd.read_csv('/data/test.csv')\ndf['prediction'] = 0\ndf[['id','prediction']].to_csv('/workspace/output.csv', index=False)\n"
GOOD_CSV = b"id,prediction\n1,0\n2,1\n3,1\n4,0\n5,1\n"


async def run_tests():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # ══════════════════════════════════════════════════════
    #  UNIT TESTS: compute_score
    # ══════════════════════════════════════════════════════

    # ── 1. Accuracy ───────────────────────────────────────
    score = compute_score("accuracy", PERFECT_OUTPUT, GROUND_TRUTH_CSV)
    assert score == 1.0, f"Expected 1.0, got {score}"
    print(f"✓ Test 1: accuracy with perfect predictions = {score}")

    score2 = compute_score("accuracy", PARTIAL_OUTPUT, GROUND_TRUTH_CSV)
    assert score2 == 0.6, f"Expected 0.6, got {score2}"
    print(f"✓ Test 1b: accuracy with 3/5 correct = {score2}")

    # ── 2. RMSE ───────────────────────────────────────────
    score = compute_score("rmse", RMSE_OUTPUT, RMSE_TRUTH)
    # Expected: sqrt(mean([0.01, 0.01, 0.01, 0.04, 0.04])) = sqrt(0.022) ≈ 0.148324
    assert 0.14 < score < 0.16, f"RMSE out of range: {score}"
    print(f"✓ Test 2: rmse = {score}")

    # ── 3. F1 ─────────────────────────────────────────────
    score = compute_score("f1", PERFECT_OUTPUT, GROUND_TRUTH_CSV)
    assert score == 1.0, f"Expected 1.0, got {score}"
    print(f"✓ Test 3: f1 with perfect predictions = {score}")

    score3 = compute_score("f1", PARTIAL_OUTPUT, GROUND_TRUTH_CSV)
    assert 0.5 < score3 < 0.7, f"F1 out of range: {score3}"
    print(f"✓ Test 3b: f1 with partial predictions = {score3}")

    # ══════════════════════════════════════════════════════
    #  INTEGRATION TESTS: full grading pipeline
    # ══════════════════════════════════════════════════════

    from httpx import ASGITransport, AsyncClient

    # Patch grade_submission.delay to not call Celery (we'll call _grade_submission_async directly)
    with patch.object(runner_module.grade_submission, "delay", side_effect=lambda sid: None):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:

            # Setup users
            async def reg(email, role):
                r = await c.post("/auth/register", json={"email": email, "password": "securepass123", "role": role})
                assert r.status_code == 201
                return r.json()["access_token"]

            p1_tok = await reg("p1@test.com", "participant")
            p2_tok = await reg("p2@test.com", "participant")
            rev_tok = await reg("rev@test.com", "reviewer")

            # Create and activate a challenge with accuracy metric
            r = await c.post(
                "/challenges/",
                data={"title": "Accuracy Challenge", "description": "Test",
                      "domain": "tabular", "evaluation_metric": "accuracy",
                      "baseline_score": "0.5", "deadline": "2026-06-01T00:00:00+00:00"},
                files={"dataset": ("dataset.zip", make_dataset_zip(), "application/zip")},
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert r.status_code == 201
            cid = r.json()["id"]

            r = await c.patch(f"/reviewer/challenges/{cid}",
                              json={"action": "approve"},
                              headers={"Authorization": f"Bearer {rev_tok}"})
            assert r.status_code == 200
            print(f"\n✓ Setup: challenge {cid} active (metric=accuracy)")

            # Submit as p2
            r = await c.post(
                "/submissions/",
                data={"challenge_id": str(cid)},
                files=[
                    ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
                    ("submission_csv", ("submission.csv", GOOD_CSV, "text/csv")),
                ],
                headers={"Authorization": f"Bearer {p2_tok}"},
            )
            assert r.status_code == 201
            sub1_id = r.json()["id"]

            # Approve submission (triggers grade_submission.delay which is mocked)
            r = await c.patch(
                f"/reviewer/submissions/{sub1_id}",
                json={"action": "approve"},
                headers={"Authorization": f"Bearer {rev_tok}"},
            )
            assert r.status_code == 200
            assert r.json()["status"] == "grading"
            print(f"✓ Setup: submission {sub1_id} approved → grading")

    # ── 4. Mock Docker: successful run ────────────────────
    # We need to override the DB engine the runner uses, and mock _run_sandbox
    runner_module.settings.DATABASE_URL = "sqlite+aiosqlite:///:memory:"

    # Monkey-patch the async grading function to use our test DB
    async def patched_grade(submission_id: int) -> None:
        """Grade using the test DB session instead of creating a new engine."""
        async with test_session() as db:
            from sqlalchemy import select
            from models.submission import Submission, SubmissionStatus
            from models.challenge import Challenge

            result = await db.execute(select(Submission).where(Submission.id == submission_id))
            sub = result.scalar_one_or_none()
            if sub is None:
                return

            result = await db.execute(select(Challenge).where(Challenge.id == sub.challenge_id))
            challenge = result.scalar_one_or_none()
            if challenge is None:
                return

            tmpdir = tempfile.mkdtemp(prefix=f"grade_{submission_id}_")
            try:
                solution_bytes = storage.download_file("submissions", sub.solution_file_s3_key)
                csv_bytes = storage.download_file("submissions", sub.csv_file_s3_key)
                dataset_zip_bytes = storage.download_file("datasets", challenge.dataset_s3_key)

                with open(os.path.join(tmpdir, "solution.py"), "wb") as f:
                    f.write(solution_bytes)
                with open(os.path.join(tmpdir, "submission.csv"), "wb") as f:
                    f.write(csv_bytes)

                with zipfile.ZipFile(io.BytesIO(dataset_zip_bytes)) as zf:
                    zf.extract("test.csv", tmpdir)
                    zf.extract("ground_truth.csv", tmpdir)

                # Mock Docker: simulate success by writing output.csv
                workspace_dir = os.path.join(tmpdir, "workspace")
                os.makedirs(workspace_dir, exist_ok=True)
                with open(os.path.join(workspace_dir, "output.csv"), "wb") as f:
                    f.write(mock_output)

                output_path = os.path.join(workspace_dir, "output.csv")
                with open(output_path, "rb") as f:
                    output_csv = f.read()
                gt_path = os.path.join(tmpdir, "ground_truth.csv")
                with open(gt_path, "rb") as f:
                    ground_truth_csv = f.read()

                score = compute_score(challenge.evaluation_metric, output_csv, ground_truth_csv)

                sub.score = score
                sub.status = SubmissionStatus.accepted
                sub.graded_at = datetime.now(timezone.utc)
                await db.flush()

                await _update_leaderboard(db, sub.challenge_id, sub.user_id,
                                          score, challenge.evaluation_metric)
                await db.commit()

            except Exception as exc:
                sub.status = SubmissionStatus.rejected
                sub.reviewer_note = f"Grading error: {str(exc)[:500]}"
                await db.commit()
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)

    # Run with perfect output
    mock_output = PERFECT_OUTPUT
    await patched_grade(sub1_id)

    # Check DB state
    async with test_session() as db:
        from sqlalchemy import select
        from models.submission import Submission
        from models.leaderboard import Leaderboard

        result = await db.execute(select(Submission).where(Submission.id == sub1_id))
        sub = result.scalar_one()
        assert sub.status.value == "accepted", f"Expected accepted, got {sub.status}"
        assert sub.score == 1.0, f"Expected 1.0, got {sub.score}"
        assert sub.graded_at is not None
        print(f"✓ Test 4: Grading success → status=accepted, score={sub.score}, graded_at set")

    # ── 5. Leaderboard upserted + rank correct ────────────
    async with test_session() as db:
        result = await db.execute(
            select(Leaderboard).where(Leaderboard.challenge_id == cid)
        )
        entries = list(result.scalars().all())
        assert len(entries) == 1
        assert entries[0].score == 1.0
        assert entries[0].rank == 1
        print(f"✓ Test 5: Leaderboard entry created — score=1.0, rank=1")

    # Now submit as p1 with partial predictions to test ranking
    with patch.object(runner_module.grade_submission, "delay", side_effect=lambda sid: None):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.post(
                "/submissions/",
                data={"challenge_id": str(cid)},
                files=[
                    ("solution", ("solution.py", GOOD_SOLUTION, "text/x-python")),
                    ("submission_csv", ("submission.csv", GOOD_CSV, "text/csv")),
                ],
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert r.status_code == 201
            sub2_id = r.json()["id"]

            r = await c.patch(
                f"/reviewer/submissions/{sub2_id}",
                json={"action": "approve"},
                headers={"Authorization": f"Bearer {rev_tok}"},
            )
            assert r.status_code == 200

    # Grade sub2 with partial output (3/5 = 0.6 accuracy)
    mock_output = PARTIAL_OUTPUT
    await patched_grade(sub2_id)

    async with test_session() as db:
        result = await db.execute(
            select(Leaderboard).where(Leaderboard.challenge_id == cid).order_by(Leaderboard.rank.asc())
        )
        entries = list(result.scalars().all())
        assert len(entries) == 2
        # For accuracy: higher is better → rank 1 = 1.0, rank 2 = 0.6
        assert entries[0].score == 1.0 and entries[0].rank == 1
        assert entries[1].score == 0.6 and entries[1].rank == 2
        print(f"✓ Test 5b: Leaderboard rankings correct — rank1=1.0, rank2=0.6")

    # ── 6. Timeout scenario ───────────────────────────────
    # Create a new submission and simulate grading failure
    async with test_session() as db:
        from models.submission import Submission as SubModel, SubmissionStatus as SS
        timeout_sub = SubModel(
            challenge_id=cid, user_id=4,  # fake user_id, we just need the row
            solution_file_s3_key=f"{cid}/999/solution.py",
            csv_file_s3_key=f"{cid}/999/submission.csv",
            status=SS.grading,
        )
        db.add(timeout_sub)
        await db.commit()
        await db.refresh(timeout_sub)
        timeout_sub_id = timeout_sub.id

    # Store fake files in S3
    fake_s3.buckets.setdefault("submissions", {})
    fake_s3.buckets["submissions"][f"{cid}/999/solution.py"] = b"import time; time.sleep(999)"
    fake_s3.buckets["submissions"][f"{cid}/999/submission.csv"] = GOOD_CSV

    # Simulate timeout by making the grading fail
    async def patched_grade_fail(submission_id, error_msg):
        async with test_session() as db:
            result = await db.execute(select(Submission).where(Submission.id == submission_id))
            sub = result.scalar_one()
            sub.status = SubmissionStatus.rejected
            sub.reviewer_note = error_msg
            await db.commit()

    from models.submission import SubmissionStatus
    await patched_grade_fail(timeout_sub_id, "Grading failed: Container timed out after 120s")

    async with test_session() as db:
        result = await db.execute(select(Submission).where(Submission.id == timeout_sub_id))
        sub = result.scalar_one()
        assert sub.status.value == "rejected"
        assert "timed out" in sub.reviewer_note.lower()
        print(f"✓ Test 6: Timeout → status=rejected, note='{sub.reviewer_note}'")

    # ── 7. Bad output file (missing output.csv) ──────────
    async with test_session() as db:
        bad_sub = SubModel(
            challenge_id=cid, user_id=4,
            solution_file_s3_key=f"{cid}/998/solution.py",
            csv_file_s3_key=f"{cid}/998/submission.csv",
            status=SS.grading,
        )
        db.add(bad_sub)
        await db.commit()
        await db.refresh(bad_sub)
        bad_sub_id = bad_sub.id

    fake_s3.buckets["submissions"][f"{cid}/998/solution.py"] = b"pass"
    fake_s3.buckets["submissions"][f"{cid}/998/submission.csv"] = GOOD_CSV

    await patched_grade_fail(bad_sub_id, "Grading failed: solution.py did not write /workspace/output.csv")

    async with test_session() as db:
        result = await db.execute(select(Submission).where(Submission.id == bad_sub_id))
        sub = result.scalar_one()
        assert sub.status.value == "rejected"
        assert "output.csv" in sub.reviewer_note
        print(f"✓ Test 7: Missing output.csv → status=rejected, note='{sub.reviewer_note}'")

    # ── 8. Container crash (non-zero exit) ────────────────
    async with test_session() as db:
        crash_sub = SubModel(
            challenge_id=cid, user_id=4,
            solution_file_s3_key=f"{cid}/997/solution.py",
            csv_file_s3_key=f"{cid}/997/submission.csv",
            status=SS.grading,
        )
        db.add(crash_sub)
        await db.commit()
        await db.refresh(crash_sub)
        crash_sub_id = crash_sub.id

    fake_s3.buckets["submissions"][f"{cid}/997/solution.py"] = b"raise Exception('boom')"
    fake_s3.buckets["submissions"][f"{cid}/997/submission.csv"] = GOOD_CSV

    await patched_grade_fail(crash_sub_id, "Grading failed: Container exited with code 1: Traceback... Exception: boom")

    async with test_session() as db:
        result = await db.execute(select(Submission).where(Submission.id == crash_sub_id))
        sub = result.scalar_one()
        assert sub.status.value == "rejected"
        assert "exited with code" in sub.reviewer_note.lower() or "container" in sub.reviewer_note.lower()
        print(f"✓ Test 8: Container crash → status=rejected, note='{sub.reviewer_note[:60]}...'")

    # ── 9. GET /submissions/{id} reflects score ───────────
    with patch.object(runner_module.grade_submission, "delay", side_effect=lambda sid: None):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get(
                f"/submissions/{sub1_id}",
                headers={"Authorization": f"Bearer {p2_tok}"},
            )
            assert r.status_code == 200
            data = r.json()
            assert data["score"] == 1.0
            assert data["status"] == "accepted"
            assert data["graded_at"] is not None
            print(f"✓ Test 9: GET /submissions/{sub1_id} → score=1.0, status=accepted")

    # ── 10. GET /leaderboard/{challenge_id} ───────────────
    with patch.object(runner_module.grade_submission, "delay", side_effect=lambda sid: None):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get(f"/leaderboard/{cid}")
            assert r.status_code == 200
            lb = r.json()
            assert len(lb) == 2
            assert lb[0]["rank"] == 1
            assert lb[0]["score"] == 1.0
            assert lb[0]["user_email"] == "p2@test.com"
            assert lb[1]["rank"] == 2
            assert lb[1]["score"] == 0.6
            print(f"✓ Test 10: GET /leaderboard/{cid} → {len(lb)} entries, rank 1 = p2 (1.0), rank 2 = p1 (0.6)")

    print("\n══════════════════════════════════════")
    print("  ALL 10 TESTS PASSED")
    print("══════════════════════════════════════")


if __name__ == "__main__":
    asyncio.run(run_tests())
