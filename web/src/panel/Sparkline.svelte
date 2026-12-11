<script lang="ts">
  let {
    title,
    times,
    values,
    color,
    unit,
    now,
    fill = false,
    zero = false,
    big = false,
    format,
  }: {
    title: string;
    times: number[];
    values: Array<number | null>;
    color: string;
    unit: string;
    now: number;
    fill?: boolean;
    zero?: boolean;
    /** The chart the panel is built around: taller, with the value at the larger size. */
    big?: boolean;
    format: (v: number) => string;
  } = $props();

  const W = 300;
  const H = $derived(big ? 120 : 44);
  const PAD = 4;

  const pts = $derived(
    times.map((t, i) => ({ t, v: values[i] ?? null })).filter((p): p is { t: number; v: number } => p.v !== null),
  );
  const t0 = $derived(pts[0]?.t ?? times[0] ?? now);
  const span = $derived(Math.max(60, now - t0));
  const lo = $derived(pts.length ? Math.min(...pts.map((p) => p.v), zero ? 0 : Infinity) : 0);
  const hi = $derived(pts.length ? Math.max(...pts.map((p) => p.v), zero ? 0 : -Infinity) : 1);
  const x = (t: number) => PAD + ((t - t0) / span) * (W - 2 * PAD);
  const y = (v: number) => (hi - lo < 1e-9 ? H / 2 : H - PAD - ((v - lo) / (hi - lo)) * (H - 2 * PAD));
  const line = $derived(pts.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)} ${y(p.v).toFixed(1)}`).join(""));
  const area = $derived(
    pts.length ? `${line}L${x(pts[pts.length - 1]!.t).toFixed(1)} ${H - PAD}L${x(pts[0]!.t).toFixed(1)} ${H - PAD}Z` : "",
  );
  const last = $derived(pts.length ? pts[pts.length - 1]!.v : null);

  /** The time under the pointer, snapped to whole minutes, so the readout steps by one minute instead of jumping between samples. */
  let hoverT = $state<number | null>(null);
  const hoverPoint = $derived.by(() => {
    if (hoverT === null || pts.length < 2) return null;
    const first = pts[0]!;
    const lastPt = pts[pts.length - 1]!;
    const t = Math.min(lastPt.t, Math.max(first.t, hoverT));
    let i = pts.findIndex((p) => p.t >= t);
    if (i <= 0) i = 1;
    const a = pts[i - 1]!;
    const b = pts[i]!;
    const f = b.t === a.t ? 0 : (t - a.t) / (b.t - a.t);
    return { t, v: a.v + (b.v - a.v) * f };
  });

  const whenLabel = (t: number): string => {
    const m = Math.round((now - t) / 60);
    return m === 0 ? "now" : `−${m} min`;
  };

  function onMove(e: PointerEvent): void {
    const r = (e.currentTarget as SVGElement).getBoundingClientRect();
    const t = t0 + ((e.clientX - r.left) / r.width) * span;
    hoverT = now - Math.round((now - t) / 60) * 60;
  }
</script>

<div class="spark" class:big>
  <div class="head">
    <span class="title">{title}{#if hoverPoint}<small class="when"> · {whenLabel(hoverPoint.t)}</small>{/if}</span>
    <span class="val num">
      {#if hoverPoint}
        {format(hoverPoint.v)} {unit}
      {:else if last !== null}
        {format(last)} {unit}
      {:else}
        –
      {/if}
    </span>
  </div>
  {#if pts.length >= 2}
    <svg
      style={`height:${H}px`}
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={`${title} over the last ${Math.max(1, Math.round(span / 60))} minutes, from ${format(pts[0]!.v)} to ${format(pts[pts.length - 1]!.v)} ${unit}`}
      onpointermove={onMove}
      onpointerleave={() => (hoverT = null)}
    >
      {#if zero}<line x1="0" x2={W} y1={y(0)} y2={y(0)} class="zero" />{/if}
      {#if fill}<path d={area} fill={color} opacity="0.2" />{/if}
      <path d={line} fill="none" stroke={color} stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round" />
      {#if hoverPoint}
        <line x1={x(hoverPoint.t)} x2={x(hoverPoint.t)} y1="0" y2={H} class="guide" vector-effect="non-scaling-stroke" />
      {/if}
    </svg>
  {:else}
    <div class="empty" style={`height:${H}px`}>Collecting history, check back in a minute</div>
  {/if}
</div>

<style>
  .spark {
    padding: 12px 14px 10px;
    border-radius: var(--radius);
    background: var(--surface-2);
    min-width: 0;
  }
  .head {
    display: flex;
    flex-wrap: nowrap; /* one line always, so the card does not change height while the pointer moves */
    justify-content: space-between;
    align-items: baseline;
    gap: 2px 8px;
    margin-bottom: 8px;
    min-height: 1.5em;
  }
  /* a half-width card has no room for title and value side by side at body size: value under the title */
  .spark:not(.big) .head {
    flex-direction: column;
    align-items: flex-start;
    gap: 0;
  }
  .val {
    white-space: nowrap;
  }
  .title {
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .title {
    color: var(--text-dim);
    font-size: var(--fs-s);
  }
  .val {
    font-weight: 600;
    font-size: var(--fs-m);
    color: var(--text);
  }
  .big .val {
    font-size: var(--fs-l);
  }
  small {
    color: var(--text-dim);
    font-weight: 400;
    font-size: var(--fs-s);
  }
  svg {
    width: 100%;
    display: block;
    touch-action: pan-y;
  }
  .zero {
    stroke: var(--surface-3);
    stroke-width: 1;
    stroke-dasharray: 3 3;
    vector-effect: non-scaling-stroke;
  }
  .guide {
    stroke: var(--text-dim);
    stroke-width: 1;
  }
  .empty {
    display: grid;
    place-items: center;
    text-align: center;
    padding: 0 8px;
    font-size: var(--fs-s);
    color: var(--text-dim);
    border-radius: var(--radius-sm);
    background: var(--surface-3);
  }
</style>
