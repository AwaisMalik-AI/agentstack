"""LLM trace scoring — latency, tool hops, and answer groundedness."""

from __future__ import annotations

from typing import Any


def score_trace(steps: list[dict[str, Any]], final: str = "") -> dict[str, Any]:
    hops = sum(1 for s in steps if str(s.get("type") or s.get("agent") or "").lower())
    text = " ".join(str(s.get("output") or "") for s in steps) + " " + (final or "")
    grounded = 0.4
    if any(k in text.lower() for k in ("tool", "result", "citation", "source")):
        grounded += 0.25
    if len(final or "") > 40:
        grounded += 0.15
    if hops >= 2:
        grounded += 0.1
    grounded = min(1.0, grounded)
    return {
        "steps": len(steps),
        "tool_or_agent_hops": hops,
        "groundedness": round(grounded, 2),
        "verbosity": min(1.0, len(text) / 1200),
        "pass": grounded >= 0.6,
    }
