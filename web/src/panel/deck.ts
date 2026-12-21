/**
 * The flight deck view of the aircraft panel: the selected flight drawn as a primary flight display.
 * Pure helpers (view choice, tape and needle geometry, smoothing, cockpit-style formatting) plus a thin storage layer.
 */
import { fmtAge } from "../core/format";
import { OLDEST_WARN_S } from "../ui/freshness";

export type PanelView = "standard" | "deck";

export const PANEL_VIEW_KEY = "contrail.panelView";

/** Anything but a stored "deck" means the standard panel. */
export function parsePanelView(raw: unknown): PanelView {
  return raw === "deck" ? "deck" : "standard";
}

export function loadPanelView(): PanelView {
  try {
    return parsePanelView(localStorage.getItem(PANEL_VIEW_KEY));
  } catch {
    return "standard"; // storage blocked or unavailable
  }
}

export function savePanelView(view: PanelView): void {
  try {
    localStorage.setItem(PANEL_VIEW_KEY, view);
  } catch {
    // the choice then lasts for this visit only
  }
}

/** A link that asks for the flight deck (`fd=1`) wins; otherwise the visitor's stored choice. */
export function initialPanelView(urlDeck: boolean, stored: PanelView): PanelView {
  return urlDeck ? "deck" : stored;
}

export interface Tick {
  value: number;
  /** Offset from the tape's centre line in pixels; negative is up (higher values sit above). */
  y: number;
  major: boolean;
}

/** The tick nearest to ``value``: the tape is drawn around it and slid by {@link tapeShift}. */
export function tapeBase(value: number, step: number): number {
  return Math.round(value / step) * step;
}

/**
 * Ticks of a tape centred on ``base``, covering ``halfPx`` above and below plus one step, so the tape can slide by up
 * to half a step either way without a gap at the edge. Values below ``min`` are left out (no negative speed).
 */
export function tapeTicks(base: number, step: number, majorEvery: number, pxPerStep: number, halfPx: number, min = 0): Tick[] {
  const n = Math.ceil(halfPx / pxPerStep) + 1;
  const out: Tick[] = [];
  for (let k = n; k >= -n; k--) {
    const value = base + k * step;
    if (value < min) continue;
    out.push({ value, y: (0 - k) * pxPerStep, major: value % majorEvery === 0 });
  }
  return out;
}

/** How far (pixels, positive is down) the ticks drawn around ``base`` move so that ``value`` sits on the centre line. */
export function tapeShift(value: number, base: number, step: number, pxPerStep: number): number {
  return ((value - base) / step) * pxPerStep;
}

/**
 * Vertical speed needle deflection as a fraction of the scale (-1..1), non-linear like a cockpit display: the first
 * 1,000 ft/min take half the scale, 1,000 to 2,000 the next fifth, up to 6,000 the rest.
 */
export function vsDeflection(fpm: number): number {
  const v = Math.abs(fpm);
  let f: number;
  if (v <= 1000) f = (0.5 * v) / 1000;
  else if (v <= 2000) f = 0.5 + (0.2 * (v - 1000)) / 1000;
  else f = Math.min(1, 0.7 + (0.3 * (v - 2000)) / 4000);
  return Math.sign(fpm) * f;
}

/** Exponential approach of a shown value to its target; ``tau`` is the time constant in seconds. */
export function approach(current: number, target: number, dt: number, tau: number): number {
  if (dt <= 0) return current;
  return current + (target - current) * (1 - Math.exp(-dt / tau));
}

/** {@link approach} for angles in degrees, the short way round, kept in 0..360. */
export function approachAngle(current: number, target: number, dt: number, tau: number): number {
  let d = (target - current) % 360;
  if (d > 180) d -= 360;
  if (d <= -180) d += 360;
  const next = current + d * (dt <= 0 ? 0 : 1 - Math.exp(-dt / tau));
  return ((next % 360) + 360) % 360;
}

/** Live while the last position fix is recent; amber (stale) from the age at which the status pill calls an area behind. */
export type Freshness = "live" | "stale" | "lost";
export const STALE_AFTER_S = OLDEST_WARN_S;

export function deckFreshness(tracked: boolean, ageS: number): Freshness {
  if (!tracked) return "lost";
  return ageS >= STALE_AFTER_S ? "stale" : "live";
}

/** Readouts: plain digits as on a flight display; null means no data. */
export function deckSpeed(kt: number | null): string | null {
  return kt === null ? null : String(Math.max(0, Math.round(kt)));
}

export function deckAltitude(ft: number | null, onGround: boolean): string | null {
  if (onGround) return "GND";
  return ft === null ? null : String(Math.round(ft / 10) * 10);
}

/** Vertical speed rounded to 50 ft/min, signed with a true minus; null when level (the standard view's threshold). */
export function deckVs(fpm: number | null): string | null {
  if (fpm === null || Math.abs(fpm) < 64) return null;
  const v = Math.round(Math.abs(fpm) / 50) * 50;
  return `${fpm > 0 ? "+" : "−"}${v}`;
}

export function deckTrack(deg: number | null): string | null {
  return deg === null ? null : `${String(Math.round(deg) % 360).padStart(3, "0")}°`;
}

/** Arrival time in the cockpit's own notation, e.g. 14:56Z. */
export function deckUtc(d: Date): string {
  return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}Z`;
}

export function deckAge(freshness: Freshness, ageS: number): string {
  return freshness === "lost" ? "Not in view" : fmtAge(ageS);
}
