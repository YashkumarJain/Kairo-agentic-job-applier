from common import *
# python s2_analyze.py <state> <title substring|first-unread|first-pending> <tag>
async def main():
    name, pick, tag = sys.argv[1], sys.argv[2], sys.argv[3]
    async with async_playwright() as p:
        b, ctx, pg, errs = await open_page(p, name)
        await pg.goto(U); await pg.wait_for_timeout(2000)
        await pg.click(".view-tab[data-v=jobs]"); await pg.wait_for_timeout(2500)
        log("columns before:", await columns(pg)); log("summary:", await pg.inner_text("#boardsummary"))
        cards = pg.locator("#jobboard .column:has(h3:text-is(\"Pending Analysis\"))").locator("article")
        n = await cards.count(); target = None
        for i in range(n):
            c = cards.nth(i); t = await c.locator("h4").inner_text(); s = await c.locator(".state").inner_text()
            if (pick == "first-unread" and "not read" in s) or (pick == "first-pending" and "not read" not in s) or (pick not in ("first-unread", "first-pending") and pick.lower() in t.lower()):
                target = c; break
        if target is None:
            log("no card for", pick, "| first column cards:", n); await b.close(); return
        title = await target.locator("h4").inner_text(); state = await target.locator(".state").inner_text()
        log("clicking Analyze on:", title, "| card state:", state)
        btn = target.locator("button:has-text('Analyze')")
        t0 = time.time(); await btn.click()
        await pg.wait_for_timeout(300)
        log("button still present right after click (repeat-click guard):", await target.locator("button:has-text('Analyze')").count(),
            "| card state now:", (await target.locator(".state").inner_text()) if await target.count() else "-")
        await pg.screenshot(path=f"{OUT}/{name}_{tag}_a_busy.png")
        await pg.wait_for_function("() => /Analysis complete|could not|removed|failed|Failed/i.test(document.querySelector('#searchstatus')?.innerText || '')", timeout=120000)
        log("analysis finished in", round(time.time() - t0, 1), "s")
        log("message:", (await pg.inner_text("#searchstatus"))[:300])
        log("highlighted:", await pg.locator(".job-card.moved h4").all_inner_texts())
        log("columns after:", await columns(pg)); log("summary:", await pg.inner_text("#boardsummary"))
        await pg.screenshot(path=f"{OUT}/{name}_{tag}_b_moved.png")
        if await pg.locator("#viewmoved").count():
            await pg.click("#viewmoved"); await pg.wait_for_timeout(1200)
            log("details dialog:", (await pg.inner_text("#detail"))[:500].replace("\n", " | "))
            await pg.screenshot(path=f"{OUT}/{name}_{tag}_c_details.png")
            await pg.click("#detail-close")
        await pg.reload(); await pg.wait_for_timeout(2500); await pg.click(".view-tab[data-v=jobs]"); await pg.wait_for_timeout(2500)
        where = None
        for c in await pg.locator("#jobboard .column").all():
            if await c.locator(f"article h4:text-is(\"{title}\")").count():
                where = await c.locator("h3").inner_text()
        log("after page refresh the card is in:", where, "| columns:", await columns(pg))
        await pg.screenshot(path=f"{OUT}/{name}_{tag}_d_refreshed.png")
        await save(ctx, name); log("page errors:", errs); await b.close()
asyncio.run(main())
