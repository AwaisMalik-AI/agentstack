"""Execute tool definitions: API, read-only SQL, restricted code, search, file ops."""

from __future__ import annotations

import ast
import json
import logging
import re
from typing import Any

import httpx
from RestrictedPython import compile_restricted
from RestrictedPython.Guards import safe_builtins
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.agent import ToolDefinition, ToolType

logger = logging.getLogger(__name__)

_SELECT_ONLY = re.compile(
    r"^\s*(WITH\s+[\s\S]+)?SELECT\s+[\s\S]+$",
    re.IGNORECASE | re.DOTALL,
)


class ToolExecutionError(Exception):
    pass


class ToolExecutor:
    def __init__(self, db: Session | None = None) -> None:
        self.db = db

    def execute(self, tool_definition: ToolDefinition, input_data: dict[str, Any]) -> dict[str, Any]:
        settings = get_settings()
        last_err: Exception | None = None
        for attempt in range(settings.MAX_TOOL_RETRIES + 1):
            try:
                return self._dispatch(tool_definition, input_data)
            except Exception as e:
                last_err = e
                logger.warning("Tool %s attempt %s failed: %s", tool_definition.name, attempt, e)
        raise ToolExecutionError(str(last_err)) from last_err

    def _dispatch(self, tool_definition: ToolDefinition, input_data: dict[str, Any]) -> dict[str, Any]:
        cfg = tool_definition.config or {}
        tt = tool_definition.tool_type
        if tt == ToolType.api_call:
            return self._api_call(cfg, input_data)
        if tt == ToolType.database_query:
            return self._database_query(cfg, input_data)
        if tt == ToolType.code_execution:
            return self._code_execution(cfg, input_data)
        if tt == ToolType.search:
            return self._search(cfg, input_data)
        if tt == ToolType.file_operation:
            return self._file_operation(cfg, input_data)
        if tt == ToolType.custom:
            return {"echo": input_data, "message": "custom tool — implement via worker extension"}
        raise ToolExecutionError(f"Unsupported tool_type: {tt}")

    def _api_call(self, config: dict[str, Any], input_data: dict[str, Any]) -> dict[str, Any]:
        url = config.get("endpoint") or config.get("url")
        if not url:
            raise ToolExecutionError("api_call requires config.endpoint or url")
        method = (config.get("method") or "GET").upper()
        headers = dict(config.get("headers") or {})
        params = dict(config.get("params") or {})
        body = input_data if config.get("body_from_input") else config.get("body")
        timeout = float(config.get("timeout_seconds", 30))
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            if method == "GET":
                r = client.request(method, url, headers=headers, params={**params, **input_data})
            else:
                r = client.request(method, url, headers=headers, params=params, json=body or input_data)
        ct = r.headers.get("content-type", "")
        if "application/json" in ct:
            try:
                data = r.json()
            except json.JSONDecodeError:
                data = {"text": r.text}
        else:
            data = {"text": r.text}
        return {"status_code": r.status_code, "data": data}

    def _database_query(self, config: dict[str, Any], input_data: dict[str, Any]) -> dict[str, Any]:
        if self.db is None:
            raise ToolExecutionError("database_query requires database session")
        sql_template = config.get("sql") or input_data.get("sql")
        if not sql_template or not isinstance(sql_template, str):
            raise ToolExecutionError("database_query requires config.sql or input_data.sql")
        sql = sql_template.strip()
        if not _SELECT_ONLY.match(sql):
            raise ToolExecutionError("Only read-only SELECT queries are allowed")
        bind = dict(config.get("bind") or {})
        bind.update({k: v for k, v in input_data.items() if k != "sql"})
        result = self.db.execute(text(sql), bind)
        rows = [dict(row._mapping) for row in result.mappings().fetchmany(config.get("max_rows", 500))]
        return {"rows": rows, "count": len(rows)}

    def _code_execution(self, config: dict[str, Any], input_data: dict[str, Any]) -> dict[str, Any]:
        code = config.get("code") or input_data.get("code")
        if not code or not isinstance(code, str):
            raise ToolExecutionError("code_execution requires config.code or input_data.code")
        byte_code = compile_restricted(code, "<tool>", "eval")
        if byte_code is None:
            raise ToolExecutionError("Code failed restricted compile")
        g = {
            "__builtins__": safe_builtins,
            "input_data": input_data,
            "json": json,
        }
        try:
            out = eval(byte_code, g, {})  # noqa: S307 — restricted eval
        except Exception as e:
            raise ToolExecutionError(f"Execution error: {e}") from e
        return {"result": out}

    def _search(self, config: dict[str, Any], input_data: dict[str, Any]) -> dict[str, Any]:
        mode = config.get("mode", "internal")
        query = input_data.get("query") or config.get("query") or ""
        if mode == "web":
            url = config.get("search_url", "https://api.duckduckgo.com/")
            params = {"q": query, "format": "json"}
            with httpx.Client(timeout=20.0) as client:
                r = client.get(url, params=params)
                r.raise_for_status()
                return {"source": "web", "raw": r.json() if r.headers.get("content-type", "").startswith("application/json") else {"text": r.text}}
        # internal: scan JSON documents in config
        docs = config.get("documents") or []
        q = str(query).lower()
        hits = [d for d in docs if q in json.dumps(d).lower()]
        return {"source": "internal", "hits": hits[: int(config.get("max_hits", 20))]}

    def _file_operation(self, config: dict[str, Any], input_data: dict[str, Any]) -> dict[str, Any]:
        import os

        op = (config.get("operation") or input_data.get("operation") or "read").lower()
        allowed_root = os.path.abspath(config.get("allowed_root") or os.getcwd())
        rel = config.get("path") or input_data.get("path")
        if not rel:
            raise ToolExecutionError("file_operation requires path")
        path = os.path.abspath(os.path.join(allowed_root, rel))
        if not path.startswith(allowed_root):
            raise ToolExecutionError("Path escapes allowed_root")
        if op == "read":
            with open(path, encoding=config.get("encoding", "utf-8")) as f:
                content = f.read(int(config.get("max_bytes", 1_000_000)))
            return {"content": content, "path": path}
        if op == "write":
            content = input_data.get("content", "")
            if config.get("dry_run"):
                return {"dry_run": True, "would_write_bytes": len(str(content))}
            with open(path, "w", encoding=config.get("encoding", "utf-8")) as f:
                f.write(str(content))
            return {"written": True, "path": path}
        raise ToolExecutionError(f"Unknown file operation: {op}")


def safe_eval_expression(expr: str, root: dict[str, Any]) -> Any:
    """Evaluate a simple comparison expression for conditional routing (no calls)."""
    tree = ast.parse(expr, mode="eval")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Call, ast.Lambda, ast.AsyncFunctionDef, ast.FunctionDef)):
            raise ValueError("Disallowed expression")
    return eval(compile(tree, "<cond>", "eval"), {"__builtins__": {}}, root)  # noqa: S307
