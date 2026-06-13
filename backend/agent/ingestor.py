"""
Ingestor: pulls accepted submissions from the last 30 days,
downloads solution.py source from MinIO, and returns structured dicts.
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.submission import Submission, SubmissionStatus
from models.challenge import Challenge
from storage import download_file

logger = logging.getLogger(__name__)


async def ingest_submissions(db: AsyncSession) -> list[dict]:
    """
    Fetch accepted submissions from the last 30 days.
    Returns a list of dicts with:
      challenge_id, domain, evaluation_metric, score,
      solution_file_s3_key, source_code
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)

    result = await db.execute(
        select(Submission)
        .where(
            and_(
                Submission.status == SubmissionStatus.accepted,
                Submission.graded_at >= cutoff,
            )
        )
    )
    submissions = result.scalars().all()
    logger.info("Ingestor found %d accepted submissions from last 30 days", len(submissions))

    records = []
    for sub in submissions:
        # Challenge is loaded via selectin relationship
        challenge = sub.challenge
        if challenge is None:
            logger.warning("Submission %d has no associated challenge, skipping", sub.id)
            continue

        # Download solution.py source
        try:
            source_bytes = download_file("submissions", sub.solution_file_s3_key)
            source_code = source_bytes.decode("utf-8", errors="replace")
        except Exception as exc:
            logger.warning(
                "Failed to download solution for submission %d: %s", sub.id, exc
            )
            continue

        records.append({
            "submission_id": sub.id,
            "challenge_id": challenge.id,
            "domain": challenge.domain.value if hasattr(challenge.domain, "value") else str(challenge.domain),
            "evaluation_metric": challenge.evaluation_metric,
            "score": sub.score,
            "solution_file_s3_key": sub.solution_file_s3_key,
            "source_code": source_code,
        })

    logger.info("Ingestor returning %d records", len(records))
    return records
