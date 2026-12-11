import { expect, test, type Page } from "@playwright/test";
import { installMockApi } from "./mockApi";

const reply = "I remember the Atlas Cafe note and the copper lantern detail.";
const composer = (page: Page) => page.getByRole("textbox", { name: "Message Thought Pins", exact: true });

async function boot(page: Page) {
  const mock = await installMockApi(page, "local", 0, "product");
  await page.goto("/app/");
  await expect(composer(page)).toBeVisible();
  return mock;
}

for (const status of [429, 503]) {
  test(`a ${status} chat failure preserves the draft and allows an explicit retry`, async ({ page }) => {
    const mock = await boot(page);
    await page.route("**/v1/chat", route => route.fulfill({ status, json: { error: { message: "Please try again shortly." } } }), { times: 1 });
    await composer(page).fill("My fictional note includes a detail I must not lose.");
    await composer(page).press("Enter");
    await expect(page.getByText("Please try again shortly.", { exact: true })).toBeVisible();
    await expect(composer(page)).toHaveValue("My fictional note includes a detail I must not lose.");
    await page.getByRole("button", { name: "Send message", exact: true }).click();
    await expect(page.getByText(reply, { exact: true })).toBeVisible();
    await expect(page.getByText("Please try again shortly.", { exact: true })).toHaveCount(0);
    expect(mock?.getChatPostCount()).toBe(1);
    await expect(page.locator(".chat-message-row.user")).toHaveCount(1);
  });
}

test("a failed send does not overwrite the next message being drafted", async ({ page }) => {
  await boot(page);
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/v1/chat", async route => {
    await held;
    await route.fulfill({ status: 503, json: { error: { message: "Please try again shortly." } } });
  });
  await composer(page).fill("First question");
  await composer(page).press("Enter");
  await expect(page.getByRole("button", { name: "Stop reply" })).toBeVisible();
  await composer(page).fill("Next question still being written");
  release();
  await expect(page.getByText("Please try again shortly.", { exact: true })).toBeVisible();
  await expect(composer(page)).toHaveValue("Next question still being written");
  // The first question must remain recoverable when the composer has newer text.
  await expect(page.getByText("First question", { exact: true })).toBeVisible();
});

test("stopping a slow reply never resends it and another question still works", async ({ page }) => {
  const mock = await boot(page);
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/v1/chat", async route => {
    await held;
    await route.fulfill({ json: { status: "completed", reply: "Late reply must stay hidden." } }).catch(() => {});
  }, { times: 1 });
  await composer(page).fill("Slow question");
  await composer(page).press("Enter");
  await page.getByRole("button", { name: "Stop reply", exact: true }).click();
  await expect(page.getByText("Stopped before a reply came back. Ask again whenever you are ready.")).toBeVisible();
  await expect(composer(page)).toHaveValue("");
  release();
  await composer(page).fill("A new question");
  await composer(page).press("Enter");
  await expect(page.getByText(reply, { exact: true })).toBeVisible();
  await expect(page.getByText("Late reply must stay hidden.")).toHaveCount(0);
  expect(mock?.getChatPostCount()).toBe(1);
});

test("a pending attachment shows its progress without offering a reply cancellation", async ({ page }) => {
  const mock = await boot(page);
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/v1/uploads", async route => {
    await held;
    await route.fallback();
  });
  await page.getByLabel("Choose a file to attach").setInputFiles({
    name: "fictional-note.txt", mimeType: "text/plain",
    buffer: Buffer.from("I visited the fictional Atlas Cafe and noticed its copper lantern."),
  });
  try {
    await expect(page.getByRole("status", { name: "Reading fictional-note.txt", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Processing attachment", exact: true })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Stop reply", exact: true })).toHaveCount(0);
    await composer(page).fill("A question to send after the upload");
    await composer(page).press("Enter");
    expect(mock?.getChatPostCount()).toBe(0);
  } finally {
    release();
  }
  await expect(page.getByText("Read 48 characters and saved to your source library.", { exact: true })).toBeVisible();
  await expect(composer(page)).toHaveValue("A question to send after the upload");
  await expect(page.getByRole("button", { name: "Send message", exact: true })).toBeEnabled();
  expect(mock?.getUploadPostCount()).toBe(1);
});

test("editing a message respects IME composition and Shift+Enter", async ({ page }) => {
  const mock = await boot(page);
  await composer(page).fill("Original question");
  await composer(page).press("Enter");
  await expect(page.getByText(reply, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Restore conversation" }).click();
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const editor = page.getByRole("textbox", { name: "Edit your message and send it again" });
  await editor.fill("日本語の入力");
  await editor.dispatchEvent("keydown", { key: "Enter", code: "Enter", isComposing: true, keyCode: 229 });
  await expect(editor).toBeVisible();
  expect(mock?.getChatPostCount()).toBe(1);
  await editor.press("Shift+Enter");
  await expect(editor).toHaveValue("日本語の入力\n");
  await editor.press("Escape");
  await expect(page.getByText("Original question", { exact: true })).toBeVisible();
});

test("a rejected edit preserves the original conversation and edited draft", async ({ page }) => {
  await boot(page);
  await composer(page).fill("Original question");
  await composer(page).press("Enter");
  await expect(page.getByText(reply, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Restore conversation" }).click();
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const editor = page.getByRole("textbox", { name: "Edit your message and send it again" });
  await editor.fill("Revised question");
  await page.route("**/v1/chat", route => route.fulfill({ status: 503, json: { error: { message: "Edit could not be sent." } } }));
  await page.getByRole("button", { name: "Send again" }).click();
  await expect(page.getByText("Edit could not be sent.", { exact: true })).toBeVisible();
  await expect(editor).toHaveValue("Revised question");
  await expect(page.getByText(reply, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(page.getByText("Original question", { exact: true })).toBeVisible();
});

test("whitespace and composing Enter never send a message", async ({ page }) => {
  const mock = await boot(page);
  await composer(page).fill("  \n  ");
  await expect(page.getByRole("button", { name: "Send message" })).toBeDisabled();
  await composer(page).press("Enter");
  await composer(page).fill("入力中");
  await composer(page).dispatchEvent("keydown", { key: "Enter", isComposing: true, keyCode: 229 });
  expect(mock?.getChatPostCount()).toBe(0);
  await expect(composer(page)).toHaveValue("入力中");
});

test("a slow preference response cannot override an explicit privacy choice", async ({ page }) => {
  const mock = await installMockApi(page, "local", 0, "product");
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/v1/preferences", async route => {
    await held;
    await route.fulfill({ json: { private_entries_in_ask: true } });
  });
  await page.goto("/app/");
  const privacy = page.getByRole("checkbox", { name: "Use private memories in this reply" });
  await privacy.check();
  await privacy.uncheck();
  const response = page.waitForResponse("**/v1/preferences");
  release();
  await response;
  await composer(page).fill("Only use ordinary memories.");
  await composer(page).press("Enter");
  await expect(page.getByText(reply, { exact: true })).toBeVisible();
  expect(mock?.getLastChatPayload()?.include_private).toBe(false);
  await expect(privacy).not.toBeChecked();
});

for (const width of [320, 1440]) {
  test(`long text, markup and unbroken links remain safe at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await boot(page);
    const content = `A fictional journal. ${"detail ".repeat(250)}\n\nhttps://example.com/${"a".repeat(500)}\n\n<script>window.untrustedScriptRan = true</script>`;
    await page.route("**/v1/chat", route => route.fulfill({ json: { status: "completed", route_type: "chat", reply: content } }));
    await composer(page).fill(content);
    await composer(page).press("Enter");
    await expect(page.locator(".chat-message-row.assistant")).toHaveCount(1);
    expect(await page.evaluate(() => "untrustedScriptRan" in window)).toBe(false);
    const overflow = await page.locator(".chat-stream").evaluate(el => el.scrollWidth - el.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
    await expect(composer(page)).toBeVisible();
  });
}

test("sending a failed message again reuses its message id", async ({ page }) => {
  await boot(page);
  const sent: Array<{ messageId: unknown; key: string | undefined }> = [];
  await page.route("**/v1/chat", route => {
    sent.push({ messageId: route.request().postDataJSON().message_id, key: route.request().headers()["idempotency-key"] });
    return sent.length === 1
      ? route.fulfill({ status: 503, json: { error: { message: "Please try again shortly." } } })
      : route.fallback();
  });
  await composer(page).fill("A fictional note sent twice.");
  await composer(page).press("Enter");
  await expect(page.getByText("Please try again shortly.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect(page.getByText(reply, { exact: true })).toBeVisible();
  expect(sent).toHaveLength(2);
  expect(sent[0].messageId).toBeTruthy();
  expect(sent[1]).toEqual(sent[0]);
  await composer(page).fill("A different fictional note.");
  await composer(page).press("Enter");
  await expect.poll(() => sent.length).toBe(3);
  expect(sent[2].messageId).not.toBe(sent[0].messageId);
});

test("a failed request is announced as an alert", async ({ page }) => {
  await boot(page);
  await page.route("**/v1/chat", route => route.fulfill({ status: 503, json: { error: { message: "Please try again shortly." } } }));
  await composer(page).fill("A fictional question.");
  await composer(page).press("Enter");
  await expect(page.getByRole("alert").filter({ hasText: "Please try again shortly." })).toBeVisible();
});

test("a note saved from chat is labelled as saved to the journal", async ({ page }) => {
  await boot(page);
  await page.route("**/v1/chat", route => route.fulfill({ json: {
    status: "queued", route_type: "journal_entry", reply: "Saved. Processing in the background.", user_message_id: "saved-note-fixture",
  } }));
  await composer(page).fill("journal: a fictional walk by the river.");
  await composer(page).press("Enter");
  await expect(page.locator(".chat-message-row.assistant .classification-label")).toHaveText("Saved as journal");
});

test("a shared file cannot be edited like a typed message", async ({ page }) => {
  await boot(page);
  await page.getByLabel("Choose a file to attach").setInputFiles({
    name: "fictional-note.txt", mimeType: "text/plain", buffer: Buffer.from("A fictional note about a copper lantern."),
  });
  await expect(page.getByText("Read 48 characters and saved to your source library.", { exact: true })).toBeVisible();
  const shared = page.locator(".chat-message-row.user", { hasText: "Shared fictional-note.txt" });
  await expect(shared).toBeVisible();
  await expect(shared.getByRole("button", { name: "Edit", exact: true })).toHaveCount(0);
});

test("a refused file is marked as not uploaded", async ({ page }) => {
  const mock = await boot(page);
  await page.getByLabel("Choose a file to attach").setInputFiles({
    name: "homework.doc", mimeType: "application/msword", buffer: Buffer.from("fictional legacy document"),
  });
  await expect(page.getByText(/This file format is not supported yet/)).toBeVisible();
  await expect(page.locator(".chat-message-row.user", { hasText: "Shared homework.doc" })).toContainText("Not uploaded");
  expect(mock?.getUploadPostCount()).toBe(0);
});

test("the message editor hides its label and styles its buttons", async ({ page }) => {
  await boot(page);
  await composer(page).fill("Original question");
  await composer(page).press("Enter");
  await expect(page.getByText(reply, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Restore conversation" }).click();
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Edit your message and send it again" })).toBeFocused();
  const label = page.locator("label", { hasText: "Edit your message and send it again" });
  expect((await label.boundingBox())?.width ?? 0).toBeLessThanOrEqual(1);
  for (const name of ["Cancel", "Send again"]) {
    const height = await page.getByRole("button", { name, exact: true }).evaluate(button => button.getBoundingClientRect().height);
    expect(height).toBeGreaterThanOrEqual(36);
  }
});

test("a slow answer to an earlier memory search never replaces the current results", async ({ page }) => {
  await installMockApi(page, "local", 0, "product");
  let releaseEarlier!: () => void;
  const earlier = new Promise<void>(resolve => { releaseEarlier = resolve; });
  const card = (name: string) => ({
    id: `entity-${name.replace(/\W+/g, "-")}`, name, type: "person", subtitle: "Fictional fixture",
    memory_count: 1, mention_count: 1, relationship_count: 0,
  });
  await page.route(url => url.pathname === "/v1/memory/cards", async route => {
    const query = new URL(route.request().url()).searchParams.get("q") || "";
    if (query === "Ma") await earlier;
    await route.fulfill({ json: { section: "people", query, sections: {}, total: 1,
      items: [card(query === "Ma" ? "Marcus from the earlier search" : `Maya for ${query || "everyone"}`)] } });
  });
  await page.goto("/app/");
  await page.getByRole("navigation", { name: "Primary", exact: true }).getByRole("button", { name: "People", exact: true }).click();
  const search = page.getByLabel("Search memory");
  const earlierRequest = page.waitForRequest(request => new URL(request.url()).searchParams.get("q") === "Ma");
  await search.fill("Ma");
  await earlierRequest;
  await search.fill("Maya");
  await expect(page.getByText("Maya for Maya", { exact: true })).toBeVisible();
  const earlierResponse = page.waitForResponse(response => new URL(response.url()).searchParams.get("q") === "Ma");
  releaseEarlier();
  await earlierResponse;
  // Give the late response time to render, if it were going to.
  await page.waitForTimeout(300);
  await expect(page.getByText("Marcus from the earlier search", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Maya for Maya", { exact: true })).toBeVisible();
});

test("a message the server already holds under its id is sent again with a fresh id", async ({ page }) => {
  await boot(page);
  const ids: unknown[] = [];
  await page.route("**/v1/chat", route => {
    ids.push(route.request().postDataJSON().message_id);
    return ids.length === 1
      ? route.fulfill({ status: 409, json: { error: { code: "idempotency_conflict", message: "Idempotency-Key was already used for a different request" } } })
      : route.fallback();
  });
  await composer(page).fill("A fictional note the server already saw.");
  await composer(page).press("Enter");
  await expect(page.getByText("Idempotency-Key was already used for a different request", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect(page.getByText(reply, { exact: true })).toBeVisible();
  expect(ids).toHaveLength(2);
  expect(ids[1]).toBeTruthy();
  expect(ids[1]).not.toBe(ids[0]);
});
