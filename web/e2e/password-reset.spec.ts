import { expect, test } from "@playwright/test";

test("sign-in links to password reset, and a stale reset link explains what to do", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("link", { name: "Forgot password?" }).click();
  await expect(page).toHaveURL(/\/forgot-password$/);
  await expect(page.getByLabel("Email")).toBeVisible();
  await expect(page.getByRole("button", { name: "Email me a reset link" })).toBeVisible();

  await page.goto("/reset-password");
  await expect(page.getByTestId("reset-expired")).toBeVisible();
  await expect(page.getByTestId("reset-expired")).toContainText(/same browser/i);
  await page.getByRole("link", { name: "Send a new one" }).click();
  await expect(page).toHaveURL(/\/forgot-password$/);
});

test("a used or garbled reset link (code or #fragment) explains itself and offers a new one", async ({ page }) => {
  for (const url of ["/reset-password?code=already-used", "/reset-password#access_token=bad&refresh_token=bad"]) {
    await page.goto("about:blank"); // a #fragment-only change would not reload the page
    await page.goto(url);
    await expect(page.getByTestId("reset-expired")).toContainText(/already used/i);
    await expect(page.getByRole("link", { name: "Send a new one" })).toBeVisible();
    await expect(page).not.toHaveURL(/code=|access_token=/); // tokens never linger in the address bar
  }
});
