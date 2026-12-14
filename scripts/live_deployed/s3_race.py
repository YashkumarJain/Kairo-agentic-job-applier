from common import *
# search in the UI, then Analyze an unread card while the background check is still running
async def main():
    name = sys.argv[1]
    async with async_playwright() as p:
        b, ctx, pg, errs = await open_page(p, name, fresh=True)
        await pg.goto(U); await pg.wait_for_timeout(2000)
        await pg.fill("#q", "Find the latest internships at Meta"); await pg.keyboard.press("Enter")
        await pg.wait_for_timeout(1500); await pg.wait_for_function("() => !document.querySelector('#send').disabled", timeout=150000)
        await pg.click(".view-tab[data-v=jobs]"); await pg.wait_for_timeout(2000)
        log("columns:", await columns(pg)); log("summary:", await pg.inner_text("#boardsummary"))
        cards = pg.locator("#jobboard .column:has(h3:text-is(\"Pending Analysis\")) article")
        results = []
        for i in range(await cards.count()):
            c = cards.nth(i)
            if "not read" in await c.locator(".state").inner_text():
                title = await c.locator("h4").inner_text(); t0 = time.time()
                await c.locator("button:has-text('Analyze')").click()
                await pg.wait_for_function("() => /Analysis complete|could not|removed|failed/i.test(document.querySelector('#searchstatus')?.innerText || '')", timeout=60000)
                msg = await pg.inner_text("#searchstatus"); results.append((title, round(time.time() - t0, 1), msg[:220]))
                log("Analyze:", title, round(time.time() - t0, 1), "s |", msg[:220])
                if "Rejected" in msg or "Needs Review" in msg:
                    await pg.screenshot(path=f"{OUT}/{name}_blocked_b_moved.png")
                    if await pg.locator("#viewmoved").count():
                        await pg.click("#viewmoved"); await pg.wait_for_timeout(1200)
                        log("details:", (await pg.inner_text("#detail"))[:450].replace("\n", " | "))
                        await pg.screenshot(path=f"{OUT}/{name}_blocked_c_details.png"); await pg.click("#detail-close")
                    break
                await pg.wait_for_timeout(500)
        log("columns after:", await columns(pg))
        await pg.reload(); await pg.wait_for_timeout(2500); await pg.click(".view-tab[data-v=jobs]"); await pg.wait_for_timeout(2500)
        log("after refresh:", await columns(pg)); await pg.screenshot(path=f"{OUT}/{name}_blocked_d_refreshed.png")
        await save(ctx, name); log("page errors:", errs); await b.close()
asyncio.run(main())
