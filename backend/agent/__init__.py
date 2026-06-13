"""
Meta-learning agent entry point.

Orchestrates: ingestor → feature_extractor → trainer → registry.
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config import settings

logger = logging.getLogger(__name__)


async def run_agent(db: AsyncSession | None = None) -> dict:
    """
    Run the full meta-learning agent pipeline.

    If `db` is None, creates a standalone engine/session (used by Celery).
    If `db` is provided, uses it directly (used by the POST /agent/run endpoint).
    """
    own_engine = None

    try:
        if db is None:
            own_engine = create_async_engine(settings.DATABASE_URL, echo=False)
            session_factory = async_sessionmaker(
                own_engine, class_=AsyncSession, expire_on_commit=False
            )
            session = session_factory()
        else:
            session = db

        async with session:
            # Step 1: Ingest accepted submissions
            logger.info("Agent step 1/4: Ingesting submissions...")
            from agent.ingestor import ingest_submissions
            records = await ingest_submissions(session)

            if not records:
                logger.info("No accepted submissions found. Agent run complete (no-op).")
                return {"status": "no_data", "submissions_found": 0}

            # Step 2: Extract features per submission
            logger.info("Agent step 2/4: Extracting features from %d submissions...", len(records))
            from agent.feature_extractor import extract_features
            for rec in records:
                rec["features"] = extract_features(rec["source_code"])

            # Step 3: Train models per domain
            logger.info("Agent step 3/4: Training models...")
            from agent.trainer import train_models
            trainer_results = train_models(records)

            # Step 4: Update marketplace registry
            logger.info("Agent step 4/4: Updating marketplace registry...")
            from agent.registry import update_registry
            registry_results = await update_registry(session, trainer_results)

            summary = {
                "status": "success",
                "submissions_ingested": len(records),
                "domains_processed": len(trainer_results),
                "models_registered": len(registry_results),
                "details": registry_results,
            }
            logger.info("Agent run complete: %s", summary)
            return summary

    finally:
        if own_engine is not None:
            await own_engine.dispose()
