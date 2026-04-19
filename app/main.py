"""AgentStack — FastAPI entrypoint."""

import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from app import __version__
from app.api.routes import (
    agents,
    auth,
    conversations,
    crm,
    executions,
    knowledge,
    monitoring,
    orchestrations,
    tickets,
    tools,
)
from app.core.config import get_settings
from app.core.database import Base, engine

logging.basicConfig(level=get_settings().LOG_LEVEL)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    logger.info("Database metadata ensured (create_all). Use Alembic in production migrations.")
    yield


app = FastAPI(
    title="AgentStack",
    description=(
        "Production multi-agent orchestration framework (agents, tools, orchestration, ReAct, tracing) "
        "with a built-in AI customer support use case: conversations, RAG knowledge, CRM, tickets, "
        "Celery follow-ups, and a supervisor quality gate."
    ),
    version=__version__,
    lifespan=lifespan,
)

api = APIRouter(prefix="/api")
api.include_router(auth.router)
api.include_router(agents.router)
api.include_router(tools.router)
api.include_router(orchestrations.router)
api.include_router(executions.router)
api.include_router(monitoring.router)
api.include_router(conversations.router)
api.include_router(knowledge.router)
api.include_router(tickets.router)
api.include_router(crm.router)

app.include_router(api)


@app.get("/")
def root() -> dict:
    return {
        "service": "AgentStack",
        "version": __version__,
        "docs": "/docs",
        "api": "/api",
        "use_cases": ["multi_agent_orchestration", "ai_customer_support"],
    }
