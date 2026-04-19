"""Orchestration flows: sequential, parallel, router (LLM), conditional rules."""

from __future__ import annotations

import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.agent import AgentDefinition, ExecutionStatus, ExecutionSession, Orchestration, ToolDefinition
from app.services.agents.base_agent import AgentResult, BaseAgent
from app.services.context_manager import ContextManager
from app.services.llm_client import LLMClient

logger = logging.getLogger(__name__)


def _get_nested(data: dict[str, Any], path: str) -> Any:
    cur: Any = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _load_tools_for_agent(db: Session, agent: AgentDefinition) -> list[ToolDefinition]:
    names = list(agent.tools or [])
    if not names:
        return []
    rows = (
        db.query(ToolDefinition)
        .filter(ToolDefinition.name.in_(names), ToolDefinition.is_active.is_(True))
        .all()
    )
    by_name = {t.name: t for t in rows}
    return [by_name[n] for n in names if n in by_name]


class Orchestrator:
    def __init__(self, db: Session) -> None:
        self.db = db

    def run_sequential(
        self,
        agent_entries: list[dict[str, Any]],
        input_data: dict[str, Any],
        context: ContextManager,
        session_id: uuid.UUID,
    ) -> dict[str, Any]:
        sorted_entries = sorted(agent_entries, key=lambda x: x.get("order", 0))
        current: dict[str, Any] = dict(input_data)
        outputs: dict[str, Any] = {}
        for entry in sorted_entries:
            aid = entry.get("agent_id")
            if not aid:
                continue
            agent_def = self.db.get(AgentDefinition, uuid.UUID(str(aid)))
            if not agent_def or not agent_def.is_active:
                continue
            tools = _load_tools_for_agent(self.db, agent_def)
            ba = BaseAgent(agent_def, tools, self.db, session_id)
            shared = context.get_all()
            res = ba.execute(current, shared, session_id)
            outputs[agent_def.name] = res.output
            current = {"previous_output": res.output, "original_input": input_data}
        return {"mode": "sequential", "outputs": outputs, "final": current}

    def run_parallel(
        self,
        agent_entries: list[dict[str, Any]],
        input_data: dict[str, Any],
        context: ContextManager,
        session_id: uuid.UUID,
    ) -> dict[str, Any]:
        results: dict[str, Any] = {}
        shared_snapshot = context.get_all()

        def run_one(entry: dict[str, Any]) -> tuple[str, AgentResult]:
            from app.core.database import SessionLocal

            aid = entry.get("agent_id")
            role = entry.get("role", "worker")
            if not aid:
                return role, AgentResult(output={"error": "missing agent_id"})
            thread_db = SessionLocal()
            try:
                agent_def = thread_db.get(AgentDefinition, uuid.UUID(str(aid)))
                if not agent_def or not agent_def.is_active:
                    return role, AgentResult(output={"error": "agent not found or inactive"})
                tools = _load_tools_for_agent(thread_db, agent_def)
                ba = BaseAgent(agent_def, tools, thread_db, session_id)
                res = ba.execute(dict(input_data), dict(shared_snapshot), session_id)
                thread_db.commit()
                return agent_def.name, res
            finally:
                thread_db.close()

        with ThreadPoolExecutor(max_workers=min(8, max(1, len(agent_entries)))) as ex:
            futures = {ex.submit(run_one, e): e for e in agent_entries}
            for fut in as_completed(futures):
                name, res = fut.result()
                results[name] = res.output
        context.merge({"parallel_outputs": results}, "orchestrator")
        self.db.commit()
        return {"mode": "parallel", "outputs": results}

    def run_router(
        self,
        agent_entries: list[dict[str, Any]],
        input_data: dict[str, Any],
        context: ContextManager,
        session_id: uuid.UUID,
        routing_config: dict[str, Any] | None,
    ) -> dict[str, Any]:
        rc = routing_config or {}
        llm = LLMClient()
        agent_ids = [str(e.get("agent_id")) for e in agent_entries if e.get("agent_id")]
        sys_prompt = rc.get(
            "system_prompt",
            "You route the user request to exactly one agent. Reply with JSON only: {\"agent_id\": \"<uuid>\"} "
            f"chosen from: {agent_ids}",
        )
        messages = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(input_data, default=str)},
        ]
        resp = llm.chat_completion(messages, tools=None, temperature=0.2)
        text = resp.content or "{}"
        chosen: str | None = None
        try:
            obj = json.loads(text)
            chosen = obj.get("agent_id")
        except json.JSONDecodeError:
            for aid in agent_ids:
                if aid in text:
                    chosen = aid
                    break
        if not chosen:
            return {"mode": "router", "error": "could_not_route", "raw": text}
        agent_def = self.db.get(AgentDefinition, uuid.UUID(str(chosen)))
        if not agent_def:
            return {"mode": "router", "error": "agent_not_found", "chosen": chosen}
        tools = _load_tools_for_agent(self.db, agent_def)
        ba = BaseAgent(agent_def, tools, self.db, session_id)
        res = ba.execute(input_data, context.get_all(), session_id)
        return {"mode": "router", "routed_to": str(chosen), "output": res.output}

    def run_conditional_with_rules(
        self,
        agent_entries: list[dict[str, Any]],
        input_data: dict[str, Any],
        context: ContextManager,
        session_id: uuid.UUID,
        rules: list[dict[str, Any]],
    ) -> dict[str, Any]:
        for rule in rules:
            aid = rule.get("agent_id")
            field = rule.get("field")
            equals = rule.get("equals")
            if field is not None and "equals" in rule and aid:
                val = _get_nested(input_data, str(field)) if "." in str(field) else input_data.get(field)
                if val == equals:
                    agent_def = self.db.get(AgentDefinition, uuid.UUID(str(aid)))
                    if agent_def and agent_def.is_active:
                        tools = _load_tools_for_agent(self.db, agent_def)
                        ba = BaseAgent(agent_def, tools, self.db, session_id)
                        res = ba.execute(input_data, context.get_all(), session_id)
                        return {
                            "mode": "conditional",
                            "matched": "field",
                            "agent_id": str(aid),
                            "output": res.output,
                        }
        if agent_entries:
            first = agent_entries[0]
            aid = first.get("agent_id")
            if aid:
                agent_def = self.db.get(AgentDefinition, uuid.UUID(str(aid)))
                if agent_def and agent_def.is_active:
                    tools = _load_tools_for_agent(self.db, agent_def)
                    ba = BaseAgent(agent_def, tools, self.db, session_id)
                    res = ba.execute(input_data, context.get_all(), session_id)
                    return {
                        "mode": "conditional",
                        "matched": "default_first",
                        "output": res.output,
                    }
        return {"mode": "conditional", "error": "no_agent_matched"}

    def execute_flow(
        self,
        orchestration: Orchestration,
        input_data: dict[str, Any],
        session_id: uuid.UUID,
    ) -> dict[str, Any]:
        ctx = ContextManager(self.db, session_id)
        agents_raw = orchestration.agents or []
        if orchestration.shared_context_schema:
            ctx.merge({"_schema": orchestration.shared_context_schema}, "orchestrator")
        ft = orchestration.flow_type.value if hasattr(orchestration.flow_type, "value") else str(orchestration.flow_type)
        if ft == "sequential":
            return self.run_sequential(agents_raw, input_data, ctx, session_id)
        if ft == "parallel":
            return self.run_parallel(agents_raw, input_data, ctx, session_id)
        if ft == "router":
            return self.run_router(
                agents_raw,
                input_data,
                ctx,
                session_id,
                orchestration.routing_config,
            )
        if ft == "conditional":
            rules = (orchestration.routing_config or {}).get("rules") or []
            return self.run_conditional_with_rules(
                agents_raw,
                input_data,
                ctx,
                session_id,
                rules,
            )
        return {"error": f"unknown flow_type: {ft}"}

    def execute(
        self,
        orchestration: Orchestration,
        input_data: dict[str, Any],
        session_id: uuid.UUID,
    ) -> dict[str, Any]:
        """Dispatch orchestration by `flow_type` (alias for `execute_flow`)."""
        return self.execute_flow(orchestration, input_data, session_id)


def run_execution_session(db: Session, session_id: uuid.UUID) -> None:
    """Load session, run single agent or orchestration, update status and output."""
    import time

    sess = db.get(ExecutionSession, session_id)
    if not sess:
        logger.error("Session %s not found", session_id)
        return
    sess.status = ExecutionStatus.running
    db.commit()
    t0 = time.perf_counter()
    try:
        if sess.single_agent_id:
            agent_def = db.get(AgentDefinition, sess.single_agent_id)
            if not agent_def:
                raise ValueError("Agent not found")
            tools = _load_tools_for_agent(db, agent_def)
            ba = BaseAgent(agent_def, tools, db, session_id)
            ctx = ContextManager(db, session_id)
            res = ba.execute(sess.input_data or {}, ctx.get_all(), session_id)
            sess.output = res.output
            if res.error:
                sess.status = ExecutionStatus.failed
                sess.error_message = res.error
            else:
                sess.status = ExecutionStatus.completed
        elif sess.orchestration_id:
            orch = db.get(Orchestration, sess.orchestration_id)
            if not orch:
                raise ValueError("Orchestration not found")
            runner = Orchestrator(db)
            out = runner.execute(orch, sess.input_data or {}, session_id)
            sess.output = out
            if out.get("error"):
                sess.status = ExecutionStatus.failed
                sess.error_message = str(out.get("error"))
            else:
                sess.status = ExecutionStatus.completed
        else:
            raise ValueError("Session has neither single_agent_id nor orchestration_id")
    except Exception as e:
        logger.exception("Execution failed: %s", e)
        sess.status = ExecutionStatus.failed
        sess.error_message = str(e)
    finally:
        sess.execution_time_ms = int((time.perf_counter() - t0) * 1000)
        sess.completed_at = datetime.now(timezone.utc)
        db.commit()
