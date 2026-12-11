"""Weather and route lookups: budgets, retries, and what is cached."""

import json
import unittest
from typing import Any

from flightmap.app import create_app
from flightmap.config import Settings
from flightmap.enrich import EnrichmentCache
from flightmap.providers.weather import WeatherProvider
from flightmap.upstream import BudgetExhausted, EmptyBody, TokenBucket, UpstreamClient, UpstreamError

from .asgi import asgi_get


def make_app(provider: Any = None, **kw: Any) -> Any:
    settings = Settings(
        demo_mode=True, data_dir="", prefetch_regions="off", gzip=False, upstream_budget_rps=100.0, **kw
    )
    return create_app(settings, provider=provider)


class FakeClient(UpstreamClient):
    def __init__(self) -> None:
        super().__init__("test/1.0", workers=1)
        self.urls: list[str] = []
        self.fail_first = False
        self.failed = False

    async def get_json(self, url: str, headers: dict[str, str] | None = None) -> Any:
        self.urls.append(url)
        if self.fail_first and not self.failed:
            self.failed = True
            raise UpstreamError("timeout")  # a network error: retried once
        return [{"icaoId": "EPWA", "obsTime": 1, "rawOb": "METAR EPWA", "rawTAF": "TAF EPWA"}]


class WeatherAndRouteBudgetTest(unittest.IsolatedAsyncioTestCase):
    async def test_every_weather_attempt_takes_a_token_and_the_limit_holds(self) -> None:
        client = FakeClient()
        client.fail_first = True
        w = WeatherProvider(client, "http://x", TokenBucket(0.01, burst=3.0))
        got = await w.metar("EPWA")  # attempt 1 fails, attempt 2 succeeds: two tokens
        self.assertIsNotNone(got)
        self.assertEqual(len(client.urls), 2)
        await w.taf("EPWA")  # the third and last token
        with self.assertRaises(BudgetExhausted):
            await w.metar("EPKK")
        self.assertEqual(len(client.urls), 3)  # nothing was sent once the bucket was empty
        client.close()

    async def test_http_errors_are_not_retried(self) -> None:
        class Always503(FakeClient):
            async def get_json(self, url: str, headers: dict[str, str] | None = None) -> Any:
                self.urls.append(url)
                raise UpstreamError("HTTP 503", 503)

        client = Always503()
        w = WeatherProvider(client, "http://x", TokenBucket(5.0, burst=5.0))
        with self.assertRaises(UpstreamError):
            await w.metar("EPWA")
        self.assertEqual(len(client.urls), 1)
        client.close()

    async def test_weather_endpoint_reports_busy_and_limits_to_airports_with_reports(self) -> None:
        class Dry:
            async def metar(self, icao: str) -> None:
                raise BudgetExhausted("weather")

            async def taf(self, icao: str) -> None:
                raise BudgetExhausted("weather")

        app = make_app()
        app.state.api._weather = Dry()
        r = json.loads((await asgi_get(app, "/api/v1/airports/EPWA/weather")).body)
        self.assertEqual(r["metar"], {"ok": False, "reason": "busy"})
        small = await asgi_get(
            app, "/api/v1/airports/EP14/weather"
        )  # not a scheduled large or medium airport
        self.assertEqual(small.status, 404)

    async def test_running_out_of_budget_is_not_a_source_failure(self) -> None:
        c = EnrichmentCache(ttl_s=60, breaker_threshold=2, breaker_pause_s=60)

        async def dry() -> None:
            raise BudgetExhausted("x")

        for k in "abcd":
            with self.assertRaises(BudgetExhausted):
                await c.get(k, dry)
        self.assertFalse(c.open)  # four refusals did not trip the breaker
        # and nothing was negative-cached, so the next attempt may succeed

        async def ok() -> int:
            return 7

        self.assertEqual(await c.get("a", ok), 7)


class WeatherEmptyAnswerTest(unittest.IsolatedAsyncioTestCase):
    async def test_204_or_empty_body_means_no_report_not_an_error(self) -> None:
        class Empty(FakeClient):
            async def get_json(self, url: str, headers: dict[str, str] | None = None) -> Any:
                self.urls.append(url)
                raise EmptyBody("empty body (HTTP 204)", 204)

        client = Empty()
        w = WeatherProvider(client, "http://x", TokenBucket(5.0, burst=5.0))
        self.assertIsNone(await w.metar("EPWA"))
        self.assertIsNone(await w.taf("EPWA"))
        self.assertEqual(len(client.urls), 2)  # answered, so not retried
        client.close()

    async def test_endpoint_caches_no_report_but_not_busy_or_unavailable(self) -> None:
        class Mixed:
            def __init__(self, metar_exc: Exception | None) -> None:
                self.metar_exc = metar_exc

            async def metar(self, icao: str) -> None:
                if self.metar_exc:
                    raise self.metar_exc
                return None

            async def taf(self, icao: str) -> None:
                return None

        for exc, store in (
            (None, "max-age=60"),
            (BudgetExhausted("weather"), "no-store"),
            (UpstreamError("x", 503), "no-store"),
        ):
            app = make_app()
            app.state.api._weather = Mixed(exc)
            r = await asgi_get(app, "/api/v1/airports/EPWA/weather")
            self.assertIn(store, r.headers["cache-control"], exc)


if __name__ == "__main__":
    unittest.main()
