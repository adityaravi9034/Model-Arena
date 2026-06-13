"""
Registry: upserts marketplace_models rows from trainer output,
deprecating old rows for the same domain.
"""

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models.marketplace import MarketplaceModel, MarketplaceModelStatus

logger = logging.getLogger(__name__)


def _render_description(strategy: dict) -> str:
    """Render the strategy summary as a readable description."""
    lines = []
    lines.append(
        f"Top approach: {strategy.get('most_common_model_family', 'unknown')} models."
    )
    libs = strategy.get("most_common_libraries", [])
    if libs:
        lines.append(f"Most common libraries: {', '.join(libs)}.")
    avg = strategy.get("average_score", 0)
    lines.append(f"Average score among top submissions: {avg:.4f}.")
    cv_pct = strategy.get("cross_validation_pct", 0)
    lines.append(f"{cv_pct:.0f}% of top submissions used cross-validation.")
    n = strategy.get("n_top_submissions", 0)
    lines.append(f"Based on {n} top-performing submissions.")
    return " ".join(lines)


def _make_display_name(domain: str) -> str:
    """Generate a display name like 'Tabular Classifier — April 2026'."""
    now = datetime.now(timezone.utc)
    month_year = now.strftime("%B %Y")
    domain_title = domain.capitalize()
    return f"{domain_title} Classifier — {month_year}"


async def update_registry(db: AsyncSession, trainer_results: list[dict]) -> list[dict]:
    """
    For each domain result from the trainer, upsert a marketplace_models row.
    Mark old rows for the same domain as deprecated.

    Returns the list of upserted model dicts.
    """
    upserted = []

    for result in trainer_results:
        domain = result["domain"]
        strategy = result["strategy_summary"]
        mlflow_run_id = result.get("mlflow_run_id")
        model_uri = result.get("model_uri")

        # Deprecate existing 'available' rows for this domain
        await db.execute(
            update(MarketplaceModel)
            .where(
                MarketplaceModel.domain == domain,
                MarketplaceModel.status == MarketplaceModelStatus.available,
            )
            .values(
                status=MarketplaceModelStatus.deprecated,
                updated_at=datetime.now(timezone.utc),
            )
        )

        # Insert new row
        new_model = MarketplaceModel(
            domain=domain,
            display_name=_make_display_name(domain),
            description=_render_description(strategy),
            accuracy_summary=strategy,
            status=MarketplaceModelStatus.available,
            agent_run_id=mlflow_run_id,
            mlflow_model_uri=model_uri,
        )
        db.add(new_model)
        await db.flush()

        logger.info(
            "Registry: upserted marketplace model id=%d for domain=%s",
            new_model.id, domain,
        )
        upserted.append({
            "id": new_model.id,
            "domain": domain,
            "display_name": new_model.display_name,
            "mlflow_run_id": mlflow_run_id,
        })

    await db.commit()
    return upserted
