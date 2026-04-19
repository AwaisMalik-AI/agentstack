"""LLM client with tool-calling support across OpenAI, Anthropic, and Ollama."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
from anthropic import Anthropic
from openai import OpenAI

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@dataclass
class ToolCallSpec:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    content: str | None = None
    tool_calls: list[ToolCallSpec] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    tokens_used: int | None = None
    latency_ms: int | None = None


class LLMClient:
    """Provider-agnostic chat completion with optional OpenAI-style tool definitions."""

    def __init__(
        self,
        provider: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> None:
        s = get_settings()
        self.provider: Literal["openai", "anthropic", "ollama"] = (
            provider or s.LLM_PROVIDER  # type: ignore[assignment]
        )
        self.model = model or s.LLM_MODEL
        self.api_key = api_key if api_key is not None else s.LLM_API_KEY
        self.base_url = base_url if base_url is not None else (s.LLM_BASE_URL or None)

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
    ) -> LLMResponse:
        t0 = time.perf_counter()
        try:
            if self.provider == "openai":
                out = self._openai_chat(messages, tools, temperature)
            elif self.provider == "anthropic":
                out = self._anthropic_chat(messages, tools, temperature)
            else:
                out = self._ollama_chat(messages, tools, temperature)
        except Exception as e:
            logger.exception("LLM chat_completion failed: %s", e)
            raise
        out.latency_ms = int((time.perf_counter() - t0) * 1000)
        return out

    def _openai_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
    ) -> LLMResponse:
        client_kwargs: dict[str, Any] = {}
        if self.api_key:
            client_kwargs["api_key"] = self.api_key
        if self.base_url:
            client_kwargs["base_url"] = self.base_url
        client = OpenAI(**client_kwargs)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        resp = client.chat.completions.create(**kwargs)
        choice = resp.choices[0]
        msg = choice.message
        tool_calls: list[ToolCallSpec] = []
        if getattr(msg, "tool_calls", None):
            for tc in msg.tool_calls:
                args: dict[str, Any] = {}
                if tc.function.arguments:
                    try:
                        args = json.loads(tc.function.arguments)
                    except json.JSONDecodeError:
                        args = {"raw": tc.function.arguments}
                tool_calls.append(
                    ToolCallSpec(id=tc.id, name=tc.function.name, arguments=args),
                )
        tokens = None
        if resp.usage:
            tokens = resp.usage.total_tokens
        return LLMResponse(
            content=msg.content,
            tool_calls=tool_calls,
            raw=resp.model_dump() if hasattr(resp, "model_dump") else {},
            tokens_used=tokens,
        )

    def _anthropic_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
    ) -> LLMResponse:
        if not self.api_key:
            raise ValueError("Anthropic requires LLM_API_KEY")
        client = Anthropic(api_key=self.api_key, base_url=self.base_url) if self.base_url else Anthropic(api_key=self.api_key)
        system = ""
        anth_msgs: list[dict[str, Any]] = []
        for m in messages:
            if m.get("role") == "system":
                system += (m.get("content") or "") + "\n"
            else:
                anth_msgs.append({"role": m["role"], "content": m.get("content") or ""})
        anth_tools: list[dict[str, Any]] = []
        if tools:
            for t in tools:
                fn = t.get("function", t)
                anth_tools.append(
                    {
                        "name": fn["name"],
                        "description": fn.get("description", ""),
                        "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
                    },
                )
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 4096,
            "messages": anth_msgs,
            "temperature": temperature,
        }
        if system.strip():
            kwargs["system"] = system.strip()
        if anth_tools:
            kwargs["tools"] = anth_tools
        resp = client.messages.create(**kwargs)
        tool_calls: list[ToolCallSpec] = []
        text_parts: list[str] = []
        for block in resp.content:
            btype = getattr(block, "type", None)
            if btype == "text":
                text_parts.append(getattr(block, "text", "") or "")
            elif btype == "tool_use":
                tool_calls.append(
                    ToolCallSpec(
                        id=str(getattr(block, "id", "")),
                        name=str(getattr(block, "name", "")),
                        arguments=dict(getattr(block, "input", {}) or {}),
                    ),
                )
        tokens = None
        if getattr(resp, "usage", None):
            tokens = getattr(resp.usage, "input_tokens", 0) + getattr(resp.usage, "output_tokens", 0)
        return LLMResponse(
            content="\n".join(text_parts) if text_parts else None,
            tool_calls=tool_calls,
            raw={},
            tokens_used=tokens,
        )

    def _ollama_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
    ) -> LLMResponse:
        base = (self.base_url or "http://localhost:11434").rstrip("/")
        url = f"{base}/api/chat"
        otools = None
        if tools:
            otools = []
            for t in tools:
                fn = t.get("function", t)
                otools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": fn["name"],
                            "description": fn.get("description", ""),
                            "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
                        },
                    },
                )
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
        }
        if otools:
            body["tools"] = otools
        with httpx.Client(timeout=120.0) as client:
            r = client.post(url, json=body)
            r.raise_for_status()
            data = r.json()
        msg = data.get("message") or {}
        content = msg.get("content")
        tool_calls: list[ToolCallSpec] = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            name = fn.get("name", "")
            args_raw = fn.get("arguments")
            if isinstance(args_raw, str):
                try:
                    args = json.loads(args_raw)
                except json.JSONDecodeError:
                    args = {"raw": args_raw}
            else:
                args = args_raw if isinstance(args_raw, dict) else {}
            tool_calls.append(ToolCallSpec(id=tc.get("id") or name, name=name, arguments=args))
        tokens = data.get("eval_count") or data.get("prompt_eval_count")
        return LLMResponse(content=content, tool_calls=tool_calls, raw=data, tokens_used=tokens)
