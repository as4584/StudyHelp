import { expect, test, type Page } from "@playwright/test";
import { call, login, paidSession } from "./session";

async function noSideScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(1);
}

test("a student filters tutors by language, price and sort", async ({ browser, page: initial }) => {
  const page = await login(browser, "student@demo.gsht", initial.viewportSize());
  await page.goto("/tutors");
  const cards = page
    .getByRole("list", { name: "Tutors" })
    .getByRole("listitem")
    .filter({ has: page.locator("h2") });
  const diego = cards.filter({ hasText: "Diego Ramírez" });
  const aisha = cards.filter({ hasText: "Aisha Bello" });
  await expect(diego).toBeVisible();
  await expect(aisha).toBeVisible();
  await expect(page.getByRole("heading", { name: "Learn in your language" })).toBeVisible();
  await expect(diego.getByText("Speaks Español")).toBeVisible();
  await noSideScroll(page);

  // Language spoken: only the Spanish-speaking tutor.
  await page.getByLabel("Language spoken").selectOption("es");
  await expect(aisha).toHaveCount(0);
  await expect(diego).toBeVisible();
  await page.getByLabel("Language spoken").selectOption("en");
  await expect(diego).toHaveCount(0);
  await expect(aisha).toBeVisible();
  await page.getByLabel("Language spoken").selectOption("");

  // Price band: both demo tutors charge $18/hr.
  await page.getByLabel("Price").selectOption("0-1500");
  await expect(page.getByText("No tutors match these filters yet.")).toBeVisible();
  await page.getByLabel("Price").selectOption("1500-3000");
  await expect(diego).toBeVisible();
  await expect(aisha).toBeVisible();

  // Sort and name search together.
  await page.getByLabel("Sort by").selectOption("price_low");
  await page.getByLabel("Tutor name").fill("aisha");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(aisha).toBeVisible();
  await expect(diego).toHaveCount(0);
  await noSideScroll(page);

  await page.getByRole("button", { name: "Clear" }).click();
  await expect(diego).toBeVisible();
  await expect(aisha).toBeVisible();
  await page.context().close();
});

test("after a finished session the student books the same tutor again", async ({ browser, page: initial }) => {
  const viewport = initial.viewportSize();
  const student = await login(browser, "student@demo.gsht", viewport);
  const tutor = await login(browser, "tutor@demo.gsht", viewport);
  const taskId = await paidSession(student, tutor);
  await call(tutor, `/tasks/${taskId}/deliver`, { note: "Walkthrough and practice set" });
  await call(student, `/tasks/${taskId}/release`, {});

  await student.goto(`/tasks/${taskId}`);
  await student.getByRole("link", { name: /Book again with/ }).click();
  await student.waitForURL(/\/student\/tasks\/new\?/);
  await expect(student.getByTestId("book-again-note")).toContainText("Diego Ramírez");
  await expect(student.getByLabel("Subject")).toHaveValue("Mathematics");
  await noSideScroll(student);

  const title = `Another limits session ${Date.now()}`;
  await student.getByLabel("What do you need help understanding?").fill(title);
  await student.getByLabel("Details").fill("Same worksheet, next chapter.");
  await student.getByRole("checkbox").check();
  await student.getByRole("button", { name: "Post request" }).click();
  await student.waitForURL(/\/tasks\/[0-9a-f-]{36}$/);
  await expect(student.getByTestId("status").first()).toHaveText("open");

  // The invited tutor sees it, marked; another approved tutor does not.
  await tutor.goto("/tutor");
  const row = tutor.getByRole("link", { name: new RegExp(title) });
  await expect(row).toBeVisible();
  await expect(row.getByText("Booked you again")).toBeVisible();
  const other = await login(browser, "tutor2@demo.gsht", viewport);
  await other.goto("/tutor");
  await expect(other.getByRole("heading", { name: "Open requests" })).toBeVisible();
  await other.waitForLoadState("networkidle");
  await expect(other.getByText(title)).toHaveCount(0);

  for (const p of [student, tutor, other]) await p.context().close();
});
