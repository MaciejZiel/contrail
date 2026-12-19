"""Tiles from several sources at once, each kept to its own share of the request budget.

The tile cache spends one budget; the pool hands each fetch to the source that is furthest behind its share
(smooth weighted round robin), so ADSB.lol keeps getting the slow rate it sustains while adsb.fi carries the
rest. A source that refuses with HTTP 429 or fails outright rests for a while and the others take its turns,
so one source going down slows the map instead of emptying it. Single-aircraft lookups stay with ``lookups``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ..codec import SOURCE_POOLED
from ..models import Aircraft
from ..tiles import Tile
from ..upstream import UpstreamError
from . import TileProvider


class TileSource(Protocol):
    name: str

    async def fetch_tile(self, tile: Tile) -> list[Aircraft]: ...


REST_AFTER_LIMIT_S = 30.0
REST_AFTER_FAILURE_S = 10.0
MAX_REST_S = 300.0


@dataclass
class _Member:
    provider: TileSource
    share: float
    credit: float = 0.0
    resting_until: float = 0.0
    strikes: int = 0


class PooledProvider:
    source_id = SOURCE_POOLED

    def __init__(
        self,
        members: list[tuple[TileSource, float]],
        lookups: TileProvider,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not members or any(share <= 0 for _p, share in members):
            raise ValueError("a pool needs at least one source, each with a positive share")
        self._members = [_Member(p, share) for p, share in members]
        self._lookups = lookups
        self._clock = clock
        self.name = " + ".join(p.name for p, _s in members)

    def _choose(self) -> _Member:
        now = self._clock()
        awake = [m for m in self._members if m.resting_until <= now]
        if not awake:
            # Every source has just refused or failed: ask none of them, and let the cache back off.
            wait = min(m.resting_until for m in self._members) - now
            raise UpstreamError("every tile source is resting", 503, wait)
        total = sum(m.share for m in awake)
        for m in awake:
            m.credit += m.share
        best = max(awake, key=lambda m: m.credit)
        best.credit -= total
        return best

    async def fetch_tile(self, tile: Tile) -> list[Aircraft]:
        m = self._choose()
        try:
            found = await m.provider.fetch_tile(tile)
        except UpstreamError as exc:
            m.strikes += 1
            base = (
                max(exc.retry_after or 0.0, REST_AFTER_LIMIT_S) if exc.status == 429 else REST_AFTER_FAILURE_S
            )
            m.resting_until = self._clock() + min(MAX_REST_S, base * 2 ** (m.strikes - 1))
            raise
        m.strikes = 0
        return found

    async def fetch_hex(self, hex_str: str) -> Aircraft | None:
        return await self._lookups.fetch_hex(hex_str)

    async def fetch_exact(self, kind: str, value: str) -> Aircraft | None:
        return await self._lookups.fetch_exact(kind, value)

    def status(self) -> list[dict[str, str | float]]:
        now = self._clock()
        return [
            {
                "source": m.provider.name,
                "share": m.share,
                "resting_s": round(max(0.0, m.resting_until - now), 1),
            }
            for m in self._members
        ]
