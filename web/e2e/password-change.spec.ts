import { expect, test, type Page } from "@playwright/test";

import { login } from "./session";

/**
 * Changing a password goes from the browser straight to the sign-in service. These tests stand in for
 * that service's answers (refused, slow, accepted) and check the person is always told the truth:
 * a real reason when it is refused, and an honest "we can't tell" when nothing comes back.
 * Regression for an owner whose change "timed out" and who could not tell which password was live.
 */

const USER = "**/auth/v1/user";

async function openChangeForm(page: Page) {
  await page.goto("/settings");
  await page.getByRole("button", { name: "Change password" }).click();
  await page.getByLabel("New password").fill("a-brand-new-passphrase-42");
  await page.getByLabel("Type it again").fill("a-brand-new-passphrase-42");
}

const save = (page: Page) => page.getByRole("button", { name: /Save new password|Saving/ });

for (const [name, code, shown] of [
  ["same as the current one", "same_password", /already your current password/i],
  ["too weak or breached", "weak_password", /too easy to guess/i],
  ["needs a fresh sign-in", "reauthentication_needed", /sign in again/i],
] as const) {
  test(`a refused password change says why: ${name}`, async ({ browser, page: initial }) => {
    const page = await login(browser, "student@demo.gsht", initial.viewportSize());
    await page.route(USER, (route) =>
      route.request().method() === "PUT"
        ? route.fulfill({
            status: 422,
            contentType: "application/json",
            body: JSON.stringify({ code: 422, error_code: code, msg: "refused" }),
          })
        : route.continue(),
    );
    await openChangeForm(page);
    await save(page).click();
    await expect(page.getByRole("alert").filter({ hasText: shown })).toBeVisible();
    await expect(page.getByRole("button", { name: "Save new password" })).toBeEnabled();
  });
}

test("when the service never answers, we say we can't tell instead of spinning forever", async ({
  browser,
  page: initial,
}) => {
  const page = await login(browser, "student@demo.gsht", initial.viewportSize());
  await page.route(USER, (route) => (route.request().method() === "PUT" ? undefined : route.continue()));
  await openChangeForm(page);
  await page.clock.install();
  await save(page).click();
  await expect(page.getByRole("button", { name: "Saving…" })).toBeDisabled();
  await page.clock.fastForward(21_000);
  await expect(page.getByRole("alert").filter({ hasText: /can't tell if your password changed/i })).toBeVisible();
  await expect(page.getByRole("button", { name: "Save new password" })).toBeEnabled();
});

test("an accepted password change is confirmed", async ({ browser, page: initial }) => {
  const page = await login(browser, "student@demo.gsht", initial.viewportSize());
  await page.route(USER, async (route) => {
    if (route.request().method() !== "PUT") return route.continue();
    const res = await route.fetch({ method: "GET" }); // current user record, as the service would return it
    return route.fulfill({ status: 200, contentType: "application/json", body: await res.text() });
  });
  await openChangeForm(page);
  await save(page).click();
  await expect(page.getByText("Your password is changed.")).toBeVisible();
});
