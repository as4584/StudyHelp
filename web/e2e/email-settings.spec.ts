import { expect, test, type Page } from "@playwright/test";
import { call, login } from "./session";

// Email settings: each kind of email can be turned off and back on, and it sticks.
test.describe.configure({ mode: "serial" });

async function noSideScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(1);
}

test("a student turns offer emails off and back on", async ({ browser, page: initial }) => {
  const student = await login(browser, "student@demo.gsht", initial.viewportSize());
  // Reached from the account controls on every page.
  await student.getByRole("link", { name: "Settings", exact: true }).first().click();
  await student.getByRole("link", { name: "Email settings" }).click();
  await student.waitForURL(/\/settings\/notifications$/);
  await expect(student.getByRole("heading", { name: "Email settings" })).toBeVisible();
  await noSideScroll(student);

  const offers = student.getByRole("checkbox", { name: /New offers/ });
  const chat = student.getByRole("checkbox", { name: /Chat messages/ });
  await expect(offers).toBeChecked();
  await expect(chat).toBeChecked();
  // Tutor-only emails aren't offered to a student.
  await expect(student.getByRole("checkbox", { name: /You were hired/ })).toHaveCount(0);

  await offers.click();
  await expect(student.getByText("New offers emails are off.")).toBeVisible();
  await expect(offers).not.toBeChecked();
  await student.reload();
  await expect(student.getByRole("checkbox", { name: /New offers/ })).not.toBeChecked();
  await expect(student.getByRole("checkbox", { name: /Chat messages/ })).toBeChecked();
  const prefs = await call(student, "/me/notifications");
  expect(prefs.items.find((i: { kind: string }) => i.kind === "offer_received").enabled).toBe(false);

  await student.getByRole("checkbox", { name: /New offers/ }).click();
  await expect(student.getByText("New offers emails are on.")).toBeVisible();
  await expect(student.getByRole("checkbox", { name: /New offers/ })).toBeChecked();
  await student.context().close();
});

test("a tutor sees the emails that apply to tutors", async ({ browser, page: initial }) => {
  const tutor = await login(browser, "tutor@demo.gsht", initial.viewportSize());
  await tutor.goto("/settings/notifications");
  await expect(tutor.getByRole("checkbox", { name: /You were hired/ })).toBeChecked();
  await expect(tutor.getByRole("checkbox", { name: /Payments/ })).toBeVisible();
  await expect(tutor.getByRole("checkbox", { name: /New offers/ })).toHaveCount(0);
  await noSideScroll(tutor);
  await tutor.context().close();
});

test("an unsubscribe link asks first and refuses a bad code", async ({ page }) => {
  await page.goto("/unsubscribe");
  await expect(page.getByText("This link is missing its code.")).toBeVisible();
  await page.goto("/unsubscribe?token=forged.token-value");
  await expect(page.getByRole("heading", { name: "Stop these emails?" })).toBeVisible();
  await noSideScroll(page);
  await page.getByRole("button", { name: "Unsubscribe" }).click();
  await expect(page.getByText("This unsubscribe link isn't valid.", { exact: false })).toBeVisible();
});
