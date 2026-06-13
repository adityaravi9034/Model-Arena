"""Challenges router: CRUD + dataset download."""

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from dependencies import get_current_user, require_role
from models.challenge import Challenge, ChallengeDomain, ChallengeStatus
from models.user import User, UserRole
from schemas.challenge import ChallengeList, ChallengeRead, PresignedUrlResponse
from storage import get_presigned_url, upload_file

router = APIRouter(prefix="/challenges", tags=["challenges"])


# ── POST /challenges ──────────────────────────────────────
@router.post("/", response_model=ChallengeRead, status_code=status.HTTP_201_CREATED)
async def create_challenge(
    title: str = Form(...),
    description: str = Form(...),
    domain: ChallengeDomain = Form(...),
    evaluation_metric: str = Form(...),
    baseline_score: float = Form(...),
    deadline: datetime = Form(...),
    dataset: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.participant, UserRole.admin)),
):
    # Validate file is a ZIP
    if dataset.content_type not in (
        "application/zip",
        "application/x-zip-compressed",
        "application/octet-stream",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Dataset must be a ZIP file, got {dataset.content_type}",
        )

    # Create challenge row first to get the ID
    challenge = Challenge(
        title=title,
        description=description,
        domain=domain,
        created_by_user_id=current_user.id,
        dataset_s3_key="",  # placeholder — updated after upload
        evaluation_metric=evaluation_metric,
        baseline_score=baseline_score,
        deadline=deadline,
        status=ChallengeStatus.pending_review,
    )
    db.add(challenge)
    await db.flush()  # populates challenge.id without committing

    # Upload dataset ZIP to MinIO
    s3_key = f"datasets/{challenge.id}/dataset.zip"
    file_bytes = await dataset.read()
    await upload_file("datasets", s3_key, file_bytes, content_type="application/zip")

    challenge.dataset_s3_key = s3_key
    await db.commit()
    await db.refresh(challenge)

    return challenge


# ── GET /challenges — public, active only ─────────────────
@router.get("/", response_model=list[ChallengeList])
async def list_challenges(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Challenge)
        .where(Challenge.status == ChallengeStatus.active)
        .order_by(Challenge.deadline.asc())
    )
    return result.scalars().all()


# ── GET /challenges/{id} — public detail ──────────────────
@router.get("/{challenge_id}", response_model=ChallengeRead)
async def get_challenge(challenge_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Challenge).where(Challenge.id == challenge_id))
    challenge = result.scalar_one_or_none()
    if challenge is None:
        raise HTTPException(status_code=404, detail="Challenge not found")
    return challenge


# ── GET /challenges/{id}/dataset — presigned URL ──────────
@router.get("/{challenge_id}/dataset", response_model=PresignedUrlResponse)
async def get_dataset_url(
    challenge_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Challenge).where(Challenge.id == challenge_id))
    challenge = result.scalar_one_or_none()
    if challenge is None:
        raise HTTPException(status_code=404, detail="Challenge not found")

    url = get_presigned_url("datasets", challenge.dataset_s3_key, expires_in=3600)
    return PresignedUrlResponse(url=url, expires_in=3600)
