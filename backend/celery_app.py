"""Celery application — Redis broker + beat schedule for nightly agent."""

from celery import Celery
from celery.schedules import crontab

from config import settings

celery = Celery(
    "modelarena",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
)

celery.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=False,
    result_backend_always_retry=False,
)

# Beat schedule — nightly meta-learning agent (Step 9)
celery.conf.beat_schedule = {
    "nightly-meta-learning-agent": {
        "task": "sandbox.runner.run_meta_learning_agent",
        "schedule": crontab(hour=2, minute=0),  # 2:00 AM UTC daily
    },
}

# Auto-discover tasks in the sandbox package
celery.autodiscover_tasks(["sandbox"])
