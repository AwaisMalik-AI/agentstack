"""Unit checks for tool executor helpers (no DB)."""

import uuid
from unittest.mock import MagicMock

import pytest

from app.models.agent import ToolDefinition, ToolType
from app.services.agents.tool_executor import ToolExecutionError, ToolExecutor


def test_api_call_requires_endpoint():
    ex = ToolExecutor(db=None)
    td = ToolDefinition(
        id=uuid.uuid4(),
        name="t",
        tool_type=ToolType.api_call,
        config={},
        created_by=uuid.uuid4(),
    )
    with pytest.raises(ToolExecutionError, match="endpoint"):
        ex.execute(td, {})


def test_database_query_requires_select():
    ex = ToolExecutor(db=MagicMock())
    td = ToolDefinition(
        id=uuid.uuid4(),
        name="t",
        tool_type=ToolType.database_query,
        config={"sql": "DELETE FROM users"},
        created_by=uuid.uuid4(),
    )
    with pytest.raises(ToolExecutionError, match="read-only"):
        ex.execute(td, {})
