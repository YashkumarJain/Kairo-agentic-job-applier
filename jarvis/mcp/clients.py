"""MCP clients used by the agents, with a trace record for every call.

- tavily       : Tavily Remote MCP (Streamable HTTP), key passed as the `tavilyApiKey` query parameter.
- career-tools : the Jarvis MCP server. In the deployed app it is reached over Streamable HTTP at
                 http://127.0.0.1:$PORT/tools/mcp (real MCP traffic, same path an external client uses);
                 when that is not reachable (unit tests, scripts) the in-memory MCP transport is used.
Keys are never logged: traces record the server, tool, argument names and timing only.
"""
from __future__ import annotations

import asyncio
import json
import os
import time

from mcp.client.client import Client

TAVILY_URL = "https://mcp.tavily.com/mcp/?tavilyApiKey={key}"
TAVILY_LIMITS = {"tavily_search": {"max_results": 6, "search_depth": "basic"},
                 "tavily_extract": {"extract_depth": "basic", "format": "markdown"}}


def _target(server: str):
    if server == "tavily":
        key = os.environ.get("TAVILY_API_KEY", "")
        if not key:
            raise RuntimeError("TAVILY_API_KEY not configured")
        return TAVILY_URL.format(key=key)
    if os.environ.get("CAREER_MCP_URL"):
        return os.environ["CAREER_MCP_URL"]
    from jarvis.mcp.career_server import server as local
    return local


def _parse(result) -> object:
    texts = [c.text for c in (result.content or []) if getattr(c, "type", "") == "text"]
    joined = "\n".join(texts)
    try:
        return json.loads(joined)
    except ValueError:
        return joined


async def call(server: str, tool: str, args: dict, agent: str, trace: list, timeout: float = 60) -> object:
    """Call one MCP tool; append a trace record {'type':'mcp_tool_call', ...}. Raises on failure (callers decide)."""
    if server == "tavily":
        args = {**args, **{k: v for k, v in TAVILY_LIMITS.get(tool, {}).items() if k not in args}}
    rec = {"type": "mcp_tool_call", "agent": agent, "server": server, "tool": tool, "args": sorted(args),
           "transport": "streamable-http" if server == "tavily" or os.environ.get("CAREER_MCP_URL") else "in-memory"}
    t0 = time.perf_counter()
    try:
        async def _go():
            async with Client(_target(server)) as c:
                return await c.call_tool(tool, args)
        res = await asyncio.wait_for(_go(), timeout)       # asyncio.timeout() needs Python 3.11
        if res.is_error:
            raise RuntimeError(f"tool error: {_parse(res)!s:.200}")
        out = _parse(res)
        rec.update(status="ok", elapsed_s=round(time.perf_counter() - t0, 3))
        return out
    except Exception as e:
        rec.update(status="error", error=f"{type(e).__name__}: {str(e)[:160]}", elapsed_s=round(time.perf_counter() - t0, 3))
        raise
    finally:
        trace.append(rec)
