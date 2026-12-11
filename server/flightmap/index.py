"""In-memory index of the aircraft currently held in the tile cache."""

from __future__ import annotations

import time
from collections.abc import Callable

from .models import Aircraft
from .tiles import Tile


class AircraftIndex:
    """Aircraft by ICAO address, for search, lookups and airport traffic.

    Only aircraft the map could still show are served: anything fetched more than ``max_age_s`` ago is
    skipped, even if its tile has not been expired yet.
    """

    def __init__(self, max_age_s: float = float("inf"), clock: Callable[[], float] = time.time) -> None:
        self._by_hex: dict[int, tuple[Aircraft, Tile, float]] = {}
        self._by_tile: dict[Tile, set[int]] = {}
        self._max_age_s = max_age_s
        self._clock = clock

    def update(self, tile: Tile, aircraft: list[Aircraft], fetched_at: float) -> None:
        """Listener for :class:`TileCache`: replace the aircraft of one tile."""
        fresh = {a.hex for a in aircraft}
        for hex_ in self._by_tile.get(tile, set()) - fresh:
            cur = self._by_hex.get(hex_)
            if cur and cur[1] == tile:
                del self._by_hex[hex_]
        for a in aircraft:
            self._by_hex[a.hex] = (a, tile, fetched_at)
        if fresh:
            self._by_tile[tile] = fresh
        else:
            self._by_tile.pop(tile, None)

    def forget(self, tile: Tile) -> None:
        """Expiry listener for :class:`TileCache`: the tile's data is gone."""
        self.update(tile, [], 0.0)

    def _live(self, fetched_at: float, now: float) -> bool:
        return now - fetched_at <= self._max_age_s

    def get(self, hex_: int) -> tuple[Aircraft, float] | None:
        cur = self._by_hex.get(hex_)
        if cur is None or not self._live(cur[2], self._clock()):
            return None
        return cur[0], cur[2]

    def __len__(self) -> int:
        now = self._clock()
        return sum(1 for _a, _tile, t in self._by_hex.values() if self._live(t, now))

    def values(self) -> list[tuple[Aircraft, float]]:
        now = self._clock()
        return [(a, t) for a, _tile, t in self._by_hex.values() if self._live(t, now)]
