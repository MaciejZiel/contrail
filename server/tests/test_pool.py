import asyncio
import contextlib
import unittest
from collections import Counter

from flightmap.models import Aircraft
from flightmap.providers.pool import PooledProvider
from flightmap.upstream import UpstreamError


class FakeSource:
    def __init__(self, name: str) -> None:
        self.name = name
        self.source_id = 0
        self.calls = 0
        self.fail: UpstreamError | None = None

    async def fetch_tile(self, tile: tuple[int, int]) -> list[Aircraft]:
        self.calls += 1
        if self.fail:
            raise self.fail
        return [Aircraft(hex=self.calls, lat=0.0, lon=0.0)]

    async def fetch_hex(self, hex_str: str) -> Aircraft | None:
        return Aircraft(hex=int(hex_str, 16), lat=1.0, lon=2.0)

    async def fetch_exact(self, kind: str, value: str) -> Aircraft | None:
        return None


class Clock:
    t = 1000.0

    def __call__(self) -> float:
        return self.t


def run(pool: PooledProvider, n: int) -> None:
    async def go() -> None:
        for _ in range(n):
            with contextlib.suppress(UpstreamError):
                await pool.fetch_tile((40, 28))

    asyncio.run(go())


class PoolTest(unittest.TestCase):
    def test_fetches_follow_the_shares(self) -> None:
        fi, lol = FakeSource("fi"), FakeSource("lol")
        pool = PooledProvider([(fi, 0.85), (lol, 0.15)], lookups=lol, clock=Clock())
        run(pool, 100)
        self.assertEqual(Counter({"fi": fi.calls, "lol": lol.calls}), Counter({"fi": 85, "lol": 15}))
        self.assertEqual(pool.name, "fi + lol")

    def test_a_refusing_source_rests_and_the_other_takes_its_turns(self) -> None:
        clock = Clock()
        fi, lol = FakeSource("fi"), FakeSource("lol")
        pool = PooledProvider([(fi, 0.85), (lol, 0.15)], lookups=lol, clock=clock)
        fi.fail = UpstreamError("HTTP 429", 429, None)
        run(pool, 1)
        self.assertEqual(fi.calls, 1)
        run(pool, 10)
        self.assertEqual((fi.calls, lol.calls), (1, 10))
        self.assertGreaterEqual(float(pool.status()[0]["resting_s"]), 29.0)
        fi.fail = None
        clock.t += 31
        run(pool, 20)
        self.assertGreater(fi.calls, 10)

    def test_rest_doubles_on_repeated_failures_and_resets_on_success(self) -> None:
        clock = Clock()
        fi = FakeSource("fi")
        pool = PooledProvider([(fi, 1.0)], lookups=fi, clock=clock)
        fi.fail = UpstreamError("down")
        run(pool, 1)
        self.assertEqual(pool.status()[0]["resting_s"], 10.0)
        clock.t += 10
        run(pool, 1)
        self.assertEqual(pool.status()[0]["resting_s"], 20.0)
        fi.fail = None
        clock.t += 20
        run(pool, 1)
        fi.fail = UpstreamError("down")
        run(pool, 1)
        self.assertEqual(pool.status()[0]["resting_s"], 10.0)

    def test_nothing_is_sent_while_every_source_rests(self) -> None:
        clock = Clock()
        fi = FakeSource("fi")
        pool = PooledProvider([(fi, 1.0)], lookups=fi, clock=clock)
        fi.fail = UpstreamError("HTTP 429", 429, None)
        run(pool, 1)

        async def one() -> UpstreamError:
            try:
                await pool.fetch_tile((40, 28))
            except UpstreamError as exc:
                return exc
            raise AssertionError("expected a refusal")

        exc = asyncio.run(one())
        self.assertEqual((fi.calls, exc.status), (1, 503))
        self.assertAlmostEqual(exc.retry_after or 0.0, 30.0)

    def test_lookups_go_to_the_lookup_source(self) -> None:
        fi, lol = FakeSource("fi"), FakeSource("lol")
        pool = PooledProvider([(fi, 1.0)], lookups=lol, clock=Clock())
        found = asyncio.run(pool.fetch_hex("4ca7b4"))
        self.assertIsNotNone(found)
        self.assertEqual(fi.calls, 0)

    def test_needs_positive_shares(self) -> None:
        with self.assertRaises(ValueError):
            PooledProvider([], lookups=FakeSource("x"))
        with self.assertRaises(ValueError):
            PooledProvider([(FakeSource("x"), 0.0)], lookups=FakeSource("x"))


if __name__ == "__main__":
    unittest.main()


class AdsbFiProviderTest(unittest.TestCase):
    def test_asks_the_v3_point_endpoint_and_keeps_aircraft_inside_the_tile(self) -> None:
        from flightmap.providers.adsbfi import AdsbFiProvider
        from flightmap.tiles import bounds_of, center_of

        tile = (40, 28)
        lat, lon = center_of(tile)
        far_lat = bounds_of(tile).north + 3.0
        urls: list[str] = []

        class Client:
            async def get_json(self, url: str) -> object:
                urls.append(url)
                return {
                    "ac": [
                        {"hex": "4ca7b4", "lat": lat, "lon": lon, "alt_baro": 35000, "type": "adsb_icao"},
                        {"hex": "4ca7b5", "lat": far_lat, "lon": lon, "alt_baro": 35000},
                    ]
                }

        found = asyncio.run(AdsbFiProvider(Client(), "https://fi.example/").fetch_tile(tile))  # type: ignore[arg-type]
        self.assertEqual([a.hex for a in found], [0x4CA7B4])
        self.assertTrue(urls[0].startswith(f"https://fi.example/api/v3/lat/{lat:.4f}/lon/{lon:.4f}/dist/"))
