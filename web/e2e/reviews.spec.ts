import { expect, test, type Page } from "@playwright/test";
import { call, login, paidSession } from "./session";

// After a session completes, the student is asked to review the tutor; the review then shows
// on the tutor's card in the directory, next to their verification badges.

async function noSideScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(1);
}

test("a student reviews a finished session and sees it on the tutor card", async ({ browser, page: initial }) => {
  const viewport = initial.viewportSize();
  const student = await login(browser, "student@demo.gsht", viewport);
  const tutor = await login(browser, "tutor@demo.gsht", viewport);
  const taskId = await paidSession(student, tutor);
  await call(tutor, `/tasks/${taskId}/deliver`, { note: "Worked examples and a practice set" });
  await call(student, `/tasks/${taskId}/release`, {});

  await student.goto(`/tasks/${taskId}`);
  const form = student.getByRole("form", { name: "Review your tutor" });
  await expect(form).toContainText("How was your session with Diego");
  await noSideScroll(student);

  // No silent submit without stars.
  await form.getByRole("button", { name: "Submit review" }).click();
  await expect(form.getByText("Pick a star rating first.")).toBeVisible();

  const comment = `Limits finally make sense ${Date.now()}`;
  await form.getByRole("radio", { name: /^5 stars/ }).click();
  await form.getByRole("textbox", { name: "Review comment (optional)" }).fill(`  ${comment}  `);
  await form.getByRole("button", { name: "Submit review" }).click();
  const mine = student.getByTestId("my-review");
  await expect(mine).toContainText("You rated this session");
  await expect(mine).toContainText(comment);

  // Still editable within the window.
  await mine.getByRole("button", { name: "Edit your review" }).click();
  await student.getByRole("radio", { name: /^4 stars/ }).click();
  await student.getByRole("button", { name: "Save changes" }).click();
  await expect(student.getByTestId("my-review").getByLabel("Rated 4.0 of 5")).toBeVisible();

  // The tutor card shows the badges and the new review.
  await student.goto("/tutors");
  const diego = student
    .getByRole("list", { name: "Tutors" })
    .getByRole("listitem")
    .filter({ has: student.locator("h2", { hasText: "Diego Ramírez" }) });
  await expect(diego.getByRole("list", { name: "Verified" })).toContainText("Background checked");
  await diego.getByText(/^Read \d+ reviews?$/).click();
  const recent = diego.getByRole("list", { name: "Recent reviews" });
  await expect(recent.getByRole("listitem").filter({ hasText: comment })).toBeVisible();
  await noSideScroll(student);

  await student.context().close();
  await tutor.context().close();
});
