"""Offline: the page reader never opens more than `concurrency` browser pages at once, however many sites a broad
search touches (live run 2026-10-28: 58 sites opened together used ~5 GB of browser memory and cut the stream on a
2 GiB Cloud Run instance). A fake browser context counts open pages. No network, no Chromium."""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.discovery import page_reader as P  # noqa: E402

LD = ('<script type="application/ld+json">{"@type": "JobPosting", "description": "'
      + "Minimum Qualifications: currently pursuing a degree in computer science. " * 8 + '"}</script>')


class FakePage:
    def __init__(self, ctx):
        self.ctx = ctx

    async def goto(self, url, **kw):
        self.url = url
        await asyncio.sleep(0.02)

    async def content(self):
        return LD

    async def evaluate(self, js, args):
        return [[200, [LD[LD.index(">") + 1:LD.rindex("<")]]] for _ in args[0]]

    async def wait_for_selector(self, *a, **kw):
        return None

    async def inner_text(self, sel):
        return "Qualifications " + "x " * 400

    async def close(self):
        self.ctx.open -= 1


class FakeCtx:
    def __init__(self):
        self.open = self.peak = 0

    async def new_page(self):
        self.open += 1
        self.peak = max(self.peak, self.open)
        return FakePage(self)


class Bounds(unittest.TestCase):
    def test_many_sites_bounded(self):
        ctx = FakeCtx()
        orig = P._context

        async def fake():
            return ctx
        P._context = fake
        import types
        had = sys.modules.get("playwright")
        sys.modules.setdefault("playwright", types.ModuleType("playwright"))   # the reader only checks it is importable
        try:
            P._CACHE.clear()
            jobs = [{"apply_url": f"https://site{i}.example/jobs/{i}"} for i in range(60)]
            r = asyncio.run(P.read_descriptions(jobs, max_pages=60, concurrency=4, deadline_s=30))
        finally:
            P._context = orig
            P._CACHE.clear()
            if had is None and isinstance(sys.modules.get("playwright"), types.ModuleType) and not hasattr(sys.modules["playwright"], "__file__"):
                del sys.modules["playwright"]
        self.assertEqual(r["read"], 60)
        self.assertLessEqual(ctx.peak, 4)
        self.assertEqual(ctx.open, 0)


if __name__ == "__main__":
    unittest.main()
