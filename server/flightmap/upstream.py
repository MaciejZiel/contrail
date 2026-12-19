"""Small polite HTTP client for upstream APIs (standard library only).

Blocking ``urllib`` calls run on their own threads, a bounded number at a time, so the event loop is never
blocked and a request that hangs cannot stall the ones after it.
Every failure mode, including an empty body, is raised as :class:`UpstreamError` so callers
can degrade one field instead of failing a whole request.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import io
import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, cast


class UpstreamError(Exception):
    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class EmptyBody(UpstreamError):
    """The source answered, but with nothing in the body (e.g. HTTP 204 for "no such report")."""


class BudgetExhausted(UpstreamError):
    """Our own per-source request budget is empty: nothing was sent, so the source is not at fault."""

    def __init__(self, source: str) -> None:
        super().__init__(f"{source} request budget exhausted")


MAX_BODY_BYTES = 8 * 1024 * 1024


class UpstreamClient:
    """Runs blocking requests on their own threads, at most ``workers`` at a time.

    ``total_timeout_s`` limits a request from the moment it starts running (time spent waiting for a free
    worker does not count), DNS included. A request that times out cannot be interrupted, so its thread is
    left to finish on its own; it is a daemon thread and does not hold up shutdown. While ``max_hung`` such
    threads are still stuck, new requests fail at once instead of piling up more of them.
    """

    max_hung = 2

    def __init__(
        self, user_agent: str, timeout_s: float = 15.0, workers: int = 1, total_timeout_s: float = 25.0
    ) -> None:
        self.user_agent = user_agent
        self.timeout_s = timeout_s  # per socket operation (urllib); does not cover DNS
        self.total_timeout_s = total_timeout_s
        self._slots = asyncio.Semaphore(workers)
        self._lock = threading.Lock()
        self.hung = 0  # timed-out requests whose threads have not returned yet

    async def _run(
        self, method: str, url: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        if self.hung >= self.max_hung:
            raise UpstreamError(f"{self.hung} earlier requests are still hung; not sending another to {url}")
        async with self._slots:
            loop = asyncio.get_running_loop()
            done: asyncio.Future[tuple[int, bytes]] = loop.create_future()
            state = {"finished": False, "abandoned": False}

            def deliver(result: tuple[int, bytes] | None, error: BaseException | None) -> None:
                if done.done():
                    return
                if error is not None:
                    done.set_exception(error)
                else:
                    done.set_result(cast(tuple[int, bytes], result))

            def work() -> None:
                result: tuple[int, bytes] | None = None
                error: BaseException | None = None
                try:
                    result = self._request(method, url, body, headers)
                except BaseException as exc:
                    error = exc
                with self._lock:
                    state["finished"] = True
                    if state["abandoned"]:
                        self.hung -= 1
                        return
                with contextlib.suppress(RuntimeError):  # the loop may be gone at shutdown
                    loop.call_soon_threadsafe(deliver, result, error)

            threading.Thread(target=work, name="upstream", daemon=True).start()
            try:
                return await asyncio.wait_for(asyncio.shield(done), self.total_timeout_s)
            except TimeoutError:
                done.cancel()  # a late answer is dropped
                with self._lock:
                    if not state["finished"]:
                        state["abandoned"] = True
                        self.hung += 1
                raise UpstreamError(f"request timed out after {self.total_timeout_s:g} s: {url}") from None

    def _request(
        self, method: str, url: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        if not url.startswith(("http://", "https://")):
            raise UpstreamError(f"unsupported URL scheme: {url}")
        req = urllib.request.Request(url, data=body, method=method)  # noqa: S310
        req.add_header("User-Agent", self.user_agent)
        req.add_header("Accept", "application/json")
        req.add_header("Accept-Encoding", "gzip")
        for key, value in headers.items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:  # noqa: S310
                raw = resp.read(MAX_BODY_BYTES + 1)
                if len(raw) > MAX_BODY_BYTES:
                    raise UpstreamError(f"response from {url} is larger than {MAX_BODY_BYTES} bytes")
                if resp.headers.get("Content-Encoding") == "gzip":
                    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                        raw = gz.read(MAX_BODY_BYTES + 1)
                    if len(raw) > MAX_BODY_BYTES:
                        raise UpstreamError(f"decompressed response from {url} is too large")
                return resp.status, raw
        except urllib.error.HTTPError as exc:
            exc.close()
            retry: float | None = None
            header = exc.headers.get("Retry-After") if exc.headers else None
            if header and header.isdigit():
                retry = float(header)
            raise UpstreamError(f"HTTP {exc.code} from {url}", exc.code, retry) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise UpstreamError(f"request failed for {url}: {exc}") from exc

    async def get_json(self, url: str, headers: dict[str, str] | None = None) -> Any:
        return await self._json("GET", url, None, headers or {})

    async def post_json(self, url: str, payload: Any, headers: dict[str, str] | None = None) -> Any:
        body = json.dumps(payload).encode()
        merged = {"Content-Type": "application/json", **(headers or {})}
        return await self._json("POST", url, body, merged)

    async def _json(self, method: str, url: str, body: bytes | None, headers: dict[str, str]) -> Any:
        status, raw = await self._run(method, url, body, headers)
        if not raw.strip():
            raise EmptyBody(f"empty body (HTTP {status}) from {url}", status)
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise UpstreamError(f"invalid JSON (HTTP {status}) from {url}", status) from exc

    def close(self) -> None:
        """Nothing to release: request threads are daemons and end with their request."""


class TokenBucket:
    """Global request budget: ``rate`` requests per second with a small burst."""

    def __init__(self, rate: float, burst: float = 2.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.rate = max(rate, 0.01)
        self.burst = burst
        self._clock = clock
        self._tokens = burst
        self._stamp = clock()

    def _refill(self) -> None:
        now = self._clock()
        self._tokens = min(self.burst, self._tokens + (now - self._stamp) * self.rate)
        self._stamp = now

    def try_take(self) -> bool:
        self._refill()
        if self._tokens >= 1.0:
            self._tokens -= 1.0
            return True
        return False

    def available(self, tokens: float = 1.0) -> bool:
        self._refill()
        return self._tokens >= tokens

    def wait_time(self) -> float:
        self._refill()
        return 0.0 if self._tokens >= 1.0 else (1.0 - self._tokens) / self.rate
