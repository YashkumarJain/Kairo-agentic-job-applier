from h import *
import asyncio, traceback
from mcp.client.client import Client
async def go():
    async with Client(U + "/tools/mcp") as c:
        lt = await c.list_tools(); tl = getattr(lt, "tools", lt)
        print("TOOLS", [t.name for t in tl])
        for name, args in [("knowledge_search", {"query": "CPT OPT sponsorship internship"}), ("search_jobs", {"companies": ["NVIDIA"], "limit": 3})]:
            try:
                res = await c.call_tool(name, args)
                print(name, "is_error", res.is_error, "".join(getattr(x, "text", "") for x in res.content)[:300])
            except Exception as e:
                print(name, "EXC", type(e).__name__, getattr(e, "message", str(e))[:300], getattr(e, "data", None))
asyncio.run(go())
