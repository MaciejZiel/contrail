import { describe, expect, it } from "vitest";
import { INITIAL_STATUS, type FeedStatus } from "../src/core/poller";
import { detail, label, tone } from "../src/ui/freshness";

const st = (o: Partial<FeedStatus>): FeedStatus => ({ ...INITIAL_STATUS, state: "live", tiles: 8, freshTiles: 2, ...o });

describe("freshness pill", () => {
  it("is calm and green while the median age is under a minute", () => {
    const s = st({ medianAgeS: 20, oldestAgeS: 80 });
    expect(label(s, 171)).toBe("Live · 171 aircraft");
    expect(tone(s)).toBe("ok");
  });
  it("states the median age instead of claiming it updated recently", () => {
    const s = st({ state: "aging", medianAgeS: 540, oldestAgeS: 100 });
    expect(label(s, 5)).toBe("9 min behind · 5 aircraft");
    expect(label(s, 5)).not.toMatch(/Updated/);
    expect(tone(s)).toBe("neutral");
  });
  it("turns amber when the oldest area is older than two minutes, never red", () => {
    const s = st({ state: "aging", medianAgeS: 300, oldestAgeS: 540 });
    expect(tone(s)).toBe("warn");
    expect(label(s, 5)).toBe("5 min behind · 5 aircraft");
    expect(tone(st({ state: "old", medianAgeS: 800, oldestAgeS: 900 }))).toBe("warn");
  });
  it("is red only when the feed is down", () => {
    const s = st({ state: "offline", tiles: 0, error: "x" });
    expect(tone(s)).toBe("bad");
    expect(label(s, 0)).toBe("Can't reach the traffic feed, retrying");
  });
  it("shows median and oldest age in the tooltip", () => {
    expect(detail(st({ medianAgeS: 540, oldestAgeS: 600, newestAgeS: 30 }))).toMatch(/Median data age 9 min, oldest area 10 min/);
  });

  it("turns red when the server's source has stopped, with the age of its last success", () => {
    const s = st({ state: "old", medianAgeS: 1600, oldestAgeS: 1700, newestAgeS: 1626, source: { lastSuccessAgeS: 1626, maxAgeS: 900 } });
    expect(tone(s)).toBe("bad");
    expect(label(s, 318)).toBe("No new data for 27 min · 318 aircraft");
    expect(detail(s)).toMatch(/last successful fetch from the ADS-B source was 27 min ago/);
  });
  it("tells a dead source apart from a slow first load", () => {
    const slow = st({ state: "slow", tiles: 0, source: { lastSuccessAgeS: 12, maxAgeS: 900 } });
    expect(tone(slow)).toBe("warn");
    expect(label(slow, 0)).toBe("Still waiting for traffic data");
    const dead = st({ state: "slow", tiles: 0, source: { lastSuccessAgeS: 4000, maxAgeS: 900 } });
    expect(tone(dead)).toBe("bad");
    expect(label(dead, 0)).toBe("No new data for 67 min");
  });
  it("trusts fresh tiles over an older status: an idle server that just woke up is not stalled", () => {
    const s = st({ medianAgeS: 8, oldestAgeS: 12, newestAgeS: 4, source: { lastSuccessAgeS: 7200, maxAgeS: 900 } });
    expect(tone(s)).toBe("ok");
    expect(label(s, 40)).toBe("Live · 40 aircraft");
  });
  it("stays calm while the source is behind by less than the max age", () => {
    const s = st({ medianAgeS: 20, oldestAgeS: 80, source: { lastSuccessAgeS: 300, maxAgeS: 900 } });
    expect(tone(s)).toBe("ok");
  });
});
