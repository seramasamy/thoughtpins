import { expect, test } from "@playwright/test";
import { installMockApi } from "./mockApi";

const reply = "I remember the Atlas Cafe note and the copper lantern detail.";

function turn(number: number) {
  return {
    id: `turn-${number}`, conversation_id: "long-thread", role: number % 2 ? "user" : "assistant",
    text: `Fictional turn ${number}`, route_type: "chat", status: "sent", entry_id: null, job_id: null,
    document_id: null, created_at_utc: "2026-07-01T06:00:00", metadata: {},
  };
}

/** A reopened chat with 250 turns: the server only answers with the newest page when asked for it. */
test("a reopened chat shows its newest messages, not its first page", async ({ page }) => {
  await installMockApi(page, "local", 0, "product");
  await page.route(url => url.pathname === "/v1/chat/conversations", route => route.fulfill({ json: {
    items: [{ id: "long-thread", conversation_key: "web:main", surface: "web", title: "main",
      created_at_utc: "2026-07-01T06:00:00", updated_at_utc: "2026-07-01T06:00:00", last_message_at_utc: "2026-07-01T06:00:00" }],
    page: 1, limit: 50, total: 1, has_next: false,
  } }));
  await page.route(url => url.pathname === "/v1/chat/conversations/long-thread/messages", route => {
    const latest = new URL(route.request().url()).searchParams.get("latest") === "true";
    const first = latest ? 151 : 1;
    const items = Array.from({ length: 100 }, (_, index) => turn(first + index));
    return route.fulfill({ json: { items, page: 1, limit: 100, total: 250, has_next: true } });
  });
  await page.goto("/app/");
  await expect(page.getByText("Fictional turn 250", { exact: true })).toBeVisible();
  await expect(page.getByText("Fictional turn 1", { exact: true })).toHaveCount(0);
});

/**
 * A send can meet an expired access token: it is refused, the session renews,
 * and the send is retried. The renewal must not reload the thread underneath it,
 * which replaced the messages and dropped the one still on its way.
 */
test("a token renewal during a send keeps the message being sent", async ({ page }) => {
  await installMockApi(page, "auth", 0, "product", { aiConsentAccepted: true });
  await page.addInitScript(() => localStorage.setItem("thoughtpins.session.v1", JSON.stringify({
    accessToken: "first-fixture-access", refreshToken: "first-fixture-refresh",
  })));
  let expired = false;
  let threadLoads = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/v1/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/v1/auth/refresh") {
      return route.fulfill({ json: { access_token: "second-fixture-access", refresh_token: "second-fixture-refresh", token_type: "bearer", expires_in: 3600 } });
    }
    if (expired && request.headers().authorization === "Bearer first-fixture-access") {
      return route.fulfill({ status: 401, json: { error: { message: "Access token expired" } } });
    }
    if (path.endsWith("/messages")) threadLoads += 1;
    if (path === "/v1/chat" && expired) await held;
    return route.fallback();
  });
  await page.goto("/app/");
  const composer = page.getByLabel("Message Thought Pins");
  await composer.fill("First question");
  await composer.press("Enter");
  await expect(page.getByText(reply, { exact: true })).toBeVisible();

  const loadsBefore = threadLoads;
  expired = true;
  await composer.fill("Second question");
  await composer.press("Enter");
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem("thoughtpins.session.v1") || "null")?.accessToken))
    .toBe("second-fixture-access");
  // Long enough for a reload triggered by the new token to have happened.
  await page.waitForTimeout(750);
  expect(threadLoads).toBe(loadsBefore);
  await expect(page.getByText("Second question", { exact: true })).toBeVisible();
  release();
  await expect(page.locator(".chat-message-row.assistant")).toHaveCount(2);
  await expect(page.getByText("Second question", { exact: true })).toBeVisible();
});
