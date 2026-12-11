"""A request that never returns must not stall the tile feed."""

import asyncio
import threading
import time
import unittest
from typing import Any

from flightmap.upstream import UpstreamClient, UpstreamError

from .clock import FakeClock, cache_with
from .test_tilecache import FakeProvider


class HungTileFetchTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_hung_fetch_times_out_frees_its_slot_and_is_reported(self) -> None:
        clock, p = FakeClock(), FakeProvider()
        p.gate = asyncio.Event()  # never opened: the provider hangs
        cache = cache_with(
            clock, provider=p, budget_rps=50.0, ttl_s=1.0, hot_window_s=60.0, fetch_timeout_s=0.05
        )
        await cache.request([(3, 3)], cold_deadline_s=2.0)
        await cache.settle()
        self.assertEqual(cache.entries([(3, 3)]), [])
        self.assertFalse(cache.status.ok)
        self.assertIn("timed out", cache.status.last_error)
        self.assertEqual(cache.status.errors, 1)
        p.gate.set()  # the source answers again: the next pass fetches the tile
        clock.advance(5.0)
        await cache.tick()
        await cache.settle()
        self.assertEqual(len(cache.entries([(3, 3)])), 1)
        self.assertTrue(cache.status.ok)


class HangingClient(UpstreamClient):
    """The first request blocks its thread (like a DNS lookup that never returns); later ones answer."""

    def __init__(self) -> None:
        super().__init__("test", total_timeout_s=0.1, workers=1)
        self.release = threading.Event()
        self.calls = 0

    def _request(
        self, method: str, url: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        self.calls += 1
        if self.calls == 1:
            self.release.wait(10.0)
        return 200, b'{"ok": true}'


class HungRequestTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_hung_request_times_out_and_does_not_block_the_next_one(self) -> None:
        client = HangingClient()
        try:
            start = time.monotonic()
            with self.assertRaises(UpstreamError) as caught:
                await client.get_json("http://example.invalid/a")
            self.assertIn("timed out", str(caught.exception))
            self.assertLess(time.monotonic() - start, 2.0)
            # the only worker thread is still stuck, yet the next request is answered
            result: Any = await client.get_json("http://example.invalid/b")
            self.assertEqual(result, {"ok": True})
        finally:
            client.release.set()
            client.close()


class SlowClient(UpstreamClient):
    """Every request takes 0.1 s: slow, but not hung."""

    def __init__(self) -> None:
        super().__init__("test", total_timeout_s=0.15, workers=1)

    def _request(
        self, method: str, url: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        time.sleep(0.1)
        return 200, b"[]"


class BlockingClient(UpstreamClient):
    """Every request blocks until the test releases it."""

    def __init__(self) -> None:
        super().__init__("test", total_timeout_s=0.05, workers=1)
        self.release = threading.Event()
        self.calls = 0

    def _request(
        self, method: str, url: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        self.calls += 1
        self.release.wait(10.0)
        return 200, b"[]"


class RequestSlotsTest(unittest.IsolatedAsyncioTestCase):
    async def test_waiting_for_a_free_worker_does_not_count_towards_the_time_limit(self) -> None:
        client = SlowClient()
        try:
            # one worker, two requests of 0.1 s each: the second waits 0.1 s, then runs 0.1 s (< 0.15 s)
            results = await asyncio.gather(client.get_json("http://x/a"), client.get_json("http://x/b"))
        finally:
            client.close()
        self.assertEqual(results, [[], []])

    async def test_hung_requests_are_capped_and_later_ones_fail_fast(self) -> None:
        client = BlockingClient()
        try:
            for _ in range(client.max_hung):
                with self.assertRaises(UpstreamError):
                    await client.get_json("http://x/a")
            start = time.monotonic()
            with self.assertRaises(UpstreamError) as caught:
                await client.get_json("http://x/b")
            self.assertIn("still hung", str(caught.exception))
            self.assertLess(time.monotonic() - start, 0.04)  # no new thread, no waiting
            self.assertEqual(client.calls, client.max_hung)
            self.assertTrue(all(t.daemon for t in threading.enumerate() if t.name.startswith("upstream")))
            client.release.set()  # the stuck requests return on their own
            for _ in range(100):
                if client.hung == 0:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(await client.get_json("http://x/c"), [])
        finally:
            client.release.set()
            client.close()


if __name__ == "__main__":
    unittest.main()
