"""The search index holds only aircraft the map could still show."""

import unittest

from flightmap.index import AircraftIndex
from flightmap.models import Aircraft

from .clock import FakeClock, cache_with, run_for
from .test_tilecache import FakeProvider


class IndexFollowsTheCacheTest(unittest.IsolatedAsyncioTestCase):
    async def test_aircraft_of_an_abandoned_tile_leave_the_index(self) -> None:
        clock = FakeClock()
        cache = cache_with(
            clock, provider=FakeProvider(), budget_rps=50.0, ttl_s=1.0, hot_window_s=5.0, ghost_age_s=600.0
        )
        index = AircraftIndex(clock=clock.wall)  # no age limit: only the cache's expiry may remove them
        cache.listeners.append(index.update)
        cache.expire_listeners.append(index.forget)
        await cache.request([(3, 4)])
        self.assertIsNotNone(index.get(304))
        await run_for(cache, clock, 1500.0, step=10.0)  # nobody looks: evicted, data expired
        self.assertEqual(cache.entries([(3, 4)]), [])
        self.assertIsNone(index.get(304))
        self.assertEqual(index.values(), [])
        self.assertEqual(len(index), 0)


class IndexAgeTest(unittest.TestCase):
    def test_aircraft_older_than_the_max_age_are_not_served(self) -> None:
        clock = FakeClock()
        index = AircraftIndex(max_age_s=100.0, clock=clock.wall)
        index.update((1, 1), [Aircraft(hex=1, lat=0.0, lon=0.0)], clock.wall())
        index.update((2, 2), [Aircraft(hex=2, lat=0.0, lon=0.0)], clock.wall() - 50.0)
        clock.advance(60.0)
        self.assertIsNotNone(index.get(1))
        self.assertIsNone(index.get(2))
        self.assertEqual([a.hex for a, _t in index.values()], [1])
        self.assertEqual(len(index), 1)


if __name__ == "__main__":
    unittest.main()
