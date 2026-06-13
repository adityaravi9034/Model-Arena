"""Company portal endpoints — deployments, API key management."""

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from dependencies import require_role
from models.api_key import ApiKey
from models.marketplace import MarketplaceModel
from models.user import User, UserRole

router = APIRouter(prefix="/company", tags=["company"])


# ── Pydantic schemas ─────────────────────────────────────

class DeploymentItem(BaseModel):
    model_id: int
    domain: str
    display_name: str
    deployment_endpoint: Optional[str] = None
    deployed_at: datetime

    class Config:
        from_attributes = True


class ApiKeyItem(BaseModel):
    id: int
    model_id: int
    model_display_name: str
    created_at: datetime
    is_active: bool

    class Config:
        from_attributes = True


# ── Endpoints ────────────────────────────────────────────

@router.get("/deployments", response_model=list[DeploymentItem])
async def list_deployments(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.company)),
):
    """List all marketplace models this company user has deployed."""
    result = await db.execute(
        select(
            ApiKey.model_id,
            MarketplaceModel.domain,
            MarketplaceModel.display_name,
            MarketplaceModel.deployment_endpoint,
            ApiKey.created_at.label("deployed_at"),
        )
        .join(MarketplaceModel, ApiKey.model_id == MarketplaceModel.id)
        .where(ApiKey.user_id == current_user.id, ApiKey.is_active == True)  # noqa: E712
        .order_by(ApiKey.created_at.desc())
    )
    rows = result.all()
    return [
        DeploymentItem(
            model_id=r.model_id,
            domain=r.domain,
            display_name=r.display_name,
            deployment_endpoint=r.deployment_endpoint,
            deployed_at=r.deployed_at,
        )
        for r in rows
    ]


@router.get("/api-keys", response_model=list[ApiKeyItem])
async def list_api_keys(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.company)),
):
    """List all active API keys for this company user, with model name joined."""
    result = await db.execute(
        select(
            ApiKey.id,
            ApiKey.model_id,
            MarketplaceModel.display_name.label("model_display_name"),
            ApiKey.created_at,
            ApiKey.is_active,
        )
        .join(MarketplaceModel, ApiKey.model_id == MarketplaceModel.id)
        .where(ApiKey.user_id == current_user.id, ApiKey.is_active == True)  # noqa: E712
        .order_by(ApiKey.created_at.desc())
    )
    rows = result.all()
    return [
        ApiKeyItem(
            id=r.id,
            model_id=r.model_id,
            model_display_name=r.model_display_name,
            created_at=r.created_at,
            is_active=r.is_active,
        )
        for r in rows
    ]


@router.delete("/api-keys/{key_id}", status_code=200)
async def revoke_api_key(
    key_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.company)),
):
    """Revoke (deactivate) an API key. Returns 404 if not owned by current user."""
    result = await db.execute(
        select(ApiKey).where(ApiKey.id == key_id)
    )
    api_key = result.scalar_one_or_none()

    if api_key is None or api_key.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="API key not found")

    api_key.is_active = False
    await db.commit()
    return {"message": "API key revoked", "key_id": key_id}
