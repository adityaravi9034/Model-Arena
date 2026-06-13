from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from models.submission import SubmissionStatus


class SubmissionRead(BaseModel):
    id: int
    challenge_id: int
    user_id: int
    status: SubmissionStatus
    score: Optional[float] = None
    reviewer_note: Optional[str] = None
    graded_at: Optional[datetime] = None
    created_at: datetime

    class Config:
        from_attributes = True


class SubmissionReviewItem(BaseModel):
    """Rich view for the reviewer queue — includes challenge title and submitter email."""
    id: int
    challenge_id: int
    challenge_title: str
    submitter_email: str
    solution_file_s3_key: str
    csv_file_s3_key: str
    status: SubmissionStatus
    created_at: datetime


class PresignedUrlResponse(BaseModel):
    url: str
    expires_in: int = 3600
