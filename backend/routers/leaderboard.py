"""Leaderboard router: public leaderboard per challenge."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models.challenge import Challenge
from models.leaderboard import Leaderboard
from schemas.leaderboard import LeaderboardEntry

router = APIRouter(prefix="/leaderboard", tags=["leaderboard"])


@router.get("/{challenge_id}", response_model=list[LeaderboardEntry])
async def get_leaderboard(
    challenge_id: int,
    db: AsyncSession = Depends(get_db),
):
    # Verify challenge exists
    result = await db.execute(select(Challenge).where(Challenge.id == challenge_id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Challenge not found")

    result = await db.execute(
        select(Leaderboard)
        .where(Leaderboard.challenge_id == challenge_id)
        .order_by(Leaderboard.rank.asc())
    )
    entries = result.scalars().all()

    return [
        LeaderboardEntry(
            id=e.id,
            challenge_id=e.challenge_id,
            user_id=e.user_id,
            user_email=e.user.email,
            score=e.score,
            rank=e.rank,
            updated_at=e.updated_at,
        )
        for e in entries
    ]
