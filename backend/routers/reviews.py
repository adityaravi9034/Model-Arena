"""Reviewer router: challenge + submission approval queues."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from dependencies import require_role
from models.challenge import Challenge, ChallengeStatus
from models.submission import Submission, SubmissionStatus
from models.user import User, UserRole
from schemas.challenge import ChallengeRead
from schemas.review import ReviewAction, ReviewRequest
from schemas.submission import PresignedUrlResponse, SubmissionRead, SubmissionReviewItem
from storage import get_presigned_url

router = APIRouter(prefix="/reviewer", tags=["reviewer"])


# ══════════════════════════════════════════════════════════
#  Challenge review (existing)
# ══════════════════════════════════════════════════════════

@router.get("/challenges", response_model=list[ChallengeRead])
async def list_pending_challenges(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.reviewer, UserRole.admin)),
):
    result = await db.execute(
        select(Challenge)
        .where(Challenge.status == ChallengeStatus.pending_review)
        .order_by(Challenge.created_at.asc())
    )
    return result.scalars().all()


@router.patch("/challenges/{challenge_id}", response_model=ChallengeRead)
async def review_challenge(
    challenge_id: int,
    body: ReviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.reviewer, UserRole.admin)),
):
    result = await db.execute(select(Challenge).where(Challenge.id == challenge_id))
    challenge = result.scalar_one_or_none()

    if challenge is None:
        raise HTTPException(status_code=404, detail="Challenge not found")

    if challenge.status != ChallengeStatus.pending_review:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Challenge is already '{challenge.status.value}' — cannot re-review",
        )

    if challenge.created_by_user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot review your own challenge",
        )

    challenge.reviewer_id = current_user.id
    challenge.reviewer_note = body.reviewer_note

    if body.action == ReviewAction.approve:
        challenge.status = ChallengeStatus.active
        challenge.approved_at = datetime.now(timezone.utc)
    elif body.action == ReviewAction.reject:
        challenge.status = ChallengeStatus.closed

    await db.commit()
    await db.refresh(challenge)
    return challenge


# ══════════════════════════════════════════════════════════
#  Submission review (new)
# ══════════════════════════════════════════════════════════

async def _get_submission_or_404(submission_id: int, db: AsyncSession) -> Submission:
    """Load a submission with its relationships, or raise 404."""
    result = await db.execute(select(Submission).where(Submission.id == submission_id))
    sub = result.scalar_one_or_none()
    if sub is None:
        raise HTTPException(status_code=404, detail="Submission not found")
    return sub


# ── GET /reviewer/submissions — pending queue ─────────────
@router.get("/submissions", response_model=list[SubmissionReviewItem])
async def list_pending_submissions(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.reviewer, UserRole.admin)),
):
    result = await db.execute(
        select(Submission)
        .where(Submission.status == SubmissionStatus.pending_review)
        .order_by(Submission.created_at.asc())
    )
    submissions = result.scalars().all()

    # Build rich response objects with challenge title + submitter email
    items = []
    for sub in submissions:
        items.append(
            SubmissionReviewItem(
                id=sub.id,
                challenge_id=sub.challenge_id,
                challenge_title=sub.challenge.title,
                submitter_email=sub.user.email,
                solution_file_s3_key=sub.solution_file_s3_key,
                csv_file_s3_key=sub.csv_file_s3_key,
                status=sub.status,
                created_at=sub.created_at,
            )
        )
    return items


# ── PATCH /reviewer/submissions/{id} — approve or reject ──
@router.patch("/submissions/{submission_id}", response_model=SubmissionRead)
async def review_submission(
    submission_id: int,
    body: ReviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.reviewer, UserRole.admin)),
):
    sub = await _get_submission_or_404(submission_id, db)

    # Cannot re-review
    if sub.status != SubmissionStatus.pending_review:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Submission is already '{sub.status.value}' — cannot re-review",
        )

    # Cannot review your own submission
    if sub.user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot review your own submission",
        )

    sub.reviewer_note = body.reviewer_note

    if body.action == ReviewAction.approve:
        sub.status = SubmissionStatus.grading
    elif body.action == ReviewAction.reject:
        sub.status = SubmissionStatus.rejected

    await db.commit()
    await db.refresh(sub)

    # Enqueue grading if approved (lazy import to avoid Celery connection at module load)
    if body.action == ReviewAction.approve:
        from sandbox.runner import grade_submission
        grade_submission.delay(sub.id)

    return sub


# ── GET /reviewer/submissions/{id}/download/solution ──────
@router.get("/submissions/{submission_id}/download/solution", response_model=PresignedUrlResponse)
async def download_solution(
    submission_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.reviewer, UserRole.admin)),
):
    sub = await _get_submission_or_404(submission_id, db)
    url = get_presigned_url("submissions", sub.solution_file_s3_key, expires_in=3600)
    return PresignedUrlResponse(url=url, expires_in=3600)


# ── GET /reviewer/submissions/{id}/download/csv ───────────
@router.get("/submissions/{submission_id}/download/csv", response_model=PresignedUrlResponse)
async def download_csv(
    submission_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.reviewer, UserRole.admin)),
):
    sub = await _get_submission_or_404(submission_id, db)
    url = get_presigned_url("submissions", sub.csv_file_s3_key, expires_in=3600)
    return PresignedUrlResponse(url=url, expires_in=3600)
