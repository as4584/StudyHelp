import { expect, test, type Page } from "@playwright/test";

import { login, paidSession } from "./session";

/**
 * Session recording UI. The local gate runs with recording off, so the API's recording answers
 * are simulated here (the server-side gate itself is covered by api/tests test_recordings.py):
 * the notice must be agreed before "Join session" works, "Don't join" leaves, and a red
 * "Recording" sign stays up during a recorded call. With recording off, nothing is claimed.
 */

async function simulateRecording(page: Page) {
  let acknowledged = false;
  await page.route("**/tasks/*/video", async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    await route.fulfill({
      response: res,
      json: { ...body, recording_notice: true, notice_acknowledged: acknowledged, recording: false },
    });
  });
  await page.route("**/tasks/*/video/recording-notice", async (route) => {
    acknowledged = true;
    await route.fulfill({ status: 204, body: "" });
  });
  await page.route("**/tasks/*/video/join", async (route) => {
    if (!acknowledged) {
      return route.fulfill({
        status: 409,
        json: { detail: "Acknowledge the recording notice to join.", code: "recording_consent_required" },
      });
    }
    const res = await route.fetch();
    await route.fulfill({ response: res, json: { ...(await res.json()), recording: true } });
  });
}

test("recorded sessions: notice before joining, red Recording sign in the call", async ({ browser, page: initial }) => {
  const viewport = initial.viewportSize();
  const student = await login(browser, "student@demo.gsht", viewport);
  const tutor = await login(browser, "tutor@demo.gsht", viewport);
  const taskId = await paidSession(student, tutor);

  // Declining: the notice blocks joining and "Don't join" goes back to the session.
  await simulateRecording(tutor);
  await tutor.goto(`/tasks/${taskId}/call`);
  const notice = tutor.getByRole("alertdialog", { name: /recorded for safety and dispute resolution/i });
  await expect(notice).toBeVisible();
  await expect(notice).toContainText("90 days");
  await expect(tutor.getByRole("button", { name: "Join session" })).toBeDisabled();
  await expect(tutor.getByTestId("recording-indicator")).toHaveCount(0);
  await notice.getByRole("link", { name: "Don't join" }).click();
  await tutor.waitForURL(new RegExp(`/tasks/${taskId}$`));

  // Agreeing: the join works and the Recording sign stays visible in the call.
  await tutor.goto(`/tasks/${taskId}/call`);
  await tutor.getByRole("button", { name: "I understand and agree" }).click();
  await expect(tutor.getByTestId("recording-notice")).toHaveCount(0);
  await tutor.getByRole("button", { name: "Join session" }).click();
  const sign = tutor.getByTestId("recording-indicator");
  await expect(sign).toBeVisible();
  await expect(sign).toHaveText(/Recording/);
  await expect(sign).toHaveCSS("background-color", /rgb\((1[5-9]\d|2\d\d), \d{1,2}, \d{1,2}\)/); // red
  await tutor.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await expect(sign).toBeInViewport(); // sticky: stays on screen while scrolling the call

  // Recording off (the real gate): no notice and no Recording sign.
  await student.goto(`/tasks/${taskId}/call`);
  await expect(student.getByRole("button", { name: "Join session" })).toBeEnabled();
  await expect(student.getByTestId("recording-notice")).toHaveCount(0);
  await student.getByRole("button", { name: "Join session" }).click();
  await expect(student.getByRole("button", { name: /camera/i }).first()).toBeVisible();
  await expect(student.getByTestId("recording-indicator")).toHaveCount(0);
});
