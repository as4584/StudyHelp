import { expect, test } from "@playwright/test";
import { login } from "./session";

test("an admin searches for a user by email and sees what they can do", async ({ browser, page: initial }) => {
  const page = await login(browser, "admin@demo.gsht", initial.viewportSize());
  await page.goto("/admin");
  await page.getByTestId("admin-user-search").fill("STUDENT@demo");
  const rows = page.getByTestId("admin-user");
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText("Maya Chen");
  await expect(rows.first()).toContainText("student@demo.gsht");
  await rows
    .first()
    .getByRole("button", { name: /Actions/ })
    .click();
  const actions = page.getByTestId("admin-user-actions");
  await expect(actions.getByRole("button", { name: "Suspend" })).toBeVisible();
  await expect(actions.getByRole("button", { name: "Send password reset" })).toBeVisible();
  await actions.getByRole("button", { name: "Make admin" }).click();
  await expect(actions).toContainText("Give Maya Chen full admin rights?");
  await actions.getByRole("button", { name: "Cancel" }).click();
  await expect(actions.getByRole("button", { name: "Make admin" })).toBeVisible();
  await page.getByTestId("admin-user-search").fill("nobody-matches-this");
  await expect(page.getByText("No one matches that search.")).toBeVisible();
  await page.context().close();
});

test("/help answers common questions and is linked from the footer", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("contentinfo").getByRole("link", { name: "Help", exact: true }).click();
  await page.waitForURL(/\/help$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Help");
  for (const h of ["Getting started", "Students", "Parents", "Tutors", "Account", "Safety", "Contact"])
    await expect(page.getByRole("heading", { level: 2, name: h })).toBeVisible();
  await expect(page.getByTestId("help-draft-note")).toHaveText("Policies are being finalized.");
  await page.getByText("Refunds and cancellations").click();
  await expect(page.getByTestId("help-refunds")).toContainText("You cancel 12 hours or more before the session");
  await expect(
    page.getByTestId("help-contact").getByRole("link", { name: "ed@globalstudyhelptutor.com" }),
  ).toBeVisible();
  const sitemap = await (await page.request.get("/sitemap.xml")).text();
  expect(sitemap).toContain("/help");
});
