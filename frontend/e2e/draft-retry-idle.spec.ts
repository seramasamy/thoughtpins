import { expect, test } from "@playwright/test";
import { installMockApi } from "./mockApi";

/**
 * A draft left "submitting" by a reload mid-sync becomes retryable after two
 * minutes. The capture screen used to notice only on its next render, so an idle
 * tab kept "Sync queued" disabled until someone typed.
 */
test("an idle capture screen offers the interrupted draft for sync once it can be retried", async ({ page }) => {
  await page.clock.install({ time: new Date("2026-12-08T10:00:00Z") });
  await installMockApi(page, "local", 0, "product");
  await page.goto("/app/");
  await expect(page.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
  const draftId = await page.evaluate(async () => {
    const { EncryptedDraftQueue } = await import("/app/src/core/encryptedDraftQueue.ts");
    const queue = new EncryptedDraftQueue(localStorage, "local");
    const draft = await queue.create("Fictional note interrupted mid-sync", "queued");
    await queue.update(draft.id, { status: "submitting", attemptCount: 1 });
    return draft.id;
  });

  await page.locator(".profile-button").click();
  await page.getByRole("button", { name: "New journal entry", exact: true }).click();
  const sync = page.getByRole("button", { name: "Sync queued" });
  await expect(sync).toBeDisabled();

  await page.clock.fastForward("02:05");
  await expect(sync).toBeEnabled();

  const sent = page.waitForRequest(request => request.url().endsWith("/v1/entries") && request.method() === "POST");
  await sync.click();
  expect(((await sent).postDataJSON() as { message_id?: string }).message_id).toBe(draftId);
});
