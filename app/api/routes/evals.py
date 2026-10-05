from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.deps import get_current_user
from app.models.user import User
from app.services.trace_eval import score_trace

router = APIRouter(prefix="/evals", tags=["evals"])


class TraceEvalRequest(BaseModel):
    steps: list[dict[str, Any]] = Field(default_factory=list)
    final: str = ""


@router.post("/trace")
def eval_trace(body: TraceEvalRequest, _: Annotated[User, Depends(get_current_user)]) -> dict[str, Any]:
    return {"kind": "trace_eval", **score_trace(body.steps, body.final)}
