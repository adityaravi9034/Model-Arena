import enum
from typing import Optional

from pydantic import BaseModel, Field


class ReviewAction(str, enum.Enum):
    approve = "approve"
    reject = "reject"


class ReviewRequest(BaseModel):
    action: ReviewAction
    reviewer_note: Optional[str] = Field(None, max_length=2000)
