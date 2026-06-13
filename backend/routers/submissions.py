"""Submissions router: upload solution.py + submission.csv, view submission."""

import csv
import io

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from dependencies import get_current_user, require_role
from models.challenge import Challenge, ChallengeStatus
from models.submission import Submission, SubmissionStatus
from models.user import User, UserRole
from schemas.submission import SubmissionRead
from storage import upload_file

router = APIRouter(prefix="/submissions", tags=["submissions"])

MAX_SOLUTION_SIZE = 10 * 1024 * 1024  # 10 MB


# ── POST /submissions ────────────────────────────────────
@router.post("/", response_model=SubmissionRead, status_code=status.HTTP_201_CREATED)
async def create_submission(
    challenge_id: int = Form(...),
    solution: UploadFile = File(...),
    submission_csv: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.participant)),
):
    # 1. Validate challenge exists and is active
    result = await db.execute(select(Challenge).where(Challenge.id == challenge_id))
    challenge = result.scalar_one_or_none()
    if challenge is None:
        raise HTTPException(status_code=404, detail="Challenge not found")
    if challenge.status != ChallengeStatus.active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Challenge is '{challenge.status.value}', not active — submissions not accepted",
        )

    # 2. Check duplicate: one submission per user per challenge
    existing = await db.execute(
        select(Submission).where(
            and_(
                Submission.challenge_id == challenge_id,
                Submission.user_id == current_user.id,
            )
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You have already submitted to this challenge",
        )

    # 3. Validate solution.py
    if solution.filename != "solution.py":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"First file must be named 'solution.py', got '{solution.filename}'",
        )
    solution_bytes = await solution.read()
    if len(solution_bytes) > MAX_SOLUTION_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"solution.py exceeds 10 MB limit ({len(solution_bytes)} bytes)",
        )

    # 4. Validate submission.csv
    if submission_csv.filename != "submission.csv":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Second file must be named 'submission.csv', got '{submission_csv.filename}'",
        )
    csv_bytes = await submission_csv.read()
    try:
        text = csv_bytes.decode("utf-8")
        reader = csv.reader(io.StringIO(text))
        header = next(reader)
        # Normalize headers: strip whitespace and lowercase
        header_lower = [col.strip().lower() for col in header]
        if "id" not in header_lower or "prediction" not in header_lower:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"submission.csv must contain 'id' and 'prediction' columns, got: {header}",
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not parse submission.csv: {e}",
        )

    # 5. Create submission row to get ID
    sub = Submission(
        challenge_id=challenge_id,
        user_id=current_user.id,
        solution_file_s3_key="",  # placeholder
        csv_file_s3_key="",       # placeholder
        status=SubmissionStatus.pending_review,
    )
    db.add(sub)
    await db.flush()

    # 6. Upload both files to MinIO
    sol_key = f"{challenge_id}/{sub.id}/solution.py"
    csv_key = f"{challenge_id}/{sub.id}/submission.csv"
    await upload_file("submissions", sol_key, solution_bytes, content_type="text/x-python")
    await upload_file("submissions", csv_key, csv_bytes, content_type="text/csv")

    sub.solution_file_s3_key = sol_key
    sub.csv_file_s3_key = csv_key
    await db.commit()
    await db.refresh(sub)

    return sub


# ── GET /submissions/{id} ────────────────────────────────
@router.get("/{submission_id}", response_model=SubmissionRead)
async def get_submission(
    submission_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Submission).where(Submission.id == submission_id))
    sub = result.scalar_one_or_none()
    if sub is None:
        raise HTTPException(status_code=404, detail="Submission not found")

    # Participants can only see their own submissions
    if current_user.role == UserRole.participant and sub.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own submissions",
        )

    return sub
