"""Inference endpoint — predict via deployed marketplace model, authenticated by API key."""

import hashlib
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models.api_key import ApiKey
from models.marketplace import MarketplaceModel, MarketplaceModelStatus

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inference", tags=["inference"])


# ── Schemas ──────────────────────────────────────────────

class PredictRequest(BaseModel):
    data: list[list]  # list of rows


class PredictResponse(BaseModel):
    predictions: list
    note: Optional[str] = None


# ── Helpers ──────────────────────────────────────────────

def _hash_api_key(plain_key: str) -> str:
    return hashlib.sha256(plain_key.encode()).hexdigest()


async def _authenticate_api_key(
    db: AsyncSession,
    authorization: str | None,
) -> ApiKey:
    """Validate API key from Authorization header. Returns ApiKey row or raises 401."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
        )
    plain_key = authorization.removeprefix("Bearer ").strip()
    key_hash = _hash_api_key(plain_key)

    result = await db.execute(
        select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.is_active == True)  # noqa: E712
    )
    api_key = result.scalar_one_or_none()
    if api_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive API key",
        )
    return api_key


# ── Endpoint ─────────────────────────────────────────────

@router.post("/{model_id}/predict", response_model=PredictResponse)
async def predict(
    model_id: int,
    body: PredictRequest,
    authorization: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db),
):
    """Run inference against a deployed marketplace model."""
    # Authenticate via API key
    api_key = await _authenticate_api_key(db, authorization)

    # Check the API key is for this model
    if api_key.model_id != model_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API key not authorized for this model",
        )

    # Load model record
    result = await db.execute(
        select(MarketplaceModel).where(MarketplaceModel.id == model_id)
    )
    model = result.scalar_one_or_none()
    if model is None or model.status != MarketplaceModelStatus.available:
        raise HTTPException(status_code=404, detail="Model not found or not available")

    # Attempt MLflow model inference
    if model.mlflow_model_uri:
        try:
            import mlflow.pyfunc
            loaded_model = mlflow.pyfunc.load_model(model.mlflow_model_uri)
            import pandas as pd
            df = pd.DataFrame(body.data)
            preds = loaded_model.predict(df)
            return PredictResponse(predictions=preds.tolist())
        except Exception as exc:
            logger.warning("MLflow model load/predict failed for model %s: %s", model_id, exc)
            return PredictResponse(
                predictions=[],
                note=f"Model inference failed: {exc}",
            )

    # No MLflow artifact yet — return stub
    return PredictResponse(
        predictions=[],
        note="model not yet trained",
    )
