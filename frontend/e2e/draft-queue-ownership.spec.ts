import { expect, test, type Page } from "@playwright/test";
import { installMockApi } from "./mockApi";

/**
 * The offline draft queue, exercised in the browser with real WebCrypto and
 * localStorage. Drafts belong to the account that wrote them; an interrupted
 * send can be retried; a full queue refuses a new draft instead of silently
 * dropping the oldest unsent one.
 */
async function openApp(page: Page) {
  await installMockApi(page, "local", 0, "product");
  await page.goto("/app/");
  await expect(page.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
}

test("one account's drafts are invisible to another on the same browser", async ({ page }) => {
  await openApp(page);
  const result = await page.evaluate(async () => {
    const { EncryptedDraftQueue } = await import("/app/src/core/encryptedDraftQueue.ts");
    const ann = new EncryptedDraftQueue(localStorage, "account-ann");
    const ben = new EncryptedDraftQueue(localStorage, "account-ben");
    await ann.create("Ann's fictional note about the blue door", "queued");
    const benBefore = (await ben.list()).length;
    const benPending = (await ben.pending()).length;
    // A renewed session is the same account id, so it reopens the same queue.
    const annAgain = (await new EncryptedDraftQueue(localStorage, "account-ann").list()).map(d => d.text);
    await ann.clear();
    return { benBefore, benPending, annAgain, annAfterClear: (await ann.list()).length };
  });
  expect(result).toEqual({ benBefore: 0, benPending: 0, annAgain: ["Ann's fictional note about the blue door"], annAfterClear: 0 });
});

test("drafts queued before drafts had owners are removed, not handed to the next sign-in", async ({ page }) => {
  await openApp(page);
  const result = await page.evaluate(async () => {
    const { EncryptedDraftQueue, removeUnownedDrafts } = await import("/app/src/core/encryptedDraftQueue.ts");
    localStorage.setItem("thoughtpins.captureDrafts.v1", JSON.stringify([{ id: "old", text: "someone's plaintext draft" }]));
    localStorage.setItem("thoughtpins.encryptedCaptureDrafts.v1", "{}");
    localStorage.setItem("thoughtpins.encryptedCaptureDrafts.key.v1", "key");
    const owned = new EncryptedDraftQueue(localStorage, "account-ann");
    await owned.create("Ann's own draft", "queued");
    removeUnownedDrafts(localStorage);
    return {
      legacy: ["thoughtpins.captureDrafts.v1", "thoughtpins.encryptedCaptureDrafts.v1", "thoughtpins.encryptedCaptureDrafts.key.v1"]
        .map(key => localStorage.getItem(key)),
      owned: (await owned.list()).map(d => d.text),
    };
  });
  expect(result).toEqual({ legacy: [null, null, null], owned: ["Ann's own draft"] });
});

test("a send interrupted by a reload becomes retryable, but not while it may still be live", async ({ page }) => {
  await openApp(page);
  const result = await page.evaluate(async () => {
    const { EncryptedDraftQueue, INTERRUPTED_SUBMISSION_MS } = await import("/app/src/core/encryptedDraftQueue.ts");
    let now = new Date("2026-12-08T10:00:00Z");
    const queue = new EncryptedDraftQueue(localStorage, "account-ann", { now: () => now });
    const draft = await queue.create("Fictional note interrupted mid-sync", "queued");
    await queue.update(draft.id, { status: "submitting", attemptCount: 1 });  // what sync persists before sending
    const whileLive = (await queue.pending()).length;
    now = new Date(now.getTime() + INTERRUPTED_SUBMISSION_MS + 1_000);
    const afterInterruption = (await queue.pending()).map(d => d.id === draft.id);
    return { whileLive, afterInterruption };
  });
  expect(result).toEqual({ whileLive: 0, afterInterruption: [true] });
});

test("a full queue refuses a new draft and keeps every unsent one", async ({ page }) => {
  await openApp(page);
  const result = await page.evaluate(async () => {
    const { EncryptedDraftQueue, DRAFT_QUEUE_CAPACITY } = await import("/app/src/core/encryptedDraftQueue.ts");
    const queue = new EncryptedDraftQueue(localStorage, "account-ann");
    for (let i = 0; i < DRAFT_QUEUE_CAPACITY; i += 1) await queue.create(`Fictional draft ${i}`, "queued");
    let refused = "";
    try {
      await queue.create("One draft too many", "queued");
    } catch (error) {
      refused = error instanceof Error ? error.message : String(error);
    }
    const texts = (await queue.list()).map(d => d.text);
    return { count: texts.length, oldestKept: texts.includes("Fictional draft 0"), extra: texts.includes("One draft too many"), refused };
  });
  expect(result.count).toBe(250);
  expect(result.oldestKept).toBe(true);
  expect(result.extra).toBe(false);
  expect(result.refused).toContain("250 unsent drafts");
});
