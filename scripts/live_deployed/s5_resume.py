from common import *
async def main():
    async with async_playwright() as p:
        b, ctx, pg, errs = await open_page(p, "final")
        await pg.goto(U); await pg.wait_for_timeout(2000)
        await pg.click(".view-tab[data-v=jobs]"); await pg.wait_for_timeout(2000)
        card = pg.locator("#jobboard article").filter(has=pg.locator("h4:text-is(\"Production Systems Engineer Intern\")"))
        btns = await card.locator("button").all_inner_texts(); log("card buttons:", btns)
        t0 = time.time()
        await card.locator("button:has-text('Build')").first.click()
        await pg.wait_for_selector("#detail[open]", timeout=160000)
        await pg.wait_for_timeout(1500); log("resume built + shown in", round(time.time() - t0, 1), "s")
        d = await pg.inner_text("#detail")
        i = d.find("Independent AI reviews"); log("reviews section:", d[i:i + 420].replace("\n", " | "))
        log("has 'Suggestion (not applied)':", "Suggestion (not applied)" in d)
        await pg.screenshot(path=f"{OUT}/final_resume_advisory.png", full_page=False)
        log("page errors:", errs); await b.close()
asyncio.run(main())
