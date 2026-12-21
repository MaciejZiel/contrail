import { afterEach, describe, expect, it, vi } from "vitest";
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
  initialPanelView,
  loadPanelView,
  parsePanelView,
  PANEL_VIEW_KEY,
  savePanelView,
  STALE_AFTER_S,
  tapeBase,
  tapeShift,
  tapeTicks,
  vsDeflection,
} from "../src/panel/deck";
import { OLDEST_WARN_S } from "../src/ui/freshness";

describe("panel view choice", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("only a stored 'deck' selects the flight deck", () => {
    expect(parsePanelView("deck")).toBe("deck");
    expect(parsePanelView("standard")).toBe("standard");
    expect(parsePanelView(null)).toBe("standard");
    expect(parsePanelView("Deck")).toBe("standard");
  });

  it("a link with fd=1 wins over the stored choice, otherwise the stored choice", () => {
    expect(initialPanelView(true, "standard")).toBe("deck");
    expect(initialPanelView(false, "deck")).toBe("deck");
    expect(initialPanelView(false, "standard")).toBe("standard");
  });

  it("remembers the choice in localStorage and survives blocked storage", () => {
    const mem = new Map<string, string>();
    vi.stubGlobal("localStorage", { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v) });
    expect(loadPanelView()).toBe("standard");
    savePanelView("deck");
    expect(mem.get(PANEL_VIEW_KEY)).toBe("deck");
    expect(loadPanelView()).toBe("deck");
    vi.stubGlobal("localStorage", {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
    });
    expect(loadPanelView()).toBe("standard");
    expect(() => savePanelView("deck")).not.toThrow();
  });
});

describe("tapes", () => {
  it("draws ticks around the nearest step, higher values above the centre", () => {
    const base = tapeBase(448, 10);
    expect(base).toBe(450);
    const ticks = tapeTicks(base, 10, 20, 9, 96);
    const at = (v: number) => ticks.find((t) => t.value === v);
    expect(at(450)?.y).toBe(0);
    expect(at(460)?.y).toBe(-9);
    expect(at(440)?.y).toBe(9);
    expect(at(460)?.major).toBe(true);
    expect(at(450)?.major).toBe(false);
    // the window plus one step either side, so sliding never shows a gap
    const ys = ticks.map((t) => t.y);
    expect(Math.min(...ys)).toBeLessThanOrEqual(-96 - 9 / 2);
    expect(Math.max(...ys)).toBeGreaterThanOrEqual(96 + 9 / 2);
  });

  it("leaves out values below the minimum", () => {
    const ticks = tapeTicks(tapeBase(30, 10), 10, 20, 9, 96);
    expect(Math.min(...ticks.map((t) => t.value))).toBe(0);
  });

  it("slides the ticks so the value sits on the centre line", () => {
    const value = 448;
    const base = tapeBase(value, 10);
    const shift = tapeShift(value, base, 10, 9);
    // the tick for 450 is drawn 2 kt above the value
    expect(0 + shift).toBeCloseTo(-1.8);
    // and a value exactly on a step needs no shift
    expect(tapeShift(450, 450, 10, 9)).toBe(0);
    // the tick for any value v ends up at -(v - value) / step * px
    for (const t of tapeTicks(base, 10, 20, 9, 96)) expect(t.y + shift).toBeCloseTo((-(t.value - value) / 10) * 9);
  });
});

describe("vertical speed needle", () => {
  it("is non-linear and capped", () => {
    expect(vsDeflection(0)).toBe(0);
    expect(vsDeflection(1000)).toBeCloseTo(0.5);
    expect(vsDeflection(2000)).toBeCloseTo(0.7);
    expect(vsDeflection(6000)).toBeCloseTo(1);
    expect(vsDeflection(12000)).toBe(1);
    expect(vsDeflection(-1500)).toBeCloseTo(-0.6);
  });
});

describe("smoothing", () => {
  it("approaches the target without overshoot and holds on a zero step", () => {
    const v = approach(100, 200, 0.35, 0.35);
    expect(v).toBeGreaterThan(100);
    expect(v).toBeLessThan(200);
    expect(v).toBeCloseTo(100 + 100 * (1 - Math.exp(-1)));
    expect(approach(100, 200, 0, 0.35)).toBe(100);
    expect(approach(100, 200, 100, 0.35)).toBeCloseTo(200);
  });

  it("turns angles the short way round through north", () => {
    const a = approachAngle(350, 10, 0.35, 0.35);
    expect(a > 350 || a < 10).toBe(true);
    expect(approachAngle(350, 10, 100, 0.35)).toBeCloseTo(10);
    expect(approachAngle(10, 350, 100, 0.35)).toBeCloseTo(350);
    expect(approachAngle(359, 1, 0, 1)).toBe(359);
  });
});

describe("freshness", () => {
  it("turns stale at the age the status pill calls an area behind", () => {
    expect(STALE_AFTER_S).toBe(OLDEST_WARN_S);
    expect(deckFreshness(true, 3)).toBe("live");
    expect(deckFreshness(true, OLDEST_WARN_S - 1)).toBe("live");
    expect(deckFreshness(true, OLDEST_WARN_S)).toBe("stale");
    expect(deckFreshness(false, 3)).toBe("lost");
  });

  it("states the age of the fix, or that the aircraft is out of view", () => {
    expect(deckAge("live", 4)).toBe("4 s ago");
    expect(deckAge("stale", 180)).toBe("3 min ago");
    expect(deckAge("lost", 4)).toBe("Not in view");
  });
});

describe("cockpit readouts", () => {
  it("shows plain digits and marks missing data as null", () => {
    expect(deckSpeed(447.6)).toBe("448");
    expect(deckSpeed(null)).toBeNull();
    expect(deckAltitude(35004, false)).toBe("35000");
    expect(deckAltitude(12345, false)).toBe("12350");
    expect(deckAltitude(null, false)).toBeNull();
    expect(deckAltitude(null, true)).toBe("GND");
  });

  it("signs the vertical speed and hides it when level", () => {
    expect(deckVs(1234)).toBe("+1250");
    expect(deckVs(-800)).toBe("−800");
    expect(deckVs(40)).toBeNull();
    expect(deckVs(null)).toBeNull();
  });

  it("pads the track to three digits and wraps 360 to 000", () => {
    expect(deckTrack(5)).toBe("005°");
    expect(deckTrack(110.4)).toBe("110°");
    expect(deckTrack(359.7)).toBe("000°");
    expect(deckTrack(null)).toBeNull();
  });

  it("writes the arrival estimate in Zulu time", () => {
    expect(deckUtc(new Date(Date.UTC(2026, 11, 11, 14, 56, 30)))).toBe("14:56Z");
    expect(deckUtc(new Date(Date.UTC(2026, 11, 11, 4, 5)))).toBe("04:05Z");
  });
});
