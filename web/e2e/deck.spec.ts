import { expect, type Page, test } from "@playwright/test";
import { openMap, pickVisibleMover } from "./helpers";

/** Colour of the route ahead, or null until the map has loaded its style and added the route layers. */
const routeColor = (page: Page) =>
  page.evaluate(() => {
    const m = (window as any).__flights.map;
    return m.getLayer("route-remaining") ? (m.getPaintProperty("route-remaining", "line-color") as string) : null;
  });

test.beforeEach(async ({ page }) => {
  await page.route("https://api.planespotters.net/**", (r) =>
    r.fulfill({ status: 200, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: '{"photos":[]}' }),
  );
});

test("the flight deck view can be switched on and off, is remembered and is part of the URL", async ({ page }) => {
  const violations: string[] = [];
  page.on("console", (m) => {
    if (/content security policy/i.test(m.text())) violations.push(m.text());
  });
  await openMap(page, "c=50,10&z=7");
  const target = await pickVisibleMover(page);
  await page.mouse.click(target.x, target.y);
  const panel = page.getByTestId("aircraft-panel");
  await expect(panel.getByText("ICAO24")).toBeVisible(); // the standard view is the default

  const views = panel.getByRole("group", { name: "Flight panel view" });
  await expect(views.getByRole("button", { name: "Standard" })).toHaveAttribute("aria-pressed", "true");
  await views.getByRole("button", { name: "Flight deck" }).click();

  const deck = page.getByTestId("flight-deck");
  await expect(deck).toBeVisible();
  await expect(panel.getByText("ICAO24")).toHaveCount(0);
  const deckButton = page.getByRole("group", { name: "Flight panel view" }).getByRole("button", { name: "Flight deck" });
  await expect(deckButton).toHaveAttribute("aria-pressed", "true");
  await expect(deckButton).toBeFocused(); // the keyboard stays on the switch
  // live values as text for screen readers, the readouts drawn for the eye, the identity on top
  await expect(deck.locator("dt", { hasText: "Ground speed" })).toHaveCount(1);
  await expect(deck.locator(".spd .read")).toHaveText(/^\d+$/);
  await expect(deck.locator(".alt .read")).toHaveText(/^(\d+|GND)$/);
  await expect(deck.getByRole("heading", { level: 2 })).not.toHaveText("");
  await expect.poll(() => new URL(page.url()).searchParams.get("fd")).toBe("1");
  expect(await page.evaluate(() => localStorage.getItem("contrail.panelView"))).toBe("deck");
  // the map follows the cockpit colour code: the route ahead is magenta
  await expect.poll(() => routeColor(page)).toBe("#e061e8");

  // remembered: a plain link to the aircraft opens the deck again
  const hex = target.hex.toString(16).padStart(6, "0");
  await page.goto(`/?e2e=1&bm=offline&c=50,10&z=7&s=${hex}`);
  await expect(page.getByTestId("flight-deck")).toBeVisible();

  // and back to the standard panel, which leaves the URL
  await page.getByRole("button", { name: "Standard" }).click();
  await expect(page.getByTestId("aircraft-panel").getByText("ICAO24")).toBeVisible();
  await expect(page.getByTestId("flight-deck")).toHaveCount(0);
  await expect.poll(() => new URL(page.url()).searchParams.get("fd")).toBeNull();
  // after the reload the panel can be up before the map has its layers: wait for them, then check the colour
  await expect.poll(() => routeColor(page)).not.toBeNull();
  expect(await routeColor(page)).not.toBe("#e061e8");
  expect(await page.evaluate(() => localStorage.getItem("contrail.panelView"))).toBe("standard");
  expect(violations).toEqual([]);
});

test("a shared link with fd=1 opens the flight deck for a visitor who never chose it", async ({ page }) => {
  await openMap(page, "c=50,10&z=7");
  const target = await pickVisibleMover(page);
  const hex = target.hex.toString(16).padStart(6, "0");
  await page.goto(`/?e2e=1&bm=offline&c=50,10&z=7&s=${hex}&fd=1`);
  await expect(page.getByTestId("flight-deck")).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("contrail.panelView"))).toBeNull(); // a link does not change the stored choice
});
