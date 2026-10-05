"""Crew execution API — sequential multi-agent handoffs."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.crew import CrewRunRequest, CrewRunResponse
from app.services.crew_runtime import PRESETS, CrewRuntime
from app.tasks.crew_tasks import run_crew_task

router = APIRouter(prefix="/crews", tags=["crews"])


@router.get("/presets")
def list_presets(_: Annotated[User, Depends(get_current_user)]) -> dict:
    return {
        name: [{"name": a.name, "role": a.role, "goal": a.goal} for a in agents]
        for name, agents in PRESETS.items()
    }


@router.post("/run", response_model=CrewRunResponse)
def run_crew(
    body: CrewRunRequest,
    _: Annotated[User, Depends(get_current_user)],
) -> CrewRunResponse:
    if body.async_run:
        async_result = run_crew_task.delay(body.crew, body.goal, body.context)
        return CrewRunResponse(
            crew=body.crew,
            goal=body.goal,
            used_llm=False,
            steps=[],
            final="queued",
            task_id=async_result.id,
        )
    result = CrewRuntime().run(body.crew, body.goal, body.context)
    return CrewRunResponse(
        crew=result.crew,
        goal=result.goal,
        used_llm=result.used_llm,
        steps=result.steps,
        final=result.final,
    )
