"""Thinned responses: the selected aircraft is kept, and odd zoom values are harmless."""

import asyncio
import unittest
from typing import Any

from flightmap import codec
from flightmap.app import create_app
from flightmap.config import Settings

from .asgi import asgi_get

RECT = "x0=39&y0=27&x1=41&y1=29"


class KeepAndZoomTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.app = create_app(
            Settings(
                demo_mode=True, data_dir="", prefetch_regions="off", gzip=False, upstream_budget_rps=100.0
            )
        )
        self.app.state.cache.start()
        for _ in range(40):
            r = await asgi_get(self.app, f"/api/v1/aircraft?{RECT}&z=9")
            if r.headers["x-pending"] == "0":
                break
            await asyncio.sleep(0.1)

    async def asyncTearDown(self) -> None:
        await self.app.state.cache.stop()

    async def test_random_keep_values_do_not_multiply_cached_snapshots(self) -> None:
        api = self.app.state.api
        for i in range(50):
            await asgi_get(self.app, f"/api/v1/aircraft?{RECT}&z=4&keep={i:06x}")
            await asgi_get(self.app, f"/api/v1/aircraft?{RECT}&z=9&keep={i:06x}")
        self.assertLessEqual(len(api._snapshots), 2)

    async def test_keep_still_protects_a_real_aircraft_from_thinning(self) -> None:
        _n, tiles = codec.decode_response((await asgi_get(self.app, f"/api/v1/aircraft?{RECT}&z=4")).body)
        shown = {a.hex for t in tiles for a in t.aircraft}
        index = self.app.state.api.index
        hidden = next(a for a, _t in index.values() if a.hex not in shown and 20 < a.lat < 70)
        r = await asgi_get(self.app, f"/api/v1/aircraft?{RECT}&z=4&keep={hidden.hex_str}")
        _n, kept = codec.decode_response(r.body)
        self.assertIn(hidden.hex, {a.hex for t in kept for a in t.aircraft})
        self.assertEqual(sum(len(t.aircraft) for t in kept), sum(len(t.aircraft) for t in tiles) + 1)

    async def test_a_wide_request_without_zoom_is_thinned(self) -> None:
        api = self.app.state.api
        levels: list[int] = []
        original = api._blocks

        def spy(entries: Any, level: int, flt: Any) -> Any:
            levels.append(level)
            return original(entries, level, flt)

        api._blocks = spy
        await asgi_get(self.app, "/api/v1/aircraft?x0=0&y0=0&x1=71&y1=35")  # no z at all
        await asgi_get(self.app, "/api/v1/aircraft?x0=0&y0=0&x1=71&y1=35&z=12")  # claims full detail
        self.assertTrue(levels)
        self.assertTrue(all(lv > 0 for lv in levels))

    async def test_odd_digits_in_z_are_a_normal_request_not_a_500(self) -> None:
        r = await asgi_get(self.app, f"/api/v1/aircraft?{RECT}&z=%C2%B2")  # "²" is a digit to str.isdigit()
        self.assertEqual(r.status, 200)
        self.assertEqual((await asgi_get(self.app, f"/api/v1/aircraft?{RECT}&z=99999999999")).status, 200)


if __name__ == "__main__":
    unittest.main()
