# History: from v1 to the rebuild

## v1 (March 2026)

The first Contrail was a Flask app on top of the anonymous OpenSky API. It grew sideways: workspaces,
alerts, webhooks, notes, watchlists, embeds, reports, replay, simple and advanced modes. `App.svelte` reached
9,054 lines. The data underneath could not keep up with any of it. Anonymous OpenSky refreshed the world
about every 20 minutes, and the map faded aircraft by snapshot age, so most of the time it looked empty. The
browser polled a 3.4 MB uncompressed JSON snapshot every 30 s, SQLite grew by about 0.7 GB a day, and Flask
ran on its development server. When I audited it, the flight inspector returned 500 on every open and
search looped requests forever.

I decided not to fix it feature by feature. I kept one thing, a live aircraft map with a flight panel,
search and an airport card, and rebuilt that.

## The rebuild (October 2026)

Before writing code I read the terms of every candidate data source, and that changed the design:

- OpenSky requires a written agreement for operational use of its REST API in a live service, so it is not
  used at all. Only a reserved source id in `codec.py` remains.
- airplanes.live had no terms page I could verify, and adsbdb.com forbids copying its route data into other
  databases. Neither is used.
- Planespotters forbids proxying photos, so the visitor's browser calls it directly and the server never
  touches it.

That left the public ADSB.lol API. It has no global endpoint (`/v2/all` returns 503) and answers a circle of
at most 250 nm, so the world is a mosaic of 5 degree tiles, one request each. One 250 nm query over central
Europe returned 774 aircraft, so there is no result cap to split tiles for (see `tile-size-study.md`).

The API has no published rate limit. In my tests 27 to 43 percent of requests got HTTP 429, and the
sustainable rate was about 0.15 to 0.2 requests per second. Everything in the server follows from that
number:

- One tile cache, shared by all viewers, fetched under one global budget (0.15 req/s by default) that backs
  off on 429. Tiles that someone is looking at go first; spare budget goes to a background plan.
- A binary format of 32 bytes per aircraft instead of JSON: 15,000 aircraft are about 300 KB gzipped.
- Every tile carries its fetch time. The client dead-reckons aircraft between fixes and shows how old the
  data is, rather than hiding it.

The rendering moved to my own WebGL2 canvas above MapLibre, with dead reckoning on the CPU (3 to 5 ms per
frame for 15,000 aircraft). Trails became the server's own record of what it has seen, kept in memory with
SQLite checkpoints. Replay was dropped.

## What I learned running it

The server runs on an Android phone in Termux, behind a tunnel. In December 2026 the live map was empty for
at least 27 minutes while `/health` still answered `{"ok": true}`. The same `/v2/point` request from my laptop
took 0.34 s, so the problem was on the host, not the API. I did not confirm the cause. A request that never
returns (urllib has no limit on DNS) would have frozen the single tile thread, and nothing reported it.
Since then every tile fetch and upstream request has a total time limit, `/health` returns 503 with the
reason and the age of the last successful fetch, and the freshness pill on the map turns red when the feed
itself has stopped.

## A second feed (December 2026)

Compared with a commercial tracker the map felt empty and slow. Two numbers explained it. Over Europe at zoom 5
the server held 6,286 aircraft but drew about 165, because thinning kept one aircraft per 36 pixel cell. And at
0.15 requests per second for 183 planned tiles, the median tile was 8 minutes old, the oldest 28.

Thinning now keeps one aircraft per 12 pixel cell, so busy airspace looks busy. The adsb.fi open data API
answers the same ADSBExchange-v2 records, allows 1 request per second for personal non-commercial use, and
asks to be cited, so it now carries 85 percent of tile fetches next to ADSB.lol. Each source has its own
share and rests on its own after a refusal.
