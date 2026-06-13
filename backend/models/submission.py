import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class SubmissionStatus(str, enum.Enum):
    pending_review = "pending_review"
    grading = "grading"
    accepted = "accepted"
    rejected = "rejected"


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    challenge_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("challenges.id"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False
    )
    solution_file_s3_key: Mapped[str] = mapped_column(String(512), nullable=False)
    csv_file_s3_key: Mapped[str] = mapped_column(String(512), nullable=False)
    score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    status: Mapped[SubmissionStatus] = mapped_column(
        Enum(SubmissionStatus, name="submissionstatus", native_enum=False),
        default=SubmissionStatus.pending_review,
        server_default="pending_review",
        nullable=False,
    )
    reviewer_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    graded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    challenge = relationship("Challenge", lazy="selectin")
    user = relationship("User", lazy="selectin")

    def __repr__(self) -> str:
        return f"<Submission id={self.id} challenge={self.challenge_id} user={self.user_id} status={self.status}>"
