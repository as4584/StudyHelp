import { expect, test } from "@playwright/test";

/**
 * Sign-up policies: footer links on every page, a student under 18 signs up with a parent's
 * details, and the desk waits until that parent approves from their OWN account (signed in with
 * the email the student gave). Local stack only.
 */
const PASSWORD = "demo-password-123";

function yearsAgo(n: number) {
  const d = new Date();
  d.setFullYear(d.getFullYear() - n);
  return d.toISOString().slice(0, 10);
}

test("policies are linked everywhere and a minor needs a parent's own approval", async ({ page, browser }) => {
  const parentEmail = `e2e-parent-${Date.now()}@demo.gsht`;
  await page.goto("/");
  await page
    .getByRole("navigation", { name: "Policies" })
    .getByRole("link", { name: /Student and Parent/ })
    .click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Student and Parent Policy and Terms of Use");

  await page.goto("/signup");
  await page.getByLabel("Email").fill(`e2e-minor-${Date.now()}@demo.gsht`);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.waitForURL(/\/onboard$/);

  // Ticking one role's boxes and then switching role starts the policy part over.
  await page.getByRole("checkbox", { name: /I have read and agree/ }).check();
  await page.getByRole("button", { name: /I'm a tutor/ }).click();
  await expect(page.getByRole("checkbox", { name: /I have read and agree/ })).not.toBeChecked();
  await page.getByRole("button", { name: /I'm a student/ }).click();

  await page.getByLabel("Display name").fill("Kai");
  await page.getByLabel("Full name").fill("Kai Moana");
  await page.getByLabel("Date of birth").fill(yearsAgo(12));
  await expect(page.getByText("Students must be 13 or older")).toBeVisible();
  await page.getByLabel("Date of birth").fill(yearsAgo(15));
  // Under 18: the parent/guardian fields appear.
  await page.getByLabel("Parent or guardian's full name").fill("Lani Moana");
  await page.getByLabel("Parent or guardian's email").fill(parentEmail);
  await page.getByRole("checkbox", { name: /I have read and agree to the Student and Parent Policy/ }).check();
  await expect(page.getByRole("button", { name: "Finish" })).toBeDisabled(); // every rule must be ticked
  for (const box of await page
    .getByRole("group", { name: /Check each rule/ })
    .getByRole("checkbox")
    .all())
    await box.check();
  await page.getByRole("button", { name: "Finish" }).click();
  await page.waitForURL(/\/student$/);

  // The student cannot consent for their parent: they can only wait, resend or fix the address.
  const gate = page.getByTestId("policy-gate");
  await expect(gate).toContainText("Waiting for your parent or guardian to approve");
  await expect(gate).toContainText(parentEmail);
  await expect(gate.getByRole("group", { name: /Check each rule/ })).toHaveCount(0);
  await expect(gate.getByRole("checkbox")).toHaveCount(0);
  await gate.getByRole("button", { name: "Send the email again" }).click();
  await expect(gate.getByText("Sent.")).toBeVisible();

  // The parent signs up with that email and approves on their own desk.
  const ctx = await browser.newContext({ viewport: page.viewportSize() });
  const parent = await ctx.newPage();
  await parent.goto("/signup");
  await parent.getByLabel("Email").fill(parentEmail);
  await parent.getByLabel("Password").fill(PASSWORD);
  await parent.getByRole("button", { name: "Continue" }).click();
  await parent.waitForURL(/\/onboard$/);
  await parent.getByRole("button", { name: /I'm a parent or guardian/ }).click();
  await parent.getByLabel("Display name").fill("Lani");
  await parent.getByRole("button", { name: "Finish" }).click();
  await parent.waitForURL(/\/guardian$/);
  const card = parent.getByTestId("consent-card");
  await expect(card).toContainText("Kai");
  await expect(card.getByRole("button", { name: "Decline" })).toBeVisible();
  await card.getByRole("button", { name: "Approve" }).click();
  await expect(card).toHaveCount(0);
  await ctx.close();

  await page.reload();
  await expect(page.getByTestId("policy-gate")).toHaveCount(0);

  // The workspace footer links the policies too.
  await expect(
    page.getByRole("navigation", { name: "Policies" }).getByRole("link", { name: /Tutor Policy/ }),
  ).toBeVisible();
});
