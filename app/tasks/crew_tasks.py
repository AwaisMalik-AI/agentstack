"""Celery worker for background crew runs."""

from app.services.crew_runtime import CrewRuntime
from app.tasks.celery_app import celery_app


@celery_app.task(name="agentstack.run_crew")
def run_crew_task(crew: str, goal: str, context: dict | None = None) -> dict:
    result = CrewRuntime().run(crew, goal, context or {})
    return {
        "crew": result.crew,
        "goal": result.goal,
        "used_llm": result.used_llm,
        "steps": result.steps,
        "final": result.final,
    }
