import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Enum, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSON

from database import Base


class MarketplaceModelStatus(str, enum.Enum):
    available = "available"
    deprecated = "deprecated"


class MarketplaceModel(Base):
    __tablename__ = "marketplace_models"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    domain: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    accuracy_summary: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    deployment_endpoint: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    status: Mapped[MarketplaceModelStatus] = mapped_column(
        Enum(MarketplaceModelStatus, name="marketplacemodelstatus", native_enum=False),
        default=MarketplaceModelStatus.available,
        server_default="available",
        nullable=False,
    )
    agent_run_id: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    mlflow_model_uri: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<MarketplaceModel id={self.id} domain={self.domain} status={self.status}>"
