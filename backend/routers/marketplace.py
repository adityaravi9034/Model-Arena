"""Marketplace endpoints — browse available models, deploy, and generate API keys."""

import hashlib
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from dependencies import require_role
from models.api_key import ApiKey
from models.marketplace import MarketplaceModel, MarketplaceModelStatus
from models.user import User, UserRole

router = APIRouter(prefix="/marketplace", tags=["marketplace"])


# ── Pydantic schemas ─────────────────────────────────────

class MarketplaceModelListItem(BaseModel):
    id: int
    domain: str
    display_name: str
    description: str
    accuracy_summary: Optional[dict] = None
    created_at: datetime

    class Config:
        from_attributes = True


class MarketplaceModelDetail(MarketplaceModelListItem):
    deployment_endpoint: Optional[str] = None
    mlflow_model_uri: Optional[str] = None


class DeployResponse(BaseModel):
    model_id: int
    deployment_endpoint: str
    api_key: str
    message: str


# ── Helpers ──────────────────────────────────────────────

def _hash_api_key(plain_key: str) -> str:
    """SHA-256 hash of the plain API key for storage."""
    return hashlib.sha256(plain_key.encode()).hexdigest()


# ── Endpoints ────────────────────────────────────────────

@router.get("/models", response_model=list[MarketplaceModelListItem])
async def list_available_models(db: AsyncSession = Depends(get_db)):
    """Return all marketplace models with status = available, newest first."""
    result = await db.execute(
        select(MarketplaceModel)
        .where(MarketplaceModel.status == MarketplaceModelStatus.available)
        .order_by(MarketplaceModel.created_at.desc())
    )
    models = result.scalars().all()
    return models


@router.get("/models/{model_id}", response_model=MarketplaceModelDetail)
async def get_model_detail(model_id: int, db: AsyncSession = Depends(get_db)):
    """Return a single marketplace model by ID."""
    result = await db.execute(
        select(MarketplaceModel).where(MarketplaceModel.id == model_id)
    )
    model = result.scalar_one_or_none()
    if model is None:
        raise HTTPException(status_code=404, detail="Model not found")
    return model


@router.post("/models/{model_id}/deploy", response_model=DeployResponse)
async def deploy_model(
    model_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.company)),
):
    """Deploy a marketplace model — generates a unique API key (company only)."""
    # Verify model exists and is available
    result = await db.execute(
        select(MarketplaceModel).where(MarketplaceModel.id == model_id)
    )
    model = result.scalar_one_or_none()
    if model is None:
        raise HTTPException(status_code=404, detail="Model not found")
    if model.status != MarketplaceModelStatus.available:
        raise HTTPException(status_code=400, detail="Model is not available for deployment")

    # Generate unique API key
    plain_key = f"ma_{uuid.uuid4().hex}"
    key_hash = _hash_api_key(plain_key)

    # Set deployment endpoint on the model
    endpoint = f"/inference/{model_id}/predict"
    model.deployment_endpoint = endpoint
    model.updated_at = datetime.now(timezone.utc)

    # Create API key row
    api_key_row = ApiKey(
        user_id=current_user.id,
        model_id=model_id,
        key_hash=key_hash,
        is_active=True,
    )
    db.add(api_key_row)
    await db.commit()

    return DeployResponse(
        model_id=model_id,
        deployment_endpoint=endpoint,
        api_key=plain_key,
        message="Save this key — it won't be shown again.",
    )
