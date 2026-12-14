from common import *
async def main():
    name = sys.argv[1]; q = sys.argv[2]
    async with async_playwright() as p:
        b, ctx, pg, errs = await open_page(p, name, fresh=sys.argv[3:] == ["fresh"])
        await pg.goto(U); await pg.wait_for_timeout(2500)
        log("mode pill:", await pg.inner_text("#mode"), "| banner:", (await pg.inner_text("#demo-banner"))[:160].replace("\n", " "))
        t0 = time.time()
        await pg.fill("#q", q); await pg.keyboard.press("Enter")
        await pg.wait_for_timeout(1500)
        await pg.wait_for_function("() => !document.querySelector('#send').disabled", timeout=150000)
        log("chat answer done in", round(time.time() - t0, 1), "s (browser wall clock)")
        bot = pg.locator(".msg.bot").last
        log("badges:", await bot.locator(".badge").all_inner_texts())
        log("answer head:", (await bot.locator(".body").inner_text())[:300].replace("\n", " | "))
        log("routing panel:", (await pg.inner_text("#route"))[:600].replace("\n", " | "))
        await pg.screenshot(path=f"{OUT}/{name}_1_chat.png")
        t1 = time.time()
        try:
            await pg.wait_for_function("() => [...document.querySelectorAll('.msg.bot:last-of-type .badge, .msg.bot .badge')].some(b => b.innerText.startsWith('Background check'))", timeout=90000)
            log("background badge arrived", round(time.time() - t1, 1), "s after the answer")
        except Exception:
            log("NO background badge within 90 s")
        log("badges now:", await bot.locator(".badge").all_inner_texts())
        await pg.screenshot(path=f"{OUT}/{name}_1b_chat_background.png")
        await save(ctx, name); log("page errors:", errs); await b.close()
asyncio.run(main())
