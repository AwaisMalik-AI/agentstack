"""Celery application — broker/backend from environment."""

from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "agentstack",
    broker=str(settings.CELERY_BROKER_URL),
    backend=str(settings.CELERY_RESULT_BACKEND),
    include=["app.tasks.execution_tasks", "app.tasks.support_tasks", "app.tasks.crew_tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=int(settings.MAX_AGENT_EXECUTION_TIME) + 60,
    task_soft_time_limit=int(settings.MAX_AGENT_EXECUTION_TIME),
)
