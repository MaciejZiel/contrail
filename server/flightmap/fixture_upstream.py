"""Fixture upstream HTTP server: synthetic data shaped exactly like ADSB.lol responses.

End-to-end tests point the unmodified server at this process via ``ADSBLOL_URL``.
Run: ``python -m flightmap.fixture_upstream --port 9100``.
"""

from __future__ import annotations

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .demo import DemoTraffic, synthetic_metar, synthetic_taf

_ROUTE = re.compile(r"^/routes/([A-Z0-9]{2})/([A-Z0-9]+)\.json$")
_HEX = re.compile(r"^/v2/hex/([0-9a-fA-F]{6})$")
_EXACT = re.compile(r"^/v2/(callsign|reg|hex)/([A-Za-z0-9-]+)$")
_WEATHER = re.compile(r"^/api/data/(metar|taf)\?ids=([A-Za-z0-9]+)&format=json$")
_POINT = re.compile(r"^/v2/point/(-?\d+(?:\.\d+)?)/(-?\d+(?:\.\d+)?)/(\d+)$")
_POINT_FI = re.compile(r"^/api/v3/lat/(-?\d+(?:\.\d+)?)/lon/(-?\d+(?:\.\d+)?)/dist/(\d+)$")  # adsb.fi


def make_handler(traffic: DemoTraffic) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/healthz":
                self._send(200, b'{"ok":true}')
                return
            w = _WEATHER.match(self.path)
            if w:
                ids = w[2].upper()
                body = (
                    [synthetic_metar(ids)]
                    if w[1] == "metar"
                    else [{"icaoId": ids, "rawTAF": synthetic_taf(ids)}]
                )
                self._send(200, json.dumps(body).encode())
                return
            e = _EXACT.match(self.path)
            if e:
                key = {"callsign": "flight", "reg": "r", "hex": "hex"}[e[1]]
                want = e[2].lower()
                rec = next(
                    (x for x in traffic.records() if str(x.get(key, "")).strip().lower() == want), None
                )
                self._send(200, json.dumps({"ac": [rec] if rec else [], "total": 1 if rec else 0}).encode())
                return
            r = _ROUTE.match(self.path)
            if r:
                payload = traffic.route_payload(r[2])
                if payload is None:
                    self._send(404, b"Not Found", "text/html")
                else:
                    self._send(200, json.dumps(payload).encode())
                return
            h = _HEX.match(self.path)
            if h:
                rec = traffic.by_hex(h[1])
                self._send(200, json.dumps({"ac": [rec] if rec else [], "total": 1 if rec else 0}).encode())
                return
            m = _POINT.match(self.path) or _POINT_FI.match(self.path)
            if m:
                payload = traffic.point(float(m[1]), float(m[2]), float(m[3]))
                self._send(200, json.dumps(payload).encode())
                return
            self._send(404, b'{"error":"not found"}')

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9100)
    parser.add_argument("--flights", type=int, default=5000)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(DemoTraffic(args.flights)))
    server.serve_forever()


if __name__ == "__main__":
    main()
