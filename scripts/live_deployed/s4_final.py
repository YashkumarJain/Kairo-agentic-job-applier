from common import *
async def main():
    name = "final"
    async with async_playwright() as p:
        b, ctx, pg, errs = await open_page(p, name, fresh=True)
        await pg.goto(U); await pg.wait_for_timeout(2000)
        await pg.fill("#q", "Find the latest internships at Meta"); await pg.keyboard.press("Enter")
        await pg.wait_for_timeout(1500); await pg.wait_for_function("() => !document.querySelector('#send').disabled", timeout=150000)
        await pg.click(".view-tab[data-v=jobs]"); await pg.wait_for_timeout(2000)
        col = "#jobboard .column:has(h3:text-is(\"Pending Analysis\")) article"
        ready = [await c.locator("h4").inner_text() for c in await pg.locator(col).all() if "not read" not in await c.locator(".state").inner_text()]
        unread = [await c.locator("h4").inner_text() for c in await pg.locator(col).all() if "not read" in await c.locator(".state").inner_text()]
        async def click(t): await pg.locator(col).filter(has=pg.locator(f"h4:text-is(\"{t}\")")).locator("button:has-text('Analyze')").click()
        done = "() => /Analysis complete|could not|removed/.test(document.querySelector('#searchstatus')?.innerText || '')"
        await click(ready[0]); await pg.wait_for_function(done, timeout=60000); await pg.wait_for_timeout(600)
        log("after A highlighted:", await pg.locator(".job-card.moved h4").all_inner_texts())
        await click(ready[1]); await pg.wait_for_timeout(300)
        log("while B runs highlighted:", await pg.locator(".job-card.moved h4").all_inner_texts())
        await pg.screenshot(path=f"{OUT}/final_highlight_while_running.png")
        await pg.wait_for_function(done, timeout=60000); await pg.wait_for_timeout(600)
        log("after B highlighted:", await pg.locator(".job-card.moved h4").all_inner_texts())
        for t in unread[:4]:
            await click(t); await pg.wait_for_function(done, timeout=60000); await pg.wait_for_timeout(500)
            msg = await pg.inner_text("#searchstatus"); log("unread Analyze:", t[:50], "|", msg[:120])
            if "Rejected" in msg:
                await pg.click("#viewmoved"); await pg.wait_for_timeout(1200)
                d = await pg.inner_text("#detail"); log("rejected details eligibility part:", d[d.find("Eligibility"):][:220].replace("\n", " | "))
                await pg.screenshot(path=f"{OUT}/final_rejected_details.png"); await pg.click("#detail-close"); break
        await save(ctx, name); log("page errors:", errs); await b.close()
asyncio.run(main())
