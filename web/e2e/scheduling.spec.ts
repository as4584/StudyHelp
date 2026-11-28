import { readFile } from "node:fs/promises";

import { expect, test, type Page } from "@playwright/test";

import { call, login, paidSession } from "./session";

/**
 * Scheduling: the tutor sets weekly hours in their own zone (Tokyo), the student (browser in New
 * York) picks one of the open times, the tutor accepts it, and both see the same instant in
 * their own zone, with a countdown, a Join call link and an .ics download. Phone widths too.
 */

async function noSidewaysScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test("tutor sets hours, student books, both see it", async ({ browser, page: initial }) => {
  const viewport = initial.viewportSize();
  const student = await login(browser, "student@demo.gsht", viewport, { timezoneId: "America/New_York" });
  const tutor = await login(browser, "tutor@demo.gsht", viewport, { timezoneId: "Asia/Tokyo" });

  // 1. Tutor: weekly hours, every day 09:00-17:00 Tokyo time.
  await tutor.goto("/tutor");
  const scope = tutor.getByRole("main");
  await scope.getByLabel("Time zone").selectOption("Asia/Tokyo");
  for (const day of ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]) {
    await scope.getByRole("button", { name: `Add hours on ${day}` }).click();
  }
  await noSidewaysScroll(tutor);
  await scope.getByRole("button", { name: "Save hours" }).click();
  await expect(tutor.getByText("Availability saved.")).toBeVisible();
  const saved = await call(tutor, "/me/availability");
  expect(saved.time_zone).toBe("Asia/Tokyo");
  expect(saved.ranges.length).toBeGreaterThanOrEqual(7);

  // 2. Student: pick the first open time on the session page.
  const taskId = await paidSession(student, tutor);
  await student.goto(`/tasks/${taskId}`);
  const times = student.getByRole("group", { name: "Open times" });
  await expect(times).toBeVisible();
  await expect(student.getByText(/Times are shown in America\/New York/)).toBeVisible();
  await times.getByRole("button").first().click();
  await noSidewaysScroll(student);
  await student.getByRole("button", { name: "Request this time" }).click();
  const studentCard = student.getByTestId("session-time");
  await expect(studentCard).toContainText(/Waiting for .* to confirm/);
  await expect(studentCard).toContainText(/E[SD]T/); // New York time on the student's side

  const booked = await call(student, `/tasks/${taskId}/session`);
  expect(booked.status).toBe("pending");

  // 3. Tutor: accepts; sees the same instant in Tokyo time.
  await tutor.goto(`/tasks/${taskId}`);
  const tutorCard = tutor.getByTestId("session-time");
  await expect(tutorCard).toContainText("suggested this time");
  await expect(tutorCard).toContainText(/GMT\+9/);
  await tutorCard.getByRole("button", { name: "Accept this time" }).click();
  await expect(tutorCard).toContainText("Confirmed by both of you.");
  await noSidewaysScroll(tutor);

  // 4. Both: countdown, Join call link, dashboard entry.
  await student.reload();
  await expect(student.getByTestId("session-time")).toContainText("Confirmed by both of you.");
  await expect(student.getByTestId("session-countdown").first()).toContainText(/Starts in|Happening now/);
  await expect(student.getByRole("link", { name: "Join call" })).toHaveAttribute("href", `/tasks/${taskId}/call`);

  for (const [page, desk] of [
    [student, "/student"],
    [tutor, "/tutor"],
  ] as const) {
    await page.goto(desk);
    const list = page.getByTestId("upcoming-sessions");
    const row = list.getByRole("listitem").filter({ has: page.locator(`a[href="/tasks/${taskId}"]`) });
    await expect(row).toBeVisible();
    await expect(row.getByRole("link", { name: "Join call" })).toHaveAttribute("href", `/tasks/${taskId}/call`);
    await noSidewaysScroll(page);
  }

  // 5. Add to calendar: an .ics with the UTC start.
  await student.goto(`/tasks/${taskId}`);
  const download = student.waitForEvent("download");
  await student.getByRole("button", { name: "Add to calendar" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("study-session.ics");
  const ics = await readFile((await file.path())!, "utf-8");
  const utc = new Date(booked.starts_at)
    .toISOString()
    .replace(/[-:]/g, "")
    .replace(/\.\d{3}/, "");
  expect(ics).toContain("BEGIN:VEVENT");
  expect(ics).toContain(`DTSTART:${utc}`);
  expect(ics).toContain(`/tasks/${taskId}/call`);

  await student.context().close();
  await tutor.context().close();
});
