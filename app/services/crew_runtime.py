"""Crew-style multi-agent runtime with shared memory and optional LLM calls."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import get_settings


@dataclass
class AgentSpec:
    name: str
    role: str
    goal: str
    instructions: str


@dataclass
class CrewResult:
    crew: str
    goal: str
    used_llm: bool
    steps: list[dict[str, Any]] = field(default_factory=list)
    final: str = ""
    handoff_memory: list[str] = field(default_factory=list)


PRESETS: dict[str, list[AgentSpec]] = {
    "support": [
        AgentSpec("triage", "Triage", "Classify intent and urgency", "Extract intent, urgency, and missing facts."),
        AgentSpec("resolver", "Resolver", "Draft a resolution", "Propose a concrete next action and reply."),
        AgentSpec("qa", "Quality", "Gate the reply", "Check tone, policy, and completeness. Improve if needed."),
    ],
    "research": [
        AgentSpec("scout", "Researcher", "Gather facts", "List assumptions, unknowns, and the strongest evidence."),
        AgentSpec("analyst", "Analyst", "Synthesize", "Turn notes into a structured recommendation."),
        AgentSpec("critic", "Critic", "Stress-test", "Call out risks, missing data, and a safer alternative."),
    ],
}


def _llm_complete(system: str, user: str) -> str | None:
    try:
        s = get_settings()
    except Exception:
        return None
    if not s.LLM_API_KEY:
        return None
    try:
        headers = {"Authorization": f"Bearer {s.LLM_API_KEY}", "Content-Type": "application/json"}
        url = (s.LLM_BASE_URL or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
        payload = {
            "model": s.LLM_MODEL,
            "temperature": 0.3,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]
    except Exception:
        return None


def _fallback(agent: AgentSpec, goal: str, memory: list[str]) -> str:
    prior = memory[-1] if memory else "none"
    return (
        f"[{agent.role}] {agent.goal}. Task: {goal[:240]}. "
        f"Prior handoff: {prior[:180]}. "
        f"Output: structured notes + recommended next step."
    )


class CrewRuntime:
    def run(self, crew: str, goal: str, context: dict[str, Any] | None = None) -> CrewResult:
        agents = PRESETS.get(crew) or PRESETS["research"]
        ctx = context or {}
        memory: list[str] = []
        steps: list[dict[str, Any]] = []
        used_llm = False
        for agent in agents:
            prompt = (
                f"Goal: {goal}\nContext: {ctx}\nShared memory:\n"
                + "\n".join(f"- {m}" for m in memory)
            )
            text = _llm_complete(
                f"You are {agent.name} ({agent.role}). {agent.instructions}",
                prompt,
            )
            if text:
                used_llm = True
            else:
                text = _fallback(agent, goal, memory)
            memory.append(f"{agent.name}: {text}")
            steps.append({"agent": agent.name, "role": agent.role, "output": text})
        return CrewResult(
            crew=crew if crew in PRESETS else "research",
            goal=goal,
            used_llm=used_llm,
            steps=steps,
            final=steps[-1]["output"] if steps else "",
            handoff_memory=memory,
        )
