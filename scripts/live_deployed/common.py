import asyncio, json, os, sys, time
from playwright.async_api import async_playwright
U = "https://jarvis-v2-663769790521.us-west1.run.app"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "docs/eval/ui_live")
def state_path(name): return os.path.join(os.path.dirname(os.path.abspath(__file__)), f".state_{name}.json")
async def open_page(p, name, fresh=False):
    b = await p.chromium.launch(args=["--no-sandbox"])
    sp = state_path(name)
    ctx = await b.new_context(viewport={"width": 1500, "height": 950}, storage_state=None if fresh or not os.path.exists(sp) else sp)
    pg = await ctx.new_page(); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    return b, ctx, pg, errs
async def save(ctx, name): await ctx.storage_state(path=state_path(name))
async def columns(pg):
    out = []
    for c in await pg.locator("#jobboard .column").all():
        out.append((await c.locator("h3").inner_text(), await c.locator(".count").inner_text()))
    return out
def log(*a): print(*a, flush=True)
