import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { holidayActive, holidayFlagOn, inHolidayWindow, sceneLayout } from "../src/lib/holiday";
import { login } from "./session";

/** The December pixel-art room: on Dec 1 – Jan 6 only, still for reduced motion, never on calls. */

const SHOTS = "../artifacts/holiday-theme";
const DECEMBER = "2026-12-15T20:00:00";

async function pinDate(page: Page, iso: string) {
  await page.addInitScript((d) => {
    (window as unknown as { __HOLIDAY_NOW__: string }).__HOLIDAY_NOW__ = d;
  }, iso);
}

async function noSideScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

async function seriousAxe(page: Page): Promise<string[]> {
  const { violations } = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  return violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map(
      (v) =>
        `${v.id}: ${v.nodes
          .slice(0, 3)
          .map((n) => n.any.map((a) => a.message).join("; ") || n.target.join(" "))
          .join(" | ")}`,
    );
}

/** Waits until the scene has drawn (the room's top-left ceiling pixel is no longer blank). */
async function sceneDrawn(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(() => {
        const c = document.querySelector<HTMLCanvasElement>("[data-testid=holiday-scene] canvas");
        return c ? c.getContext("2d")!.getImageData(160, 100, 1, 1).data[3] : 0;
      }),
    )
    .toBe(255);
}

test("date window, flag, excluded pages and scene fit", () => {
  expect(inHolidayWindow(new Date(2026, 11, 1))).toBe(true);
  expect(inHolidayWindow(new Date(2026, 11, 31, 23, 59))).toBe(true);
  expect(inHolidayWindow(new Date(2027, 0, 6, 23))).toBe(true);
  expect(inHolidayWindow(new Date(2027, 0, 7))).toBe(false);
  expect(inHolidayWindow(new Date(2026, 10, 30))).toBe(false);
  expect(inHolidayWindow(new Date(2026, 6, 4))).toBe(false);
  expect(holidayFlagOn(undefined)).toBe(true);
  expect(holidayFlagOn("on")).toBe(true);
  for (const off of ["off", "OFF", "0", "false", "no"]) expect(holidayFlagOn(off)).toBe(false);
  const dec = new Date(2026, 11, 15);
  expect(holidayActive(dec, "/", "on")).toBe(true);
  expect(holidayActive(dec, "/", "off")).toBe(false);
  expect(holidayActive(dec, "/tasks/abc/call", "on")).toBe(false);
  expect(holidayActive(dec, "/tasks/abc", "on")).toBe(true);
  // Whole-number scale; scene always spans the width; fireplace (x 136) and tree (x 300) stay in view.
  for (const [vw, vh] of [
    [1440, 900],
    [1280, 720],
    [820, 1180],
    [393, 852],
    [852, 393],
    [320, 568],
  ]) {
    const { s, left } = sceneLayout(vw, vh);
    expect(Number.isInteger(s)).toBe(true);
    expect(left).toBeLessThanOrEqual(0);
    expect(left + 320 * s).toBeGreaterThanOrEqual(vw);
    if (vw >= 300) {
      expect(left + 150 * s).toBeGreaterThanOrEqual(0);
      expect(left + 298 * s).toBeLessThanOrEqual(vw);
    }
  }
});

test("scene shows in December, animates, stays readable without side scroll", async ({ page }) => {
  await pinDate(page, DECEMBER);
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-holiday", "on");
  const scene = page.getByTestId("holiday-scene");
  await expect(scene).toHaveAttribute("data-animated", "true");
  await sceneDrawn(page);
  await noSideScroll(page);
  expect(await seriousAxe(page)).toEqual([]);
});

test("scene is absent outside the window", async ({ page }) => {
  await pinDate(page, "2026-11-15T12:00:00");
  await page.goto("/");
  await expect(page.getByRole("main")).toBeVisible();
  await expect(page.locator("html")).not.toHaveAttribute("data-holiday", /.*/);
  await expect(page.getByTestId("holiday-scene")).toHaveCount(0);
});

test("reduced motion shows one still frame", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await pinDate(page, DECEMBER);
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-holiday", "on");
  await sceneDrawn(page);
  await expect(page.getByTestId("holiday-scene")).toHaveAttribute("data-animated", "false");
});

test("student dashboard in December stays readable", async ({ browser, page: initial }, info) => {
  const page = await login(browser, "student@demo.gsht", initial.viewportSize());
  await pinDate(page, DECEMBER);
  await page.goto("/student");
  await expect(page.locator("html")).toHaveAttribute("data-holiday", "on");
  await sceneDrawn(page);
  await page.waitForTimeout(800);
  await noSideScroll(page);
  expect(await seriousAxe(page)).toEqual([]);
  if (info.project.name === "desktop") {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${SHOTS}/dashboard-1440x900.png` });
  }
  await page.context().close();
});

for (const [who, path] of [
  ["tutor@demo.gsht", "/tutor"],
  ["admin@demo.gsht", "/admin"],
]) {
  test(`${path} in December stays readable`, async ({ browser, page: initial }) => {
    const page = await login(browser, who, initial.viewportSize());
    await pinDate(page, DECEMBER);
    await page.goto(path);
    await expect(page.locator("html")).toHaveAttribute("data-holiday", "on");
    await sceneDrawn(page);
    await page.waitForTimeout(800);
    await noSideScroll(page);
    expect(await seriousAxe(page)).toEqual([]);
    await page.context().close();
  });
}

test("screenshots and animation frames", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "one set of screenshots is enough");
  await pinDate(page, DECEMBER);
  const sizes: [string, number, number][] = [
    ["desktop-1440x900", 1440, 900],
    ["laptop-1280x720", 1280, 720],
    ["ipad-portrait-820x1180", 820, 1180],
    ["iphone-portrait-393x852", 393, 852],
    ["iphone-landscape-852x393", 852, 393],
  ];
  for (const [name, width, height] of sizes) {
    await page.setViewportSize({ width, height });
    await page.goto("/");
    await sceneDrawn(page);
    await page.waitForTimeout(400);
    await noSideScroll(page);
    await page.screenshot({ path: `${SHOTS}/home-${name}.png` });
  }
  // Raw scene frames (no page on top) for the animation GIF.
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto("/");
  await sceneDrawn(page);
  for (let i = 0; i < 36; i++) {
    const data = await page.evaluate(() =>
      document.querySelector<HTMLCanvasElement>("[data-testid=holiday-scene] canvas")!.toDataURL("image/png"),
    );
    const { writeFileSync, mkdirSync } = await import("node:fs");
    mkdirSync(`${SHOTS}/frames`, { recursive: true });
    writeFileSync(`${SHOTS}/frames/f${String(i).padStart(2, "0")}.png`, Buffer.from(data.split(",")[1], "base64"));
    await page.waitForTimeout(83);
  }
});
