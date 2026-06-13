from datetime import datetime

from pydantic import BaseModel


class LeaderboardEntry(BaseModel):
    id: int
    challenge_id: int
    user_id: int
    user_email: str
    score: float
    rank: int
    updated_at: datetime
