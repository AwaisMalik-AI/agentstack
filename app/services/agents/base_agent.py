"""ReAct-style agent: think -> tool call -> observe until answer or max iterations."""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.agent import AgentDefinition, ExecutionTrace, ToolDefinition, TraceAction
from app.services.agents.tool_executor import ToolExecutor, ToolExecutionError
from app.services.context_manager import ContextManager
from app.services.llm_client import LLMClient

logger = logging.getLogger(__name__)


@dataclass
class AgentResult:
    output: dict[str, Any]
    messages: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    iterations: int = 0


class BaseAgent:
    def __init__(
        self,
        definition: AgentDefinition,
        tools: list[ToolDefinition],
        db: Session,
        execution_session_id: uuid.UUID,
    ) -> None:
        self.definition = definition
        self.tools = {t.name: t for t in tools}
        self.db = db
        self.execution_session_id = execution_session_id
        self._step = 0
        self.tool_executor = ToolExecutor(db=db)
        self.llm = LLMClient(
            provider=definition.llm_provider,
            model=definition.llm_model,
        )

    def _next_step(self) -> int:
        self._step += 1
        return self._step

    def _trace(
        self,
        agent_name: str,
        action: TraceAction,
        content: str | None = None,
        tool_name: str | None = None,
        tool_input: dict[str, Any] | None = None,
        tool_output: dict[str, Any] | None = None,
        tokens_used: int | None = None,
        latency_ms: int | None = None,
    ) -> None:
        row = ExecutionTrace(
            session_id=self.execution_session_id,
            agent_name=agent_name,
            step_index=self._next_step(),
            action=action,
            content=content,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_output=tool_output,
            tokens_used=tokens_used,
            latency_ms=latency_ms,
        )
        self.db.add(row)
        self.db.flush()

    def _openai_style_tools(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name in self.definition.tools or []:
            t = self.tools.get(name)
            if not t:
                continue
            params = t.input_schema or {"type": "object", "properties": {}}
            out.append(
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description or t.name,
                        "parameters": params,
                    },
                },
            )
        return out

    def _think(
        self,
        messages: list[dict[str, Any]],
        tools_available: list[dict[str, Any]],
    ) -> tuple[str | None, list[Any], int | None, int | None]:
        t0 = time.perf_counter()
        resp = self.llm.chat_completion(
            messages,
            tools=tools_available if tools_available else None,
            temperature=self.definition.temperature,
        )
        lat = int((time.perf_counter() - t0) * 1000)
        return resp.content, resp.tool_calls, resp.tokens_used, lat

    def _execute_tool(self, tool_name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
        tdef = self.tools.get(tool_name)
        if not tdef:
            return {"error": f"Unknown tool: {tool_name}"}
        try:
            return self.tool_executor.execute(tdef, tool_input)
        except ToolExecutionError as e:
            return {"error": str(e)}

    def execute(
        self,
        input_data: dict[str, Any],
        shared_context: dict[str, Any],
        session_id: uuid.UUID,
        on_iteration: Callable[[int], None] | None = None,
    ) -> AgentResult:
        """Run ReAct loop; session_id must match the execution session for context writes."""
        settings = get_settings()
        max_wall = settings.MAX_AGENT_EXECUTION_TIME
        wall_start = time.perf_counter()
        ctx_mgr = ContextManager(self.db, session_id)
        agent_name = self.definition.name
        tools_available = self._openai_style_tools()
        system = self.definition.system_prompt
        user_payload = {"input": input_data, "shared_context": shared_context}
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user_payload, default=str)},
        ]
        iterations = 0
        final_text: str | None = None

        while iterations < self.definition.max_iterations:
            if time.perf_counter() - wall_start > max_wall:
                self._trace(agent_name, TraceAction.error, content="Agent timed out (wall clock)")
                return AgentResult(
                    output={"error": "timed_out"},
                    messages=messages,
                    error="timed_out",
                    iterations=iterations,
                )
            iterations += 1
            if on_iteration:
                on_iteration(iterations)

            content, tool_calls, tokens, think_lat = self._think(messages, tools_available)
            self._trace(
                agent_name,
                TraceAction.think,
                content=content or (json.dumps([tc.name for tc in tool_calls]) if tool_calls else None),
                tokens_used=tokens,
                latency_ms=think_lat,
            )

            if tool_calls:
                for tc in tool_calls:
                    self._trace(
                        agent_name,
                        TraceAction.tool_call,
                        tool_name=tc.name,
                        tool_input=tc.arguments,
                    )
                    t0 = time.perf_counter()
                    out = self._execute_tool(tc.name, tc.arguments)
                    tool_lat = int((time.perf_counter() - t0) * 1000)
                    self._trace(
                        agent_name,
                        TraceAction.tool_result,
                        tool_name=tc.name,
                        tool_output=out,
                        latency_ms=tool_lat,
                    )
                    messages.append(
                        {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": tc.id,
                                    "type": "function",
                                    "function": {
                                        "name": tc.name,
                                        "arguments": json.dumps(tc.arguments),
                                    },
                                },
                            ],
                        },
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": json.dumps(out, default=str),
                        },
                    )
                continue

            final_text = content
            break

        if final_text is None:
            self._trace(agent_name, TraceAction.error, content="Max iterations without final answer")
            return AgentResult(
                output={"error": "max_iterations"},
                messages=messages,
                error="max_iterations",
                iterations=iterations,
            )

        self._trace(agent_name, TraceAction.response, content=final_text)
        result_payload: dict[str, Any] = {"text": final_text}
        try:
            parsed = json.loads(final_text)
            if isinstance(parsed, dict):
                result_payload = parsed
        except json.JSONDecodeError:
            pass
        ctx_mgr.merge({"last_agent_output": result_payload}, agent_name)
        return AgentResult(output=result_payload, messages=messages, iterations=iterations)
