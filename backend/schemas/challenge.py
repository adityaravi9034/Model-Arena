from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from models.challenge import ChallengeDomain, ChallengeStatus


class ChallengeRead(BaseModel):
    id: int
    title: str
    description: str
    domain: ChallengeDomain
    created_by_user_id: int
    evaluation_metric: str
    baseline_score: float
    deadline: datetime
    status: ChallengeStatus
    reviewer_id: Optional[int] = None
    reviewer_note: Optional[str] = None
    approved_at: Optional[datetime] = None
    created_at: datetime

    class Config:
        from_attributes = True


class ChallengeList(BaseModel):
    """Lighter schema for list views — omits reviewer internals."""
    id: int
    title: str
    domain: ChallengeDomain
    evaluation_metric: str
    baseline_score: float
    deadline: datetime
    status: ChallengeStatus
    created_at: datetime

    class Config:
        from_attributes = True


class PresignedUrlResponse(BaseModel):
    url: str
    expires_in: int = 3600
