"""adsb.fi open data provider (https://opendata.adsb.fi, personal non-commercial use, cite adsb.fi).

The public point endpoint answers the same ADSBExchange-v2 records as ADSB.lol, so parsing is shared.
It allows 1 request per second, several times what ADSB.lol sustains.
"""

from __future__ import annotations

from ..codec import SOURCE_ADSBFI
from ..models import Aircraft
from ..tiles import Tile, bounds_of, center_of, query_radius_nm
from ..upstream import UpstreamClient
from .adsblol import parse_point_response


class AdsbFiProvider:
    name = "adsb.fi"
    source_id = SOURCE_ADSBFI

    def __init__(self, client: UpstreamClient, base_url: str) -> None:
        self._client = client
        self._base = base_url.rstrip("/")

    async def fetch_tile(self, tile: Tile) -> list[Aircraft]:
        lat, lon = center_of(tile)
        radius = query_radius_nm(tile)
        url = f"{self._base}/api/v3/lat/{lat:.4f}/lon/{lon:.4f}/dist/{radius}"
        payload = await self._client.get_json(url)
        b = bounds_of(tile)
        return [a for a in parse_point_response(payload) if b.contains(a.lat, a.lon)]
