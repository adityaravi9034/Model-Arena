import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class ChallengeDomain(str, enum.Enum):
    tabular = "tabular"
    nlp = "nlp"
    vision = "vision"
    timeseries = "timeseries"
    other = "other"


class ChallengeStatus(str, enum.Enum):
    pending_review = "pending_review"
    active = "active"
    closed = "closed"


class Challenge(Base):
    __tablename__ = "challenges"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[ChallengeDomain] = mapped_column(
        Enum(ChallengeDomain, name="challengedomain", native_enum=False),
        nullable=False,
    )
    created_by_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False
    )
    dataset_s3_key: Mapped[str] = mapped_column(String(512), nullable=False)
    evaluation_metric: Mapped[str] = mapped_column(String(64), nullable=False)
    baseline_score: Mapped[float] = mapped_column(Float, nullable=False)
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[ChallengeStatus] = mapped_column(
        Enum(ChallengeStatus, name="challengestatus", native_enum=False),
        default=ChallengeStatus.pending_review,
        server_default="pending_review",
        nullable=False,
    )

    # Reviewer fields (nullable until reviewed)
    reviewer_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    reviewer_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    creator = relationship("User", foreign_keys=[created_by_user_id], lazy="selectin")
    reviewer = relationship("User", foreign_keys=[reviewer_id], lazy="selectin")

    def __repr__(self) -> str:
        return f"<Challenge id={self.id} title={self.title!r} status={self.status}>"
