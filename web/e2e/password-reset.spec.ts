import { expect, test } from "@playwright/test";

test("sign-in links to password reset, and a stale reset link explains what to do", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("link", { name: "Forgot password?" }).click();
  await expect(page).toHaveURL(/\/forgot-password$/);
  await expect(page.getByLabel("Email")).toBeVisible();
  await expect(page.getByRole("button", { name: "Email me a reset link" })).toBeVisible();

  await page.goto("/reset-password");
  await expect(page.getByTestId("reset-expired")).toBeVisible();
  await page.getByRole("link", { name: "Send a new one" }).click();
  await expect(page).toHaveURL(/\/forgot-password$/);
});
