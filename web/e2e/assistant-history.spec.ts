import { expect, test } from "@playwright/test";

import { login } from "./session";

/** "My questions": the server's behaviour is covered by pytest; here the page is checked end to end. */

const CHAT = "11111111-1111-4111-8111-111111111111";
const ROW = {
  id: CHAT,
  subject: "Math",
  preview: "Why does the chain rule work?",
  questions: 2,
  last_asked_at: "2026-12-01T12:00:00Z",
};

test("past questions are listed, reopen their conversation, and can go to a live tutor", async ({
  browser,
  page: initial,
}) => {
  const page = await login(browser, "student@demo.gsht", initial.viewportSize());
  await page.route("**/ai/chats", (route) =>
    route.request().method() === "GET" ? route.fulfill({ json: [ROW] }) : route.continue(),
  );
  await page.route(`**/ai/chats/${CHAT}/messages`, (route) =>
    route.fulfill({
      json: [
        { id: "m1", role: "user", content: "Why does the chain rule work?" },
        { id: "m2", role: "assistant", content: "Key idea: rates multiply." },
      ],
    }),
  );
  await page.route(`**/ai/chats/${CHAT}/escalate`, (route) =>
    route.fulfill({
      json: { subject: "Math", title: "Why does the chain rule work?", description: "Walk me through it." },
    }),
  );

  await page.goto("/assistant");
  await page.getByRole("link", { name: "My questions" }).click();
  await expect(page).toHaveURL(/\/assistant\/history$/);
  const history = page.getByTestId("question-history");
  await expect(history).toContainText("Why does the chain rule work?");
  await expect(history).toContainText("2 questions");

  await history.getByRole("link", { name: /chain rule/ }).click();
  await expect(page).toHaveURL(/\/assistant\?chat=/);
  await expect(page.getByTestId("ai-log")).toContainText("rates multiply");

  await page.goBack();
  await page.getByRole("button", { name: /Ask a tutor/ }).click();
  await expect(page).toHaveURL(/\/student\/tasks\/new\?.*chain\+rule/);
});

test("no past questions shows a friendly empty state; a failed load can be retried", async ({
  browser,
  page: initial,
}) => {
  const page = await login(browser, "student@demo.gsht", initial.viewportSize());
  let down = true; // the page retries a failed GET once, so stay down until the test says otherwise
  await page.route("**/ai/chats", (route) => {
    if (route.request().method() !== "GET") return route.continue();
    return down ? route.fulfill({ status: 500, json: { detail: "down" } }) : route.fulfill({ json: [] });
  });
  await page.goto("/assistant/history");
  await expect(page.getByText("We couldn't load your questions.")).toBeVisible();
  down = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("Nothing here yet.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Ask your first question" })).toBeVisible();
});
