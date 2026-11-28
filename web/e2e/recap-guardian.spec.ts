import { expect, test, type Page } from "@playwright/test";

import { call, login, paidSession } from "./session";

/**
 * Session recaps and the guardian (parent) view. A delivered session gets a drafted recap the
 * tutor edits and shares; the student then sees it on the task page with a read-only picture of
 * the saved whiteboard. A student invites a parent, who accepts and sees schedule, spending and
 * shared recaps, but never the chat. Local stack only (fake LLM, fake email).
 */

const SCENE = {
  elements: [
    {
      id: "r1",
      type: "rectangle",
      x: 10,
      y: 10,
      width: 120,
      height: 80,
      angle: 0,
      strokeColor: "#1e1e1e",
      backgroundColor: "transparent",
      fillStyle: "solid",
      strokeWidth: 2,
      strokeStyle: "solid",
      roughness: 1,
      opacity: 100,
      groupIds: [],
      frameId: null,
      roundness: null,
      seed: 1,
      version: 1,
      versionNonce: 1,
      isDeleted: false,
      boundElements: null,
      updated: 1,
      link: null,
      locked: false,
    },
  ],
  files: {},
};

/** Release payment so this session doesn't become the demo student's "next step" in other specs. */
async function finish(student: Page, taskId: string) {
  await call(student, `/tasks/${taskId}/release`, {});
}

async function noSideScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test("tutor shares an edited recap; the student sees it with the saved whiteboard", async ({
  browser,
  page: initial,
}) => {
  const viewport = initial.viewportSize();
  const student = await login(browser, "student@demo.gsht", viewport);
  const tutor = await login(browser, "tutor@demo.gsht", viewport);
  const taskId = await paidSession(student, tutor);
  await call(student, `/tasks/${taskId}/whiteboard`, { scene: SCENE, base_version: 0 }, "PUT");
  await call(tutor, `/tasks/${taskId}/deliver`, { note: "Walkthrough and practice set" });

  // Delivery drafted a recap that only the tutor sees, ready to edit.
  await tutor.goto(`/tasks/${taskId}`);
  const card = tutor.getByTestId("session-recap");
  const topics = card.getByLabel("What we covered");
  await expect(topics).toHaveValue(/Demo recap/);
  await topics.fill("- Limits from both sides\n- When a limit does not exist");
  await card.getByLabel("Next steps").fill("- Try three one-sided limits");
  await noSideScroll(tutor);
  await card.getByRole("button", { name: "Share with student" }).click();
  await expect(card.getByText("Limits from both sides")).toBeVisible();
  await expect(card.getByLabel("What we covered")).toHaveCount(0); // shared: no more editing

  await student.goto(`/tasks/${taskId}`);
  const seen = student.getByTestId("session-recap");
  await expect(seen.getByText("What we covered")).toBeVisible();
  await expect(seen.getByText("When a limit does not exist")).toBeVisible();
  await expect(seen.getByText("Try three one-sided limits")).toBeVisible();
  await expect(seen.getByRole("img", { name: "Saved whiteboard from this session" })).toBeVisible({
    timeout: 15_000,
  });
  await expect(seen.getByRole("textbox")).toHaveCount(0); // read-only for the student
  await noSideScroll(student);
  await finish(student, taskId);
});

test("a parent accepts an invite and follows sessions without seeing the chat", async ({ browser, page: initial }) => {
  const viewport = initial.viewportSize();
  const student = await login(browser, "student@demo.gsht", viewport);
  const tutor = await login(browser, "tutor@demo.gsht", viewport);

  // Start clean: earlier runs may have linked this parent already.
  for (const l of (await call(student, "/me/guardians")) as { id: string }[]) {
    await call(student, `/me/guardians/${l.id}`, undefined, "DELETE");
  }

  // A session with a private chat message and a shared recap.
  const taskId = await paidSession(student, tutor);
  const conv = await call(student, `/tasks/${taskId}/conversation`);
  const secret = `private note ${Date.now()}`;
  await call(student, `/conversations/${conv.id}/messages`, { body: secret });
  await call(tutor, `/tasks/${taskId}/deliver`, { note: "Done" });
  await call(
    tutor,
    `/tasks/${taskId}/recap`,
    { topics: "- Squeeze theorem", next_steps: "- Two practice proofs", share: true },
    "PUT",
  );
  const task = await call(student, `/tasks/${taskId}`);

  // The student invites their parent from the study desk.
  await student.goto("/student");
  const access = student.locator("section", {
    has: student.getByRole("heading", { name: "Parent or guardian access" }),
  });
  await access.getByLabel("Their email").fill("guardian@demo.gsht");
  await access.getByRole("button", { name: "Send invite" }).click();
  await expect(student.getByTestId("guardian-links")).toContainText("guardian@demo.gsht");
  await noSideScroll(student);

  // The parent signs in, accepts, and sees schedule, spending and the shared recap.
  const parent = await login(browser, "guardian@demo.gsht", viewport);
  await expect(parent).toHaveURL(/\/guardian$/);
  await expect(parent.getByText("Maya Chen invited you to follow their sessions.")).toBeVisible();
  await parent.getByRole("button", { name: "Accept" }).click();
  const sessions = parent.getByTestId("guardian-sessions");
  const item = sessions.locator("li", { hasText: task.title });
  await expect(item).toBeVisible();
  await expect(item).toContainText("Delivered", { ignoreCase: true });
  await expect(item).toContainText("Paid $15.00");
  await expect(item.getByText("Squeeze theorem")).toBeVisible();
  await expect(item.getByText("Two practice proofs")).toBeVisible();
  await expect(parent.getByText(secret)).toHaveCount(0);
  await noSideScroll(parent);

  // Read-only: the task page itself (with its chat) stays closed to the parent.
  await parent.goto(`/tasks/${taskId}`);
  await expect(parent.getByText("This session isn't available to you.")).toBeVisible();
  await expect(parent.getByText(secret)).toHaveCount(0);
  await finish(student, taskId);
});
