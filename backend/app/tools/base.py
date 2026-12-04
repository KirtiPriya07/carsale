"""ToolRegistry (CLAUDE.md rule 5): Pydantic args -> JSON schema; server-side validation; typed results.

A tool returns ToolResult(model_view, ui_actions, events):
- model_view: compact dict sent back to the LLM (<= ~600 tokens, rule 8)
- ui_actions: protocol payloads for the screen (the LLM never emits UI directly, rule 4)
- events: domain events for persistence/admin (profile updates, leads, demand gaps)
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.session import SessionAggregate
from app.usage.metered import MeteredClient


class ToolError(Exception):
    """Expected, user-correctable failure. Message goes back to the model so it can self-correct."""


@dataclass
class ToolContext:
    db: AsyncSession
    agg: SessionAggregate
    metered: MeteredClient
    semantic_enabled: bool = True
    tool_call_id: str = ""
    buyer_lines: list[str] = field(default_factory=list)  # what the buyer said or typed, oldest first
    ava_said: str = ""  # the assistant's line the latest buyer message answered


@dataclass
class ToolResult:
    model_view: dict[str, Any]
    ui_actions: list[BaseModel] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    trace: dict[str, Any] = field(default_factory=dict)


Handler = Callable[[ToolContext, Any], Awaitable[ToolResult]]


@dataclass
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    handler: Handler


@dataclass
class ToolOutcome:
    name: str
    ok: bool
    output: dict[str, Any]
    result: ToolResult | None
    error: str | None
    latency_ms: int
    args: dict[str, Any]


def _clean_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Drop pydantic 'title' noise (tokens) and inline nothing else; Realtime accepts standard JSON schema."""
    if isinstance(schema, dict):
        return {k: _clean_schema(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_clean_schema(v) for v in schema]
    return schema


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, name: str, description: str, args_model: type[BaseModel]) -> Callable[[Handler], Handler]:
        def deco(fn: Handler) -> Handler:
            if name in self._tools:
                raise ValueError(f"duplicate tool {name}")
            self._tools[name] = ToolSpec(name, description, args_model, fn)
            return fn
        return deco

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def realtime_definitions(self) -> list[dict[str, Any]]:
        """Byte-stable (sorted) definitions -> prompt-cache friendly (CLAUDE.md rule 9)."""
        return [
            {"type": "function", "name": s.name, "description": s.description,
             "parameters": _clean_schema(s.args_model.model_json_schema())}
            for s in sorted(self._tools.values(), key=lambda s: s.name)
        ]

    async def run(self, name: str, raw_args: str | dict[str, Any], ctx: ToolContext) -> ToolOutcome:
        t0 = time.perf_counter()
        spec = self._tools.get(name)
        args: dict[str, Any] = {}
        try:
            if spec is None:
                raise ToolError(f"Unknown tool '{name}'. Available: {', '.join(self.names)}")
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            # Realtime models send explicit nulls for optional params ("fuel": null). Treat null as "omitted"
            # (found in the first real E2E run: 2 wasted tool turns).
            args = strip_nulls(args)
            parsed = spec.args_model.model_validate(args)
            result = await spec.handler(ctx, parsed)
            return ToolOutcome(name, True, result.model_view, result, None, _ms(t0), args)
        except ValidationError as e:
            msg = "Invalid arguments: " + "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()[:5])
            return ToolOutcome(name, False, {"error": msg}, None, msg, _ms(t0), args)
        except (ToolError, json.JSONDecodeError) as e:
            return ToolOutcome(name, False, {"error": str(e)}, None, str(e), _ms(t0), args)


def strip_nulls(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: strip_nulls(x) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [strip_nulls(x) for x in v if x is not None]
    return v


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


registry = ToolRegistry()
