import { expect, test } from "@playwright/test";

import { login } from "./session";

test("the gear opens one Settings page with profile, security, emails and data", async ({ browser, page: initial }) => {
  const page = await login(browser, "student@demo.gsht", initial.viewportSize());
  await page.getByRole("link", { name: "Settings", exact: true }).first().click();
  await expect(page).toHaveURL(/\/settings$/);
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await expect(page.getByTestId("settings-email")).toContainText("@");
  await expect(page.getByTestId("settings-profile").getByLabel("Display name")).not.toHaveValue("");
  await expect(page.getByRole("button", { name: "Change password" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Email settings" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Download my data" })).toBeVisible();
  await page.getByRole("button", { name: "Delete my account…" }).click();
  await expect(page.getByRole("button", { name: "Permanently delete" })).toBeDisabled();
});
