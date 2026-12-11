/** How old data may get before it is drawn as a grey ghost and then hidden (the server drops tiles at the same age). */
export const limits = { dimAfterS: 600, hideAfterS: 900 };

/** What the server knows about its own source: how long ago its last tile fetch succeeded (null: not yet). */
export interface SourceState {
  lastSuccessAgeS: number | null;
  /** Data older than this is stale. */
  maxAgeS: number;
}

/**
 * Read the server status: aligns the limits with its `max_age_s` and `ghost_age_s` (keeping the defaults when
 * the status cannot be read) and returns the state of its source, or null when the status is unavailable.
 */
export async function loadLimits(baseUrl: string, signal?: AbortSignal): Promise<SourceState | null> {
  try {
    const res = await fetch(`${baseUrl}api/v1/status`, { signal, cache: "no-store" });
    if (!res.ok) return null;
    const body = (await res.json()) as { max_age_s?: number; ghost_age_s?: number; last_success_age_s?: number | null };
    const max = body.max_age_s;
    if (typeof max === "number" && max >= 60) {
      limits.dimAfterS = Math.round(max * (2 / 3));
      // older servers have no ghost window: they stop serving a tile at max_age_s
      const ghost = body.ghost_age_s;
      limits.hideAfterS = typeof ghost === "number" && ghost >= max ? ghost : max;
    }
    const last = body.last_success_age_s;
    return {
      lastSuccessAgeS: typeof last === "number" ? last : null,
      maxAgeS: typeof max === "number" && max >= 60 ? max : limits.hideAfterS,
    };
  } catch {
    return null; /* keep defaults */
  }
}

/** 1 = fresh, 0.5 = old (a grey ghost at its last known position), 0 = too old to show. */
export function staleOpacity(ageS: number): number {
  if (ageS >= limits.hideAfterS) return 0;
  return ageS >= limits.dimAfterS ? 0.5 : 1;
}
