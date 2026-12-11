<script lang="ts">
  import { onMount } from "svelte";
  import type { Loaded, RouteInfo } from "../core/api";
  import { serverNow } from "../core/clock";
  import { fmtAltFull, fmtSpeed, fmtSquawk, fmtTrack, fmtVrate, squawkMeaning } from "../core/format";
  import { angleDiff } from "../core/geo";
  import { initialBearing, type Eta } from "../core/geodesy";
  import type { AircraftStore } from "../core/store";
  import CloseIcon from "../ui/CloseIcon.svelte";
  import {
    approach,
    approachAngle,
    deckAge,
    deckAltitude,
    deckFreshness,
    deckSpeed,
    deckTrack,
    deckUtc,
    deckVs,
    tapeBase,
    tapeShift,
    tapeTicks,
    vsDeflection,
    type PanelView,
  } from "./deck";
  import PanelViewToggle from "./PanelViewToggle.svelte";

  interface Live {
    tracked: boolean;
    altFt: number | null;
    onGround: boolean;
    speedKt: number | null;
    vrate: number | null;
    track: number | null;
    squawk: number | null;
    ageS: number;
    remainingKm: number | null;
    eta: Eta | null;
  }

  let {
    store,
    hex,
    title,
    ident,
    live,
    route,
    view,
    onView,
    focusToggle,
    onClose,
    heading = $bindable(),
  }: {
    store: AircraftStore;
    hex: string;
    title: string;
    /** Type, registration and operator, as far as they are known. */
    ident: string[];
    live: Live;
    route: Loaded<RouteInfo>;
    view: PanelView;
    onView: (v: PanelView) => void;
    focusToggle: boolean;
    onClose: () => void;
    heading?: HTMLHeadingElement;
  } = $props();

  // Tape scales: pixels per step, ticks every step, a figure every major step.
  const H = 192;
  const MID = H / 2;
  const SPD = { step: 10, major: 20, px: 9 };
  const ALT = { step: 100, major: 500, px: 6.4 };
  const VS_HALF = 78;
  /** Tape figures this close to the centre line would show half hidden behind the readout box: they are left out. */
  const READ_CLEAR = 22;

  // Shown values: eased towards the aircraft's dead-reckoned state every frame (or set once a second under reduced motion).
  let spd = $state<number | null>(null);
  let alt = $state<number | null>(null);
  let trk = $state<number | null>(null);
  let vs = $state<number | null>(null);
  let bearing = $state<number | null>(null);
  let onGround = $state(false);

  function sample(dt: number, snap: boolean): void {
    const plane = store.get(parseInt(hex, 16));
    if (!plane) {
      spd = alt = trk = vs = bearing = null;
      return;
    }
    const now = serverNow();
    onGround = plane.onGround;
    const tSpd = plane.speedKt;
    const tAlt = plane.onGround ? 0 : plane.altitudeAt(now);
    const tTrk = plane.trackAt(now);
    const tVs = plane.onGround ? 0 : plane.vrateFpm;
    spd = tSpd === null ? null : spd === null || snap ? tSpd : approach(spd, tSpd, dt, 0.4);
    alt = tAlt === null ? null : alt === null || snap || Math.abs(tAlt - alt) > 3000 ? tAlt : approach(alt, tAlt, dt, 0.3);
    trk = tTrk === null ? null : trk === null || snap ? tTrk : approachAngle(trk, tTrk, dt, 0.35);
    vs = vs === null || snap ? tVs : approach(vs, tVs, dt, 0.5);
    if (route.state === "ok" && route.value.plausible) {
      const pos = plane.positionAt(now);
      const lat = (180 / Math.PI) * Math.atan(Math.sinh(Math.PI - 2 * Math.PI * pos.y));
      const lon = pos.x * 360 - 180;
      bearing = initialBearing(lat, lon, route.value.destination.lat, route.value.destination.lon);
    } else {
      bearing = null;
    }
  }

  // Runs on animation frames while the page is visible; a hidden tab or reduced motion stops the frames.
  onMount(() => {
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    let raf = 0;
    let timer: ReturnType<typeof setInterval> | undefined;
    let last = 0;
    const frame = (t: number) => {
      const dt = last ? Math.min(0.25, (t - last) / 1000) : 0;
      last = t;
      sample(dt, false);
      raf = requestAnimationFrame(frame);
    };
    const stop = () => {
      cancelAnimationFrame(raf);
      clearInterval(timer);
      raf = 0;
      timer = undefined;
      last = 0;
    };
    const start = () => {
      stop();
      sample(0, true);
      if (document.hidden) return;
      if (reduced.matches) timer = setInterval(() => sample(0, true), 1000);
      else raf = requestAnimationFrame(frame);
    };
    start();
    document.addEventListener("visibilitychange", start);
    reduced.addEventListener("change", start);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", start);
      reduced.removeEventListener("change", start);
    };
  });

  const freshness = $derived(deckFreshness(live.tracked, live.ageS));
  const emergency = $derived(squawkMeaning(live.squawk));

  // the ticks change only when the value passes a step; in between the whole group slides
  const spdBase = $derived(spd === null ? null : tapeBase(spd, SPD.step));
  const spdTicks = $derived(spdBase === null ? [] : tapeTicks(spdBase, SPD.step, SPD.major, SPD.px, MID));
  const spdShift = $derived(spd === null || spdBase === null ? 0 : tapeShift(spd, spdBase, SPD.step, SPD.px));
  const altBase = $derived(alt === null ? null : tapeBase(alt, ALT.step));
  const altTicks = $derived(altBase === null ? [] : tapeTicks(altBase, ALT.step, ALT.major, ALT.px, MID, -1000));
  const altShift = $derived(alt === null || altBase === null ? 0 : tapeShift(alt, altBase, ALT.step, ALT.px));

  const spdText = $derived(deckSpeed(spd));
  const altText = $derived(deckAltitude(alt, onGround));
  const vsText = $derived(deckVs(vs));
  const trkText = $derived(deckTrack(trk));

  let spdW = $state(96);
  let arcW = $state(400);
  let altW = $state(120);

  // the rose is drawn once, every 5 degrees, and turned with the track
  const ROSE = Array.from({ length: 72 }, (_, i) => i * 5);
  const CX = 170;
  const CY = 164;
  const R = 140;
  const polar = (deg: number, r: number) => ({ x: CX + r * Math.sin((deg * Math.PI) / 180), y: CY - r * Math.cos((deg * Math.PI) / 180) });

  const r = $derived(route.state === "ok" ? route.value : null);
  const onRoute = $derived(r?.plausible ?? false);
  const code = (a: { icao: string; iata: string }) => a.icao || a.iata;
  const clipId = $props.id();
</script>

<div class="deck" class:stale={freshness === "stale"} class:lost={freshness === "lost"} data-testid="flight-deck">
  <header class="head">
    <div class="ident">
      <h2 tabindex="-1" bind:this={heading}>{title}</h2>
      {#if ident.length}<p>{ident.join(" · ")}</p>{/if}
    </div>
    <PanelViewToggle {view} onChange={onView} focus={focusToggle} deck />
    <button class="close" onclick={onClose} aria-label="Close aircraft details"><CloseIcon /></button>
  </header>

  {#if emergency}
    <p class="alert" role="alert">Squawk {fmtSquawk(live.squawk)}: {emergency}</p>
  {/if}

  <!-- the instruments are drawn for the eye; the same values are in the list below for screen readers -->
  <div class="tape spd" aria-hidden="true" bind:clientWidth={spdW}>
    <span class="cap top">&nbsp;</span>
    <div class="window">
      <svg viewBox={`0 0 ${spdW} ${H}`} width={spdW} height={H}>
        <g transform={`translate(0 ${MID + spdShift})`}>
          {#each spdTicks as t (t.value)}
            <line x1={spdW - (t.major ? 14 : 7)} x2={spdW} y1={t.y} y2={t.y} />
            {#if t.major && Math.abs(t.y + spdShift) > READ_CLEAR}<text x={spdW - 20} y={t.y + 4} text-anchor="end">{t.value}</text>{/if}
          {/each}
        </g>
      </svg>
      <span class="read" class:none={spdText === null}>{spdText ?? "---"}</span>
    </div>
    <span class="cap">GS kt</span>
  </div>

  <div class="arc" aria-hidden="true" class:none={trk === null} bind:clientWidth={arcW}>
    <!-- a narrow column shows the middle of the arc, so the figures stay readable -->
    <svg viewBox={arcW < 300 ? "55 0 230 104" : "0 0 340 104"}>
      <defs>
        <clipPath id={clipId}><rect x="0" y="0" width="340" height="98" /></clipPath>
      </defs>
      <g clip-path={`url(#${clipId})`}>
        <circle class="ring" cx={CX} cy={CY} r={R} />
        <g transform={`rotate(${-(trk ?? 0)} ${CX} ${CY})`}>
          {#each ROSE as d (d)}
            {@const a = polar(d, R)}
            {@const b = polar(d, R - (d % 10 === 0 ? 10 : 5))}
            <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
            {#if d % 30 === 0}
              {@const p = polar(d, R - 24)}
              <text x={p.x} y={p.y + 4} text-anchor="middle" transform={`rotate(${d} ${p.x} ${p.y})`}>{String(d / 10).padStart(2, "0")}</text>
            {/if}
          {/each}
          {#if bearing !== null && Math.abs(angleDiff(trk ?? 0, bearing)) <= 52}
            <!-- just inside the ring, so it still shows when the aircraft flies straight at its destination -->
            <path class="bearing" transform={`rotate(${bearing} ${CX} ${CY})`} d={`M ${CX - 5} ${CY - R + 13} l 10 0 l -5 -10 z`} />
          {/if}
        </g>
      </g>
      <path class="lubber" d={`M ${CX - 7} ${CY - R - 13} L ${CX + 7} ${CY - R - 13} L ${CX} ${CY - R + 1} Z`} />
      <text class="trk" x={CX} y={CY - R + 76} text-anchor="middle">TRK {trkText ?? "---"}</text>
    </svg>
  </div>

  <dl class="legs">
    <div class="route">
      <dt>Route</dt>
      <dd>
        {#if r}
          <span class:off={!onRoute} title={onRoute ? `${r.origin.name} to ${r.destination.name}` : "This aircraft does not look like it is flying this scheduled route right now."}>{code(r.origin)} {code(r.destination)}</span>
        {:else if route.state === "loading"}<span class="na">Loading</span>
        {:else if route.state === "error"}<span class="na">Unavailable</span>
        {:else}<span class="na">None known</span>{/if}
      </dd>
    </div>
    <div><dt>To go</dt><dd class:na={!onRoute || live.remainingKm === null}>{onRoute && live.remainingKm !== null ? `${Math.round(live.remainingKm).toLocaleString("en")} km` : "---"}</dd></div>
    <div title="Estimate: remaining great-circle distance divided by the current ground speed."><dt>Arrival est.</dt><dd class:na={!onRoute || !live.eta}>{onRoute && live.eta ? deckUtc(live.eta.arrivalUtc) : "---"}</dd></div>
    <div><dt>Squawk</dt><dd class:na={live.squawk === null}>{live.squawk === null ? "---" : fmtSquawk(live.squawk)}</dd></div>
    <div class="age"><dt>Position</dt><dd>{deckAge(freshness, live.ageS)}</dd></div>
  </dl>

  <div class="tape alt" aria-hidden="true" bind:clientWidth={altW}>
    <span class="cap top vs-read">{#if vsText}V/S {vsText}{:else}&nbsp;{/if}</span>
    <div class="window">
      <svg viewBox={`0 0 ${altW} ${H}`} width={altW} height={H}>
        <g transform={`translate(0 ${MID + altShift})`}>
          {#each altTicks as t (t.value)}
            <line x1="0" x2={t.major ? 14 : 7} y1={t.y} y2={t.y} />
            {#if t.major && Math.abs(t.y + altShift) > READ_CLEAR}<text x="20" y={t.y + 4}>{t.value}</text>{/if}
          {/each}
        </g>
        {#if vs !== null && alt !== null}
          <g class="vsi">
            <line class="scale" x1={altW - 8} x2={altW - 8} y1={MID - VS_HALF} y2={MID + VS_HALF} />
            {#each [-1, -0.7, -0.5, 0.5, 0.7, 1] as f (f)}<line class="scale" x1={altW - 12} x2={altW - 8} y1={MID - f * VS_HALF} y2={MID - f * VS_HALF} />{/each}
            <line class="needle" x1={altW - 8} x2={altW - 8} y1={MID} y2={MID - vsDeflection(vs) * VS_HALF} />
          </g>
        {/if}
      </svg>
      <span class="read" class:none={altText === null}>{altText ?? "-----"}</span>
    </div>
    <span class="cap">ALT ft</span>
  </div>

  <dl class="sr-only">
    <div><dt>Ground speed</dt><dd>{live.tracked ? fmtSpeed(live.speedKt) : "unavailable"}</dd></div>
    <div><dt>Altitude</dt><dd>{live.tracked ? fmtAltFull(live.altFt, live.onGround) : "unavailable"}</dd></div>
    <div><dt>Vertical rate</dt><dd>{live.tracked ? fmtVrate(live.vrate) : "unavailable"}</dd></div>
    <div><dt>Track</dt><dd>{live.tracked && live.track !== null ? fmtTrack(live.track) : "unavailable"}</dd></div>
    {#if freshness === "stale"}<div><dt>Data</dt><dd>stale, the last position fix is {deckAge(freshness, live.ageS)}</dd></div>{/if}
  </dl>
</div>

<style>
  /* Cockpit display convention, not the brand: white data, green for what is live, magenta for the route, cyan for
     your selection, amber when the data is stale. The surface stays dark in both themes, like the instrument it is. */
  .deck {
    --deck-panel: #07090b;
    --deck-bezel: #2b3038;
    --deck-label: #9aa3ad;
    --deck-data: #eef1f4;
    --deck-green: #35d07f;
    --deck-magenta: #e061e8;
    --deck-cyan: #4fd6e8;
    --deck-amber: #ffb020;
    --deck-sans: "B612", system-ui, sans-serif;
    --deck-mono: "B612 Mono", ui-monospace, monospace;
    --live: var(--deck-data);
    --live-green: var(--deck-green);
    --accent-text: var(--deck-cyan); /* focus rings inside the deck */
    display: grid;
    grid-template-columns: 96px minmax(0, 1fr) 124px;
    grid-template-areas:
      "spd head alt"
      "spd alert alt"
      "spd arc alt"
      "spd legs alt";
    grid-template-rows: auto auto 1fr auto;
    column-gap: 18px;
    padding: 12px 16px 12px;
    color: var(--deck-data);
    background: var(--deck-panel);
    border: 1px solid var(--deck-bezel);
    border-radius: 6px;
    font: 400 var(--fs-m) / 1.3 var(--deck-sans);
    color-scheme: dark;
  }
  .stale {
    --live: var(--deck-amber);
    --live-green: var(--deck-amber);
  }
  .head {
    grid-area: head;
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  .ident {
    display: flex;
    align-items: baseline;
    gap: 4px 12px;
    flex-wrap: wrap;
    flex: 1;
    min-width: 0;
  }
  h2 {
    margin: 0;
    outline: none; /* focused by script so a screen reader announces it */
    font: 700 var(--fs-xl) / 1 var(--deck-sans);
    letter-spacing: 0.02em;
    color: var(--deck-cyan);
  }
  .ident p {
    margin: 0;
    min-width: 0;
    color: var(--deck-label);
    font-size: var(--fs-s);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .close {
    flex: none;
    width: 40px;
    height: 40px;
    margin: -4px -8px -4px 0;
    border: 0;
    border-radius: var(--radius);
    background: none;
    display: grid;
    place-items: center;
    color: var(--deck-label);
    cursor: pointer;
    transition: color 120ms, background-color 120ms;
  }
  @media (hover: hover) and (pointer: fine) {
    .close:hover {
      color: var(--deck-data);
      background: #12161b;
    }
  }
  .alert {
    grid-area: alert;
    margin: 8px 0 0;
    padding: 6px 10px;
    border: 1px solid #ff5a4f;
    border-radius: var(--radius-sm);
    color: #ff8a80;
    font-weight: 700;
  }

  .tape {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .spd {
    grid-area: spd;
  }
  .alt {
    grid-area: alt;
  }
  .window {
    position: relative;
    height: 192px;
    /* the tape runs on past the window: its ends fade instead of stopping at a hard edge */
    mask-image: linear-gradient(transparent, #000 16%, #000 84%, transparent);
  }
  .tape svg {
    display: block;
    overflow: hidden;
  }
  .tape line {
    stroke: var(--deck-label);
    stroke-width: 1.5;
  }
  .tape text {
    fill: var(--live);
    font: 400 12px var(--deck-mono);
  }
  .read {
    position: absolute;
    top: 50%;
    transform: translateY(-50%);
    padding: 4px 7px;
    border: 2px solid var(--live);
    border-radius: 2px;
    background: var(--deck-panel);
    color: var(--live);
    font: 700 22px / 1 var(--deck-mono);
    white-space: nowrap;
  }
  .read.none,
  .lost .read {
    color: var(--deck-label);
    border-color: var(--deck-bezel);
  }
  .spd .read {
    right: 0;
  }
  .alt .read {
    left: 0;
  }
  .cap {
    height: 18px;
    font: 400 var(--fs-xs) / 18px var(--deck-mono);
    color: var(--deck-label);
    white-space: nowrap;
  }
  .spd .cap {
    text-align: right;
  }
  .vs-read {
    color: var(--live-green);
  }
  .vsi .scale {
    stroke: var(--deck-bezel);
  }
  .vsi .needle {
    stroke: var(--live-green);
    stroke-width: 3;
  }

  .arc {
    grid-area: arc;
    align-self: center;
    min-height: 0;
  }
  .arc svg {
    display: block;
    width: 100%;
    max-width: 460px;
    height: 118px;
    margin: 0 auto;
  }
  .arc.none svg {
    opacity: 0.4;
  }
  .arc .ring {
    fill: none;
    stroke: var(--deck-label);
    stroke-width: 1.5;
  }
  .arc line {
    stroke: var(--deck-label);
    stroke-width: 1.5;
  }
  .arc text {
    fill: var(--live);
    font: 400 13px var(--deck-mono);
  }
  .arc .trk {
    font-size: 15px;
  }
  .lubber {
    fill: var(--live);
  }
  .bearing {
    fill: var(--deck-magenta);
  }

  .legs {
    grid-area: legs;
    display: grid;
    grid-template-columns: repeat(5, auto);
    justify-content: space-between;
    gap: 6px 14px;
    margin: 0;
  }
  .legs div {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .legs dt {
    font-size: var(--fs-xs);
    color: var(--deck-label);
  }
  .legs dd {
    margin: 0;
    font: 400 17px / 1.25 var(--deck-mono);
    white-space: nowrap;
  }
  .legs .route dd span {
    color: var(--deck-magenta);
  }
  .legs .route dd .off {
    color: var(--deck-label);
  }
  .legs .na,
  .legs .route dd .na {
    color: var(--deck-label);
  }
  .stale .age dd {
    color: var(--deck-amber);
  }
  .lost .age dd {
    color: var(--deck-amber);
  }

  /* the phone: the ident takes the full width above the instruments, the legs go two by two */
  @media (max-width: 899px) {
    .deck {
      grid-template-columns: 66px minmax(0, 1fr) 88px;
      grid-template-areas:
        "head head head"
        "alert alert alert"
        "spd arc alt"
        "spd legs alt";
      column-gap: 8px;
      padding: 4px 10px 12px;
      border: 0;
      border-radius: 0;
    }
    /* callsign, view switch and close on one line, the type and operator on the full width below */
    .head {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto auto;
      grid-template-areas: "title toggle close" "sub sub sub";
      column-gap: 8px;
      margin-bottom: 6px;
    }
    .ident {
      display: contents;
    }
    h2 {
      grid-area: title;
      font-size: 22px;
      overflow-wrap: anywhere;
    }
    .ident p {
      grid-area: sub;
      margin-top: 2px;
    }
    .head > :global(.toggle) {
      grid-area: toggle;
    }
    .close {
      grid-area: close;
    }
    .read {
      font-size: 18px;
      padding: 3px 5px;
    }
    .legs {
      grid-template-columns: 1fr 1fr;
      gap: 6px 8px;
    }
    .legs .route {
      grid-column: 1 / -1;
    }
    .legs dd {
      font-size: 15px;
    }
    .arc svg {
      height: auto;
    }
  }
</style>
