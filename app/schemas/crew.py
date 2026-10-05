from typing import Any

from pydantic import BaseModel, Field


class CrewRunRequest(BaseModel):
    crew: str = Field(default="support", description="Preset: support | research")
    goal: str = Field(..., min_length=3, max_length=4000)
    context: dict[str, Any] = Field(default_factory=dict)
    async_run: bool = False


class CrewRunResponse(BaseModel):
    crew: str
    goal: str
    used_llm: bool
    steps: list[dict[str, Any]]
    final: str
    task_id: str | None = None
