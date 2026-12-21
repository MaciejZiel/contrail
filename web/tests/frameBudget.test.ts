import { describe, expect, it } from "vitest";
import { frameIntervalMs } from "../src/map/aircraftLayer";

describe("frameIntervalMs", () => {
  it("waits the longest when zoomed out, where aircraft barely move", () => {
    expect(frameIntervalMs(3)).toBe(250);
    expect(frameIntervalMs(6)).toBe(250);
  });

  it("redraws every display frame when zoomed in", () => {
    expect(frameIntervalMs(14)).toBeLessThan(16);
  });

  it("keeps the fastest aircraft under half a pixel per frame in between", () => {
    const zoom = 11;
    const metresPerPx = 40075016.686 / (512 * 2 ** zoom);
    const step = (300 / metresPerPx) * (frameIntervalMs(zoom) / 1000);
    expect(step).toBeCloseTo(0.5, 5);
  });
});

describe("frameIntervalMs at high latitude", () => {
  it("redraws more often where Mercator magnifies the map", () => {
    expect(frameIntervalMs(10, 60)).toBeCloseTo(frameIntervalMs(10, 0) / 2, 5);
  });
});
