"""Runtime configuration, read only from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

DEFAULT_CONTACT = "https://github.com/MaciejZiel/contrail"


def _bool(raw: str | None, default: bool) -> bool:
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _base_path(raw: str) -> str:
    raw = raw.strip().strip("/")
    return f"/{raw}" if raw else ""


@dataclass(frozen=True, slots=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8000
    base_path: str = ""
    data_dir: str = "./data"
    static_dir: str = ""
    demo_mode: bool = False
    gzip: bool = True
    adsblol_url: str = "https://api.adsb.lol"
    # Second tile source; empty turns it off. It allows 1 request/s, ADSB.lol about 0.15.
    adsbfi_url: str = "https://opendata.adsb.fi"
    routes_url: str = "https://vrs-standing-data.adsb.lol"
    weather_url: str = "https://aviationweather.gov"
    trail_retention_s: float = 2700.0
    trail_min_interval_s: float = 10.0
    max_tile_age_s: float = 900.0
    # tile data older than max_tile_age_s is still served (with its age) up to this, for faded ghosts
    ghost_age_s: float = 1800.0
    # name:south,north,west,east:priority:interval_s;...  (empty: defaults, "off": no prefetching)
    prefetch_regions: str = ""
    prefetch_idle_s: float = 900.0
    prefetch_always: bool = True
    upstream_budget_rps: float = 0.15
    tile_ttl_s: float = 10.0
    hot_window_s: float = 60.0
    evict_after_s: float = 600.0
    max_tiles_per_request: int = 800
    user_agent: str = field(default=f"Contrail/1.0 (+{DEFAULT_CONTACT})")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        e = dict(os.environ) if env is None else env
        contact = e.get("USER_AGENT_CONTACT", DEFAULT_CONTACT)
        return cls(
            host=e.get("HOST", "127.0.0.1"),
            port=int(e.get("PORT", "8000")),
            base_path=_base_path(e.get("BASE_PATH", "")),
            data_dir=e.get("DATA_DIR", "./data"),
            static_dir=e.get("STATIC_DIR", ""),
            demo_mode=_bool(e.get("DEMO_MODE"), False),
            gzip=_bool(e.get("GZIP"), True),
            adsblol_url=e.get("ADSBLOL_URL", "https://api.adsb.lol").rstrip("/"),
            adsbfi_url=e.get("ADSBFI_URL", "https://opendata.adsb.fi").rstrip("/"),
            routes_url=e.get("ROUTES_URL", "https://vrs-standing-data.adsb.lol").rstrip("/"),
            weather_url=e.get("WEATHER_URL", "https://aviationweather.gov").rstrip("/"),
            trail_retention_s=float(e.get("TRAIL_RETENTION_S", "2700")),
            trail_min_interval_s=float(e.get("TRAIL_MIN_INTERVAL_S", "10")),
            max_tile_age_s=float(e.get("MAX_TILE_AGE_S", "900")),
            ghost_age_s=float(e.get("GHOST_AGE_S", "1800")),
            prefetch_regions="off"
            if _bool(e.get("DEMO_MODE"), False) and "PREFETCH_REGIONS" not in e
            else e.get("PREFETCH_REGIONS", ""),
            prefetch_idle_s=float(e.get("PREFETCH_IDLE_S", "900")),
            prefetch_always=_bool(e.get("PREFETCH_ALWAYS"), True),
            upstream_budget_rps=float(
                e.get(
                    "UPSTREAM_BUDGET_RPS",
                    "100"
                    if _bool(e.get("DEMO_MODE"), False)
                    else ("1.0" if e.get("ADSBFI_URL", "https://opendata.adsb.fi") else "0.15"),
                )
            ),
            tile_ttl_s=float(e.get("TILE_TTL_S", "10")),
            hot_window_s=float(e.get("HOT_WINDOW_S", "60")),
            evict_after_s=float(e.get("EVICT_AFTER_S", "600")),
            max_tiles_per_request=int(e.get("MAX_TILES_PER_REQUEST", "800")),
            user_agent=f"Contrail/1.0 (+{contact})",
        )
