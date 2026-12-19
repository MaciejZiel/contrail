"""Demand-driven tile cache and the single shared fetcher.

Viewers only declare which tiles they look at. This module fetches each tile at most once
per refresh interval, whatever the number of viewers, under one global request budget.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import gzip
import json
import logging
import math
import os
import random
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, cast

from .codec import decode_records, encode_aircraft
from .models import Aircraft
from .providers import TileProvider
from .regions import CLASS_WEIGHTS, PrefetchSpec
from .tiles import Tile
from .upstream import TokenBucket, UpstreamError

log = logging.getLogger("flightmap.tiles")
MAX_INFLIGHT = 4
# Last-resort limit for one tile fetch, whatever the provider does. The HTTP client already limits each request
# to 25 s once it runs; this also covers waiting for its single worker behind up to MAX_INFLIGHT - 1 others.
FETCH_TIMEOUT_S = 120.0
MIN_RPS = 0.1
DEFAULT_MAX_AGE_S = 900.0
# Share of the budget that zoomed-in ("focus") tiles may use while wide views also want tiles.
FOCUS_SHARE = 0.75
# Share of the request rate that tiles somebody is looking at may use. A tile refreshes at most every
# ttl_s, but with few viewers that would be the whole budget (4 zoomed-in tiles every 27 s), and the
# background plan would never run: the map outside the viewer's window would empty out. The rest goes to
# background tiles; when none is due, viewers get it back (see tick).
HOT_SHARE = 0.65
# After a 429 the rate grows back by RECOVERY_STEP_RPS per RECOVERY_INTERVAL_S without another one.
RECOVERY_STEP_RPS = 0.02
RECOVERY_INTERVAL_S = 20.0
# The rate that last drew refusals is remembered as a ceiling for 10 minutes: recovery is quick up to 90
# percent of it, then it only probes upwards slowly instead of running into the same wall again.
CEILING_MEMORY_S = 600.0
PROBE_STEP_RPS = 0.005
PROBE_INTERVAL_S = 120.0
# HTTP 429 handling. A tile that was just refused rests for a while (jittered, so tiles do not all come
# back in the same second); without a Retry-After header, consecutive refusals pause all fetching for
# longer each time, up to PAUSE_CAP_S. A success resets the count.
LIMITED_TILE_COOLDOWN_S = 15.0
LIMITED_TILE_COOLDOWN_CAP_S = 120.0
DEFAULT_PAUSE_S = 4.0
PAUSE_CAP_S = 90.0
EVENT_WINDOW_S = 600.0  # window of the upstream outcome counters in the status
# Background plan fitting: which planned tiles the budget can keep on the map (see _refit).
FIT_INTERVAL_S = 60.0
BG_FRACTION = 0.7  # of the request rate that background tiles may count on; viewers get the rest first
VALUE_WEIGHT = 0.35  # busier tiles are refreshed sooner: weight 1 + VALUE_WEIGHT * log2(1 + aircraft)
UNOBSERVED_AIRCRAFT = 8.0  # a planned tile nobody has fetched yet is assumed to be moderately busy
# On-demand tiles that keep coming back empty are refreshed this many times less often (and count
# that much less towards the shared refresh interval), but never less often than max_age allows.
EMPTY_STRETCH = ((6, 8.0), (3, 4.0), (1, 2.0))
# When known tiles are overdue and never-fetched ones wait too, every COLD_EVERY-th pick goes to a new
# tile: a flood of new tiles can take a quarter of the budget, not all of it.
COLD_EVERY = 4
COLD_SHARE = 0.2  # of the budget, for immediate fetches on first sight of a tile
# A planned tile is not fetched again from spare budget sooner than this after its last attempt.
SPARE_MIN_AGE_S = 30.0
COLD_BURST = 12.0

UpdateListener = Callable[[Tile, list[Aircraft], float], None]


@dataclass(slots=True)
class TileEntry:
    tile: Tile
    aircraft: list[Aircraft]
    fetched_at: float  # wall clock seconds
    version: int
    payload: bytes
    source: int


@dataclass(slots=True)
class TileState:
    entry: TileEntry | None = None
    last_demand: float = 0.0  # monotonic
    last_attempt: float = 0.0  # monotonic
    failures: int = 0
    next_attempt: float = 0.0  # monotonic
    ever_had_traffic: bool = False
    avg_count: float = -1.0  # smoothed number of aircraft in the tile; negative until first fetch
    observations: int = 0
    empty_streak: int = 0  # consecutive fetches that found no aircraft at all
    rank: int = 0  # position in the latest request, nearest the view centre first
    last_focus: float = 0.0  # monotonic; last demand from a zoomed-in view


@dataclass(slots=True)
class ProviderStatus:
    ok: bool = True
    last_error: str = ""
    last_success_at: float = 0.0  # wall clock; 0 until the first successful fetch
    last_error_at: float = 0.0  # wall clock
    requests: int = 0
    errors: int = 0


@dataclass
class TileCache:
    provider: TileProvider
    budget_rps: float = 0.15
    ttl_s: float = 10.0
    hot_window_s: float = 60.0
    evict_after_s: float = 600.0
    max_age_s: float = DEFAULT_MAX_AGE_S
    # How long tile data is still served, with its age, so the client can show an old aircraft as a faded
    # "ghost" instead of dropping it at max_age_s. 0 means: the same as max_age_s (no ghosts).
    ghost_age_s: float = 0.0
    # Upper limit for one tile fetch, whatever the provider does inside it.
    fetch_timeout_s: float = FETCH_TIMEOUT_S
    prefetch_plan: dict[Tile, PrefetchSpec] = field(default_factory=lambda: dict[Tile, PrefetchSpec]())
    prefetch_idle_s: float = 900.0
    prefetch_always: bool = False
    # Tiles where traffic is ever expected. When set, a tile outside it that never showed an aircraft
    # is not fetched on demand: a client naming ocean tiles must not be able to spend the budget.
    traffic_mask: frozenset[Tile] | None = None
    # injectable clocks: tests drive the scheduler with a fake clock instead of waiting
    clock: Callable[[], float] = time.monotonic
    wall_clock: Callable[[], float] = time.time
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    listeners: list[UpdateListener] = field(default_factory=lambda: list[UpdateListener]())
    rng: random.Random = field(default_factory=random.Random)

    def __post_init__(self) -> None:
        self._states: dict[Tile, TileState] = {}
        self._prefetch_set = frozenset(self.prefetch_plan)
        self._served = dict.fromkeys(CLASS_WEIGHTS, 0)  # prefetch fetches per priority class
        self.expire_listeners: list[Callable[[Tile], None]] = []
        self._last_request = 0.0
        self._inflight: dict[Tile, asyncio.Task[None]] = {}
        self._spare_inflight = False
        self._bucket = TokenBucket(
            self.budget_rps, burst=1.0 if self.budget_rps <= 2 else 4.0, clock=self.clock
        )
        # Immediate fetches for never-seen tiles get their own small share, so a client cannot turn
        # "wait for the tile" into an unlimited claim on the shared budget.
        self._cold = TokenBucket(self.budget_rps * COLD_SHARE, burst=COLD_BURST, clock=self.clock)
        self._turns = 0
        self._version = 0
        self._limited: list[float] = []
        self._last_rate_change = 0.0  # monotonic
        self._paused_until = 0.0
        self._consecutive_limited = 0
        self._ceiling: float | None = None
        self._ceiling_at = 0.0  # monotonic
        self._ghost = max(self.ghost_age_s, self.max_age_s)
        self._events: deque[tuple[float, str]] = deque()  # (monotonic time, ok | limited | error)
        self._demoted: frozenset[Tile] = frozenset()
        self._fit_at = -1e9
        self._wake = asyncio.Event()
        self._runner: asyncio.Task[None] | None = None
        self.status = ProviderStatus()

    # -- public API -------------------------------------------------------------------

    def _now(self) -> float:
        return self.clock()

    def _wall(self) -> float:
        return self.wall_clock()

    def entries(self, tiles: Iterable[Tile]) -> list[TileEntry]:
        """Current tile data; tiles that could not be refreshed for ``ghost_age_s`` are dropped.

        Data between ``max_age_s`` and ``ghost_age_s`` is still returned: every entry carries its fetch
        time, so the client decides how to show it (dimmed, then as a ghost, never as if it were live).
        """
        out: list[TileEntry] = []
        now = self._wall()
        for t in tiles:
            st = self._states.get(t)
            if st and st.entry and now - st.entry.fetched_at <= self._ghost:
                out.append(st.entry)
        return out

    def _worth_fetching(self, tile: Tile, st: TileState) -> bool:
        return (
            self.traffic_mask is None
            or tile in self.traffic_mask
            or st.ever_had_traffic
            or tile in self._prefetch_set
        )

    def _stretch(self, st: TileState) -> float:
        """How many times longer than the base interval an on-demand tile may rest."""
        if st.observations < 1 or st.avg_count >= 8:
            return 1.0
        for streak, factor in EMPTY_STRETCH:
            if st.empty_streak >= streak:
                return factor
        return 1.0

    def _hot(self, now: float) -> list[tuple[Tile, TileState]]:
        return [
            (t, s)
            for t, s in self._states.items()
            if now - s.last_demand <= self.hot_window_s and self._worth_fetching(t, s)
        ]

    @staticmethod
    def _load(group: list[tuple[Tile, TileState]], stretch: Callable[[TileState], float]) -> float:
        """Share of the budget a group of hot tiles needs: never-fetched tiles count nothing (they only
        take what known tiles leave), rarely changing ones count for a fraction."""
        return sum(1.0 / stretch(s) for _t, s in group if s.last_attempt)

    def has_traffic(self, tile: Tile) -> bool:
        st = self._states.get(tile)
        return bool(st and st.ever_had_traffic)

    async def request(self, tiles: Iterable[Tile], cold_deadline_s: float = 4.0, focus: bool = True) -> None:
        """Declare demand for tiles; wait (bounded) for tiles that were never fetched.

        ``focus`` marks a zoomed-in view. Focus tiles are refreshed first, so one viewer looking
        at the whole world cannot stretch the refresh interval of a city somebody else watches.
        """
        now = self._now()
        self._last_request = now
        cold: list[Tile] = []
        for rank, t in enumerate(tiles):
            st = self._states.setdefault(t, TileState())
            st.last_demand = now
            st.rank = rank
            if focus:
                st.last_focus = now
            if st.entry is None and now >= st.next_attempt and self._worth_fetching(t, st):
                cold.append(t)
        self._wake.set()
        if not cold or not focus:
            return  # wide views are served by the scheduler, in priority order, without waiting
        tasks = [self._ensure_fetch(t) for t in cold[:12] if t in self._inflight or self._cold.try_take()]
        if not tasks:
            return
        # asyncio.wait never cancels: the fetches are shared with other viewers and the background
        # loop, so a viewer that gives up waiting must not throw the upstream call away.
        await asyncio.wait(tasks, timeout=cold_deadline_s)

    def _coverage(self, wall: float) -> dict[str, dict[str, float | int | None]]:
        """Per priority class (and "demand": tiles only viewers asked for): planned tiles, tiles with data,
        tiles within ``max_age_s`` and within ``ghost_age_s``, median and oldest age, share within 2x target."""
        out: dict[str, dict[str, float | int | None]] = {}
        groups: list[tuple[str, list[Tile], int | None]] = [
            (str(prio), [t for t, sp in self.prefetch_plan.items() if sp.priority == prio], prio)
            for prio in sorted(CLASS_WEIGHTS)
        ]
        groups.append(("demand", [t for t in self._states if t not in self.prefetch_plan], None))
        for name, tiles, prio in groups:
            ages: list[float] = []
            on_target = 0
            for t in tiles:
                st = self._states.get(t)
                if st and st.entry:
                    age = wall - st.entry.fetched_at
                    ages.append(age)
                    spec = self.prefetch_plan.get(t)
                    if spec is not None and age <= 2 * spec.interval_s:
                        on_target += 1
            ages.sort()
            out[name] = {
                "tiles": len(tiles),
                "with_data": len(ages),
                "fresh": sum(1 for a in ages if a <= self.max_age_s),
                "ghost": sum(1 for a in ages if self.max_age_s < a <= self._ghost),
                "on_target": on_target,
                "median_age_s": round(ages[len(ages) // 2], 1) if ages else None,
                "oldest_age_s": round(ages[-1], 1) if ages else None,
                "served": self._served[prio] if prio is not None else 0,
                "demoted": sum(1 for t in tiles if t in self._demoted),
            }
        return out

    def wants_data(self) -> bool:
        """Whether the scheduler is meant to be fetching now: a background plan is active or a viewer asked
        within the hot window. A server that only fetches on demand and has no viewers is idle, not failing."""
        now = self._now()
        recent = self._last_request > 0 and now - self._last_request <= self.hot_window_s
        return recent or self._prefetch_active(now)

    def freshness(self) -> tuple[float | None, float | None]:
        """Seconds since the last successful fetch and age of the newest tile held (None: never / none)."""
        wall = self._wall()
        last = self.status.last_success_at
        newest = min((wall - s.entry.fetched_at for s in self._states.values() if s.entry), default=None)
        return (round(wall - last, 1) if last else None), (None if newest is None else round(newest, 1))

    def snapshot_status(self) -> dict[str, object]:
        now = self._now()
        wall = self._wall()
        hot = self._hot(now)
        ages = sorted(wall - s.entry.fetched_at for s in self._states.values() if s.entry)
        return {
            "provider": self.provider.name,
            "sources": sources() if callable(sources := getattr(self.provider, "status", None)) else None,
            "ok": self.status.ok,
            "last_error": re.sub(r"https?://\S+", "<upstream>", self.status.last_error)[:120],
            "last_error_age_s": round(wall - self.status.last_error_at, 1)
            if self.status.last_error_at
            else None,
            "last_success_age_s": self.freshness()[0],
            "requests": self.status.requests,
            "errors": self.status.errors,
            "tiles_cached": len(ages),
            "tiles_hot": len(hot),
            "prefetch_tiles": len(self.prefetch_plan),
            "coverage": self._coverage(wall),
            "upstream_10min": self.upstream_window(),
            "ghost_age_s": self._ghost,
            "prefetch_active": self._prefetch_active(now),
            "median_tile_age_s": round(ages[len(ages) // 2], 1) if ages else None,
            "oldest_tile_age_s": round(ages[-1], 1) if ages else None,
            "newest_tile_age_s": round(ages[0], 1) if ages else None,
            "budget_rps": self.budget_rps,
            "current_rps": round(self._bucket.rate, 3),
            "effective_ttl_s": round(self._effective_ttl(self._load(hot, self._stretch)), 1),
            "aircraft": sum(len(s.entry.aircraft) for s in self._states.values() if s.entry),
        }

    def _on_rate_limited(self, retry_after: float | None) -> None:
        """A single HTTP 429 is normal on a shared public API; two within a minute lower our request rate."""
        now = self._now()
        self._consecutive_limited += 1
        if retry_after:
            pause = retry_after  # the server said how long: believe it
        else:
            pause = (
                min(PAUSE_CAP_S, DEFAULT_PAUSE_S * 2 ** min(self._consecutive_limited - 1, 5))
                * self._jitter()
            )
        self._paused_until = now + pause
        self._last_rate_change = now  # no recovery step until things have been quiet for a while
        self._limited = [t for t in self._limited if now - t < 60.0] + [now]
        if len(self._limited) >= 2:
            self._ceiling = self._bucket.rate
            self._ceiling_at = now
            self._bucket.rate = max(MIN_RPS, self._bucket.rate * 0.8)
            self._limited.clear()

    def _jitter(self) -> float:
        """A factor between 0.8 and 1.25, from the injectable generator (deterministic in tests)."""
        return 0.8 + 0.45 * self.rng.random()

    def _record(self, kind: str) -> None:
        now = self._now()
        self._events.append((now, kind))
        while self._events and now - self._events[0][0] > EVENT_WINDOW_S:
            self._events.popleft()

    def upstream_window(self) -> dict[str, float | int]:
        """Outcomes of upstream tile requests over the last 10 minutes (for the operator's status)."""
        now = self._now()
        while self._events and now - self._events[0][0] > EVENT_WINDOW_S:
            self._events.popleft()
        total = len(self._events)
        limited = sum(1 for _t, k in self._events if k == "limited")
        failed = sum(1 for _t, k in self._events if k == "error")
        return {
            "window_s": EVENT_WINDOW_S,
            "requests": total,
            "limited_429": limited,
            "other_errors": failed,
            "limited_share": round(limited / total, 3) if total else 0.0,
        }

    async def with_budget[T](self, call: Callable[[], Awaitable[T]], wait_s: float = 6.0) -> T:
        """Run one extra upstream call (e.g. a single-aircraft lookup) against the shared budget."""
        if not await self._take_budget(wait_s):
            raise UpstreamError("upstream budget exhausted")
        self.status.requests += 1
        return await call()

    # -- scheduling -------------------------------------------------------------------

    def _effective_ttl(self, load: float, share: float = HOT_SHARE) -> float:
        return max(self.ttl_s, load / max(self._bucket.rate * share, 0.01))

    def _pick(self, now: float, share: float = HOT_SHARE) -> Tile | None:
        hot = self._hot(now)
        focus = [(t, s) for t, s in hot if now - s.last_focus <= self.hot_window_s]
        if focus and len(focus) < len(hot):
            # focus tiles first, but leave part of the budget to wide views so they still fill in
            ttl = max(
                self.ttl_s,
                self._load(focus, self._stretch) / max(self._bucket.rate * share * FOCUS_SHARE, 0.01),
            )
            tile = self._most_overdue(focus, now, ttl)
            if tile is not None:
                return tile
        return self._most_overdue(hot, now, self._effective_ttl(self._load(hot, self._stretch), share))

    def _most_overdue(self, candidates: list[tuple[Tile, TileState]], now: float, ttl: float) -> Tile | None:
        known: tuple[float, Tile] | None = None
        cold: tuple[int, Tile] | None = None
        for tile, st in candidates:
            if tile in self._inflight or now < st.next_attempt:
                continue
            if not st.last_attempt:
                if cold is None or st.rank < cold[0]:  # the tile nearest the view centre first
                    cold = (st.rank, tile)
                continue
            # a tile that is usually empty rests longer, but must still be looked at before its data expires
            interval = min(ttl * self._stretch(st), max(ttl, self.max_age_s * 0.5))
            overdue = (now - st.last_attempt) / interval
            if overdue >= 1.0 and (known is None or overdue > known[0]):
                known = (overdue, tile)
        if known is None or cold is None:
            return (known or cold or (0, None))[1]
        # Both are waiting: late known tiles go first, but one pick in COLD_EVERY goes to a tile that
        # has never been fetched, so a busy set of known tiles cannot keep a newcomer waiting for ever.
        self._turns += 1
        return cold[1] if self._turns % COLD_EVERY == 0 else known[1]

    def _prefetch_active(self, now: float) -> bool:
        if not self.prefetch_plan:
            return False
        return self.prefetch_always or (
            self._last_request > 0 and now - self._last_request < self.prefetch_idle_s
        )

    def _refresh_interval(self, tile: Tile, st: TileState | None) -> float:
        """How long a prefetched tile may rest: its region's target, stretched for tiles that are
        usually empty (open ocean, polar areas), which saves most of the budget for traffic."""
        base = self.prefetch_plan[tile].interval_s
        if st is None or st.observations < 2 or st.avg_count >= 8:
            return base
        if st.empty_streak >= 6:
            return base * 60  # empty again and again: ocean, desert, polar: only a look every few hours
        if st.empty_streak >= 3:
            return base * 20
        return base * (3 if st.avg_count >= 1.5 else 10)

    def _value(self, tile: Tile) -> float:
        """Expected number of aircraft in a tile, from what was fetched so far."""
        st = self._states.get(tile)
        return st.avg_count if st is not None and st.avg_count >= 0 else UNOBSERVED_AIRCRAFT

    def _refit(self, now: float) -> None:
        """Decide which planned tiles the request budget can actually keep on the map.

        Every fetch buys at most ``ghost_age_s`` of display time, so with request rate ``r`` a class can keep
        about ``r * share * 0.9 * ghost_age_s`` tiles visible. A plan that is larger than that (the default
        plan wants 0.35 requests per second against a budget of 0.15) makes every tile equally stale and
        most of them blank. The busiest tiles of an over-full class are kept, the rest are demoted to a
        tail that is only fetched when nothing else is due, so the budget is never left idle.
        """
        if now - self._fit_at < FIT_INTERVAL_S:
            return
        self._fit_at = now
        bg = self._bucket.rate * BG_FRACTION
        horizon = self._ghost * 0.9
        demoted: set[Tile] = set()
        for prio, weight in CLASS_WEIGHTS.items():
            tiles = [t for t, sp in self.prefetch_plan.items() if sp.priority == prio]
            keep = max(1, int(bg * weight * horizon))
            if len(tiles) > keep:
                tiles.sort(key=self._value, reverse=True)
                demoted.update(tiles[keep:])
        self._demoted = frozenset(demoted)

    def _pick_prefetch(self, now: float) -> Tile | None:
        """Spare-capacity fetch: pick the priority class that is furthest below its weighted share
        among classes that have a tile due, then that class's most overdue tile (relative to its target,
        busier tiles first). Tiles the budget cannot keep fresh (see ``_refit``) only get what is left."""
        if not self._prefetch_active(now):
            return None
        self._refit(now)
        best: dict[int, tuple[float, Tile]] = {}
        tail: dict[int, tuple[float, Tile]] = {}
        for tile, spec in self.prefetch_plan.items():
            if tile in self._inflight:
                continue
            st = self._states.get(tile)
            if st is not None and now < st.next_attempt:
                continue
            last = st.last_attempt if st else 0.0
            interval = self._refresh_interval(tile, st)
            overdue = 1e9 if not last else (now - last) / interval
            if overdue < 1.0:
                continue
            if last:
                overdue *= 1.0 + VALUE_WEIGHT * math.log2(1.0 + self._value(tile))
            group = tail if tile in self._demoted else best
            cur = group.get(spec.priority)
            if cur is None or overdue > cur[0]:
                group[spec.priority] = (overdue, tile)
        chosen = best or tail
        if not chosen:
            return None
        # deficit round robin between classes: lowest served/weight goes first
        prio = min(chosen, key=lambda p: self._served[p] / CLASS_WEIGHTS[p])
        self._served[prio] += 1
        return chosen[prio][1]

    def _spare_done(self, _task: asyncio.Task[None]) -> None:
        self._spare_inflight = False

    def _pick_spare(self, now: float) -> Tile | None:
        """Budget nobody else wants: refresh the planned tile furthest into its rest, busy tiles first.

        Region intervals and the stretch for quiet tiles are sized for the smallest budget. With more
        (several sources, a generous one), nothing is due most of the time and the rate stayed unused
        while the map aged; spending it on the stalest tiles keeps it as fresh as the budget allows.
        """
        if not self._prefetch_active(now):
            return None
        best: tuple[float, Tile] | None = None
        for tile in self.prefetch_plan:
            if tile in self._inflight:
                continue
            st = self._states.get(tile)
            if st is None or not st.last_attempt:
                continue  # never fetched: _pick_prefetch already treats it as due
            if now < st.next_attempt or now - st.last_attempt < max(SPARE_MIN_AGE_S, self.ttl_s):
                continue
            if st.empty_streak >= 1:
                # quiet tiles keep their own pace: polling an empty tile every 30 s would run its streak up
                # within a minute and send it into the long rest meant for open ocean
                continue
            score = (now - st.last_attempt) / self._refresh_interval(tile, st)
            score *= 1.0 + VALUE_WEIGHT * math.log2(1.0 + self._value(tile))
            if best is None or score > best[0]:
                best = (score, tile)
        return best[1] if best else None

    def _ensure_fetch(self, tile: Tile) -> asyncio.Task[None]:
        task = self._inflight.get(tile)
        if task is None:
            task = asyncio.ensure_future(self._fetch(tile))
            self._inflight[tile] = task
            task.add_done_callback(lambda _t, tile=tile: self._inflight.pop(tile, None))
        return task

    async def _take_budget(self, wait_s: float = 6.0) -> bool:
        deadline = self._now() + wait_s
        while self._now() < deadline:
            if self._now() < self._paused_until:
                await self.sleep(min(1.0, self._paused_until - self._now()))
                continue
            if self._bucket.try_take():
                return True
            await self.sleep(max(0.01, min(0.5, self._bucket.wait_time())))
        return False

    async def _fetch(self, tile: Tile) -> None:
        st = self._states.setdefault(tile, TileState())
        if not await self._take_budget():
            return
        st.last_attempt = self._now()
        self.status.requests += 1
        try:
            # A total limit: a request that never returns (a DNS lookup that hangs, a server that drips its
            # answer) would otherwise hold its slot for ever, and after MAX_INFLIGHT of them nothing is fetched.
            aircraft = await asyncio.wait_for(self.provider.fetch_tile(tile), self.fetch_timeout_s)
        except UpstreamError as exc:
            limited = exc.status in (429, 503)
            self._failed(st, str(exc), limited)
            if limited:
                # Refused, not broken: leave this tile alone for a (jittered) while and slow everything down
                cooldown = min(
                    LIMITED_TILE_COOLDOWN_CAP_S, LIMITED_TILE_COOLDOWN_S * 2 ** min(st.failures - 1, 3)
                )
                st.next_attempt = self._now() + cooldown * self._jitter()
                self._on_rate_limited(exc.retry_after)
            log.warning("tile %s fetch failed: %s", tile, exc)
            return
        except TimeoutError:
            self._failed(st, f"tile fetch timed out after {self.fetch_timeout_s:g} s", False)
            log.warning("tile %s fetch timed out after %g s", tile, self.fetch_timeout_s)
            return
        except Exception:
            self._failed(st, "internal provider error", False)
            log.exception("tile %s provider crashed", tile)
            return
        st.failures = 0
        st.next_attempt = 0.0
        self._consecutive_limited = 0
        self._record("ok")
        self._recover_rate(self._now())
        self.status.ok = True
        self.status.last_error = ""
        self.status.last_success_at = self._wall()
        self._version += 1
        now_wall = self._wall()
        st.entry = TileEntry(
            tile=tile,
            aircraft=aircraft,
            fetched_at=now_wall,
            version=self._version,
            payload=encode_aircraft(aircraft),
            source=self.provider.source_id,
        )
        if aircraft:
            st.ever_had_traffic = True
        st.avg_count = float(len(aircraft)) if st.avg_count < 0 else 0.7 * st.avg_count + 0.3 * len(aircraft)
        st.observations += 1
        st.empty_streak = 0 if aircraft else st.empty_streak + 1
        for listener in self.listeners:
            try:
                listener(tile, aircraft, now_wall)
            except Exception:
                log.exception("tile listener failed")

    def _failed(self, st: TileState, message: str, limited: bool) -> None:
        self.status.errors += 1
        self.status.ok = False
        self.status.last_error = message
        self.status.last_error_at = self._wall()
        st.failures += 1
        self._record("limited" if limited else "error")
        if not limited:
            st.next_attempt = self._now() + min(60.0, 2.0**st.failures)

    def _recover_rate(self, now: float) -> None:
        """Additive increase back towards the configured budget, paced by time.

        Pacing by time rather than by successful requests keeps the recovery from a low rate
        as quick as from a high one (counting requests took most of an hour at the floor).
        """
        if self._ceiling is not None and now - self._ceiling_at > CEILING_MEMORY_S:
            self._ceiling = None
        if self._bucket.rate >= self.budget_rps:
            return
        near = self._ceiling is not None and self._bucket.rate >= 0.9 * self._ceiling
        wait = PROBE_INTERVAL_S if near else RECOVERY_INTERVAL_S
        if now - self._last_rate_change >= wait:
            step = PROBE_STEP_RPS if near else RECOVERY_STEP_RPS
            self._bucket.rate = min(self.budget_rps, self._bucket.rate + step)
            self._last_rate_change = now

    def snapshot_rows(self) -> list[tuple[int, int, float, bytes]]:
        """The tiles still worth showing, as (x, y, fetched_at, payload). Call it on the event loop: it reads
        the live tile states, which the loop keeps changing."""
        wall = self._wall()
        return [
            (t[0], t[1], e.fetched_at, e.payload)
            for t, st in self._states.items()
            if (e := st.entry) is not None and wall - e.fetched_at <= self._ghost
        ]

    @staticmethod
    def write_snapshot(path: str, rows: list[tuple[int, int, float, bytes]]) -> int:
        """Write rows from ``snapshot_rows`` to ``path`` (gzip JSON, replaced atomically). Touches no cache
        state, so it can run in a thread. Returns the number of tiles written."""
        data = [{"x": x, "y": y, "t": t, "p": base64.b64encode(p).decode("ascii")} for x, y, t, p in rows]
        tmp = f"{path}.tmp"
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=3) as f:
            json.dump({"v": 1, "tiles": data}, f, separators=(",", ":"))
        os.replace(tmp, path)
        return len(rows)

    def save_snapshot(self, path: str) -> int:
        """Save the tiles to ``path`` so a restart does not begin with an empty map (both steps on the caller's
        thread; see ``save_tile_snapshot`` in app.py for the background save)."""
        return self.write_snapshot(path, self.snapshot_rows())

    def load_snapshot(self, path: str) -> list[tuple[Tile, list[Aircraft], float]]:
        """Restore tiles saved by ``save_snapshot`` that are not older than the ghost age. They are served with
        their real age (so old aircraft show as ghosts) and are refreshed first because they are the oldest.
        A missing or damaged file is ignored. Returns what was restored, for the search index."""
        wall = self._wall()
        restored: list[tuple[Tile, list[Aircraft], float]] = []
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                data = cast(dict[str, Any], json.load(f))
            rows = cast(list[dict[str, Any]], data["tiles"]) if data.get("v") == 1 else []
        except (OSError, ValueError, KeyError, TypeError, EOFError):
            return restored
        for row in rows:
            try:
                tile: Tile = (int(row["x"]), int(row["y"]))
                fetched_at = float(row["t"])
                payload = base64.b64decode(str(row["p"]))
                aircraft = decode_records(payload)
            except (KeyError, ValueError, TypeError):
                continue
            if wall - fetched_at > self._ghost or fetched_at > wall + 60:
                continue
            self._version += 1
            st = self._states.setdefault(tile, TileState())
            st.entry = TileEntry(
                tile=tile,
                aircraft=aircraft,
                fetched_at=fetched_at,
                version=self._version,
                payload=payload,
                source=self.provider.source_id,
            )
            if aircraft:
                st.ever_had_traffic = True
            st.avg_count = float(len(aircraft))
            st.observations = 1
            restored.append((tile, aircraft, fetched_at))
        return restored

    async def tick(self) -> int:
        """One scheduling pass: start as many fetches as budget and slots allow. Returns how many."""
        now = self._now()
        self._evict(now)
        if now < self._paused_until:
            return 0  # rate limited: do not start fetches that would only sit waiting for the pause to end
        scheduled = 0
        while len(self._inflight) < MAX_INFLIGHT and self._bucket.available():
            # viewers first (within their share), then the background plan, then viewers again with what is left
            tile = (
                self._pick(now) or self._pick_prefetch(now) or self._pick(now, 1.0) or self._pick_spare(now)
            )
            if tile is None:
                break
            self._ensure_fetch(tile)
            scheduled += 1
            await asyncio.sleep(0)  # let the fetch start and take its budget token
        return scheduled

    async def settle(self) -> None:
        """Wait until every running fetch has finished (used by tests with a fake clock)."""
        while self._inflight:
            await asyncio.gather(*list(self._inflight.values()), return_exceptions=True)
            await asyncio.sleep(0)  # let the completion callbacks run

    async def _loop(self) -> None:
        while True:
            if await self.tick():
                await asyncio.sleep(0.02)
                continue
            self._wake.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=0.25)

    def _expire_old_entries(self) -> None:
        """Free memory of tile data too old to be served and tell listeners (the search index)."""
        wall = self._wall()
        for tile, st in self._states.items():
            if st.entry is not None and wall - st.entry.fetched_at > max(
                self.max_age_s * 1.5, self._ghost * 1.1
            ):
                st.entry = None
                for listener in self.expire_listeners:
                    listener(tile)

    def _evict(self, now: float) -> None:
        """Forget tiles nobody asked for in ``evict_after_s``, once their data has expired. A tile that still
        holds servable data (for instance one restored from disk, which nobody has asked for yet) stays."""
        self._expire_old_entries()
        for tile in [
            t
            for t, s in self._states.items()
            if now - s.last_demand > self.evict_after_s
            and s.entry is None
            and t not in self._inflight
            and t not in self._prefetch_set
        ]:
            del self._states[tile]

    def start(self) -> None:
        if self._runner is None:
            self._runner = asyncio.ensure_future(self._loop())

    async def stop(self) -> None:
        if self._runner:
            self._runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._runner
            self._runner = None
        for task in list(self._inflight.values()):
            task.cancel()
