"""Small helpers for JSON-bearing LLM outputs."""

from __future__ import annotations

import json
import re
from typing import Any

from app.services.llm_client import LLMClient


def extract_json_object(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise ValueError("empty")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        raise ValueError("no json object")
    return json.loads(m.group(0))


def complete_text(
    system: str,
    user: str,
    *,
    conversation_history: list[dict[str, str]] | None = None,
    temperature: float = 0.3,
) -> str:
    llm = LLMClient()
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    hist = conversation_history or []
    for h in hist[-12:]:
        messages.append({"role": h["role"], "content": h.get("content") or ""})
    messages.append({"role": "user", "content": user})
    resp = llm.chat_completion(messages, tools=None, temperature=temperature)
    return (resp.content or "").strip()
