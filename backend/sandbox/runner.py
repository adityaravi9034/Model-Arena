"""
Celery task: grade_submission(submission_id)

Runs participant code inside a sandboxed Docker container, scores the output
against ground truth, writes the score back to the DB, and updates the leaderboard.
"""

import asyncio
import csv
import io
import logging
import math
import os
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone

import docker
from docker.errors import ContainerError, ImageNotFound
from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from celery_app import celery
from config import settings
from models.challenge import Challenge
from models.leaderboard import Leaderboard
from models.submission import Submission, SubmissionStatus
from storage import download_file

logger = logging.getLogger(__name__)

SANDBOX_IMAGE = "modelarena-sandbox"
CONTAINER_TIMEOUT = 120  # seconds
CONTAINER_MEM_LIMIT = "4g"
CONTAINER_CPU_COUNT = 2


# ── Scoring functions ─────────────────────────────────────

def _parse_csv(raw: bytes) -> dict[str, list[str]]:
    """Parse CSV bytes into {column_name: [values]}."""
    text = raw.decode("utf-8").strip()
    reader = csv.DictReader(io.StringIO(text))
    columns: dict[str, list[str]] = {}
    for row in reader:
        for k, v in row.items():
            columns.setdefault(k.strip().lower(), []).append(v.strip())
    return columns


def compute_score(metric: str, output_csv: bytes, ground_truth_csv: bytes) -> float:
    """Compare output predictions against ground truth using the given metric."""
    from sklearn.metrics import accuracy_score, f1_score, mean_squared_error

    output = _parse_csv(output_csv)
    truth = _parse_csv(ground_truth_csv)

    # Extract predictions and ground truth by 'id' alignment
    if "id" not in output or "prediction" not in output:
        raise ValueError("output.csv must contain 'id' and 'prediction' columns")
    if "id" not in truth or "prediction" not in truth:
        raise ValueError("ground_truth.csv must contain 'id' and 'prediction' columns")

    # Build id→prediction maps
    out_map = dict(zip(output["id"], output["prediction"]))
    truth_map = dict(zip(truth["id"], truth["prediction"]))

    # Align by id — use truth order
    y_true = []
    y_pred = []
    for tid, tval in truth_map.items():
        if tid not in out_map:
            raise ValueError(f"output.csv missing id={tid}")
        y_true.append(float(tval))
        y_pred.append(float(out_map[tid]))

    if metric == "accuracy":
        return round(accuracy_score(y_true, y_pred), 6)
    elif metric == "rmse":
        return round(math.sqrt(mean_squared_error(y_true, y_pred)), 6)
    elif metric == "f1":
        # Convert to int for classification metrics
        y_true_int = [int(v) for v in y_true]
        y_pred_int = [int(v) for v in y_pred]
        return round(f1_score(y_true_int, y_pred_int, average="weighted"), 6)
    else:
        raise ValueError(f"Unsupported metric: {metric}")


# ── Leaderboard logic ────────────────────────────────────

async def _update_leaderboard(db: AsyncSession, challenge_id: int, user_id: int,
                               score: float, metric: str) -> None:
    """Upsert the leaderboard entry and recompute ranks for the challenge."""
    # Upsert: check if row exists
    result = await db.execute(
        select(Leaderboard).where(
            and_(
                Leaderboard.challenge_id == challenge_id,
                Leaderboard.user_id == user_id,
            )
        )
    )
    entry = result.scalar_one_or_none()

    if entry is None:
        entry = Leaderboard(
            challenge_id=challenge_id,
            user_id=user_id,
            score=score,
            rank=0,
        )
        db.add(entry)
    else:
        entry.score = score
        entry.updated_at = datetime.now(timezone.utc)

    await db.flush()

    # Recompute ranks for all entries in this challenge
    result = await db.execute(
        select(Leaderboard).where(Leaderboard.challenge_id == challenge_id)
    )
    entries = list(result.scalars().all())

    # For accuracy/f1: higher is better → descending sort
    # For rmse: lower is better → ascending sort
    reverse = metric in ("accuracy", "f1")
    entries.sort(key=lambda e: e.score, reverse=reverse)

    for rank_idx, e in enumerate(entries, start=1):
        e.rank = rank_idx

    await db.flush()


# ── Docker sandbox execution ─────────────────────────────

def _run_sandbox(tmpdir: str) -> tuple[bool, str]:
    """
    Run the sandbox container. Returns (success: bool, error_message: str).
    On success, /workspace/output.csv should exist in tmpdir.
    """
    client = docker.from_env()

    solution_path = os.path.join(tmpdir, "solution.py")
    test_csv_path = os.path.join(tmpdir, "test.csv")
    workspace_dir = os.path.join(tmpdir, "workspace")
    os.makedirs(workspace_dir, exist_ok=True)

    # Copy solution.py into workspace so the container can write output.csv there
    shutil.copy2(solution_path, os.path.join(workspace_dir, "solution.py"))

    container = None
    try:
        container = client.containers.run(
            SANDBOX_IMAGE,
            detach=True,
            network_mode="none",               # no internet
            mem_limit=CONTAINER_MEM_LIMIT,
            nano_cpus=CONTAINER_CPU_COUNT * 1_000_000_000,
            volumes={
                workspace_dir: {"bind": "/workspace", "mode": "rw"},
                test_csv_path: {"bind": "/data/test.csv", "mode": "ro"},
            },
        )

        result = container.wait(timeout=CONTAINER_TIMEOUT)
        exit_code = result.get("StatusCode", -1)

        if exit_code != 0:
            logs = container.logs(tail=50).decode("utf-8", errors="replace")
            return False, f"Container exited with code {exit_code}: {logs[-500:]}"

        # Check output.csv exists
        output_path = os.path.join(workspace_dir, "output.csv")
        if not os.path.exists(output_path):
            return False, "solution.py did not write /workspace/output.csv"

        return True, ""

    except Exception as exc:
        error_type = type(exc).__name__
        if "read timed out" in str(exc).lower() or "timeout" in str(exc).lower():
            return False, f"Container timed out after {CONTAINER_TIMEOUT}s"
        return False, f"Container error ({error_type}): {str(exc)[:300]}"

    finally:
        if container:
            try:
                container.remove(force=True)
            except Exception:
                pass


# ── Main Celery task ──────────────────────────────────────

async def _grade_submission_async(submission_id: int) -> None:
    """Async core of the grading task."""
    engine = create_async_engine(settings.DATABASE_URL, echo=False)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as db:
        # Load submission
        result = await db.execute(select(Submission).where(Submission.id == submission_id))
        sub = result.scalar_one_or_none()
        if sub is None:
            logger.error("Submission %d not found", submission_id)
            return

        # Load challenge
        result = await db.execute(select(Challenge).where(Challenge.id == sub.challenge_id))
        challenge = result.scalar_one_or_none()
        if challenge is None:
            logger.error("Challenge %d not found for submission %d", sub.challenge_id, submission_id)
            return

        tmpdir = tempfile.mkdtemp(prefix=f"grade_{submission_id}_")
        try:
            # Download files from MinIO
            solution_bytes = download_file("submissions", sub.solution_file_s3_key)
            csv_bytes = download_file("submissions", sub.csv_file_s3_key)
            dataset_zip_bytes = download_file("datasets", challenge.dataset_s3_key)

            # Write solution.py
            with open(os.path.join(tmpdir, "solution.py"), "wb") as f:
                f.write(solution_bytes)

            # Write submission.csv (for reference, not used in sandbox)
            with open(os.path.join(tmpdir, "submission.csv"), "wb") as f:
                f.write(csv_bytes)

            # Extract dataset ZIP — expect test.csv and ground_truth.csv
            with zipfile.ZipFile(io.BytesIO(dataset_zip_bytes)) as zf:
                names = zf.namelist()
                if "test.csv" not in names:
                    raise ValueError(f"dataset.zip missing test.csv (has: {names})")
                if "ground_truth.csv" not in names:
                    raise ValueError(f"dataset.zip missing ground_truth.csv (has: {names})")

                zf.extract("test.csv", tmpdir)
                zf.extract("ground_truth.csv", tmpdir)

            # Run sandbox container
            success, error_msg = _run_sandbox(tmpdir)

            if not success:
                sub.status = SubmissionStatus.rejected
                sub.reviewer_note = f"Grading failed: {error_msg}"
                await db.commit()
                return

            # Read output.csv
            output_path = os.path.join(tmpdir, "workspace", "output.csv")
            with open(output_path, "rb") as f:
                output_csv = f.read()

            # Read ground_truth.csv
            gt_path = os.path.join(tmpdir, "ground_truth.csv")
            with open(gt_path, "rb") as f:
                ground_truth_csv = f.read()

            # Score
            score = compute_score(challenge.evaluation_metric, output_csv, ground_truth_csv)

            # Update submission
            sub.score = score
            sub.status = SubmissionStatus.accepted
            sub.graded_at = datetime.now(timezone.utc)
            await db.flush()

            # Update leaderboard
            await _update_leaderboard(db, sub.challenge_id, sub.user_id,
                                       score, challenge.evaluation_metric)

            await db.commit()
            logger.info(
                "Submission %d graded: score=%.6f metric=%s",
                submission_id, score, challenge.evaluation_metric,
            )

        except Exception as exc:
            sub.status = SubmissionStatus.rejected
            sub.reviewer_note = f"Grading error: {str(exc)[:500]}"
            await db.commit()
            logger.exception("Grading failed for submission %d", submission_id)

        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    await engine.dispose()


@celery.task(name="sandbox.runner.grade_submission", bind=True, max_retries=0)
def grade_submission(self, submission_id: int) -> dict:
    """Celery task entry point — bridges sync Celery into async grading logic."""
    asyncio.run(_grade_submission_async(submission_id))
    return {"submission_id": submission_id, "status": "done"}


@celery.task(name="sandbox.runner.run_meta_learning_agent")
def run_meta_learning_agent() -> dict:
    """Nightly meta-learning agent — runs the full pipeline."""
    from agent import run_agent
    result = asyncio.run(run_agent())
    return result
