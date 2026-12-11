"""Searches and single-aircraft lookups have their own small allowance; tiles never pay for them."""

import asyncio
import unittest

from flightmap.app import create_app
from flightmap.config import Settings
from flightmap.models import Aircraft
from flightmap.tiles import Tile

from .asgi import asgi_get


class LookupProvider:
    name = "slow"
    source_id = 9

    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.gate: asyncio.Event | None = None  # when set, tile fetches wait until the test opens it
        self.calls: list[Tile] = []
        self.exact: list[tuple[str, str]] = []

    async def fetch_tile(self, tile: Tile) -> list[Aircraft]:
        self.calls.append(tile)
        if self.gate is not None:
            await self.gate.wait()
        return [Aircraft(hex=1, lat=1.0, lon=1.0)]

    async def fetch_hex(self, hex_str: str) -> Aircraft | None:
        return None

    async def fetch_exact(self, kind: str, value: str) -> Aircraft | None:
        self.exact.append((kind, value))
        return None


class SearchBudgetTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.p = LookupProvider()
        self.app = create_app(
            Settings(
                demo_mode=False, data_dir="", prefetch_regions="off", gzip=False, upstream_budget_rps=100.0
            ),
            provider=self.p,
        )

    async def asyncTearDown(self) -> None:
        await self.app.state.cache.stop()

    async def test_one_search_makes_at_most_one_upstream_call(self) -> None:
        await asgi_get(self.app, "/api/v1/search?q=abc123")  # both a valid ICAO24 and a callsign shape
        self.assertEqual(self.p.exact, [("hex", "abc123")])

    async def test_short_queries_never_reach_upstream(self) -> None:
        for q in ("LOT", "LO1", "ab"):
            await asgi_get(self.app, f"/api/v1/search?q={q}")
        self.assertEqual(self.p.exact, [])

    async def test_the_lookup_allowance_runs_out_and_the_tile_budget_is_untouched(self) -> None:
        before = self.app.state.cache.status.requests
        for i in range(30):
            r = await asgi_get(self.app, f"/api/v1/search?q=ZZZ{i:03d}")
            self.assertEqual(r.status, 200)
        self.assertLessEqual(len(self.p.exact), 4)  # burst of 3 plus at most one refill, not 30
        self.assertEqual(self.app.state.cache.status.requests, before)  # tiles never paid for it


if __name__ == "__main__":
    unittest.main()
