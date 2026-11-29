import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { holidayActive, holidayFlagOn, inHolidayWindow } from "../src/lib/holiday";
import { login } from "./session";

/** The December winter theme: on inside Dec 1 – Jan 6, off outside it, quiet for reduced motion. */

const SHOTS = "../artifacts/holiday-theme";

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
  return violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id);
}

test("date window, flag and excluded pages", () => {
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
});

test("theme is on in December, with snow, readable and without side scroll", async ({ page }, info) => {
  await pinDate(page, "2026-12-15T12:00:00");
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-holiday", "on");
  await expect(page.getByTestId("holiday-snow")).toBeAttached();
  await noSideScroll(page);
  expect(await seriousAxe(page)).toEqual([]);
  if (info.project.name === "desktop") await page.screenshot({ path: `${SHOTS}/home.png` });
  if (info.project.name === "mobile") await page.screenshot({ path: `${SHOTS}/phone-home.png`, fullPage: true });
});

test("theme is off outside the window", async ({ page }) => {
  await pinDate(page, "2026-11-15T12:00:00");
  await page.goto("/");
  await expect(page.getByRole("main")).toBeVisible();
  await expect(page.locator("html")).not.toHaveAttribute("data-holiday", /.*/);
  await expect(page.getByTestId("holiday-snow")).toHaveCount(0);
});

test("reduced motion keeps the theme but drops the snowfall", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await pinDate(page, "2026-12-20T12:00:00");
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-holiday", "on");
  await expect(page.getByTestId("holiday-snow")).toHaveCount(0);
});

test("student dashboard in December", async ({ browser, page: initial }, info) => {
  const page = await login(browser, "student@demo.gsht", initial.viewportSize());
  await pinDate(page, "2026-12-15T12:00:00");
  await page.goto("/student");
  await expect(page.locator("html")).toHaveAttribute("data-holiday", "on");
  await page.waitForLoadState("load");
  await page.waitForTimeout(800);
  await noSideScroll(page);
  expect(await seriousAxe(page)).toEqual([]);
  if (info.project.name === "desktop") await page.screenshot({ path: `${SHOTS}/dashboard.png` });
  if (info.project.name === "mobile") await page.screenshot({ path: `${SHOTS}/phone-dashboard.png` });
  await page.context().close();
});
