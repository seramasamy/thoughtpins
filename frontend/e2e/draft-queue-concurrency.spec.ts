import { expect, test, type Page } from "@playwright/test";
import { installMockApi } from "./mockApi";

/**
 * Two tabs of the same account writing the offline draft queue at once. Each
 * write reads the whole encrypted queue and writes it back, so without a lock
 * across tabs both saves said "Saved locally" and one draft was lost.
 */
async function twoTabs(page: Page) {
  await installMockApi(page, "local", 0, "product");
  await page.goto("/app/");
  await expect(page.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
  const other = await page.context().newPage();
  await installMockApi(other, "local", 0, "product");
  await other.goto("/app/");
  await expect(other.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
  return [page, other] as const;
}

/** Create drafts in one tab; returns each acknowledged draft's id and text, or the refusal. */
function createIn(page: Page, texts: string[]) {
  return page.evaluate(async (texts) => {
    const { EncryptedDraftQueue } = await import("/app/src/core/encryptedDraftQueue.ts");
    const queue = new EncryptedDraftQueue(localStorage, "account-ann");
    return Promise.all(texts.map(async text => {
      try {
        const draft = await queue.create(text, "queued");
        return { id: draft.id, text };
      } catch (error) {
        return { refused: error instanceof Error ? error.message : String(error) };
      }
    }));
  }, texts);
}

function stored(page: Page) {
  return page.evaluate(async () => {
    const { EncryptedDraftQueue } = await import("/app/src/core/encryptedDraftQueue.ts");
    return (await new EncryptedDraftQueue(localStorage, "account-ann").list()).map(d => ({ id: d.id, text: d.text, status: d.status }));
  });
}

for (const seeded of [false, true]) {
  test(`two tabs saving at once keep every acknowledged draft (${seeded ? "existing key" : "first key"})`, async ({ page }) => {
    const [a, b] = await twoTabs(page);
    if (seeded) await createIn(a, ["Warm-up note written earlier"]);

    const rounds = await Promise.all([
      createIn(a, ["Tab A: lantern note", "Tab A: garden note", "Tab A: budget note"]),
      createIn(b, ["Tab B: train note", "Tab B: blue door note", "Tab B: soup note"]),
    ]);
    const acknowledged = rounds.flat();
    await a.reload();
    const kept = await stored(a);

    expect(acknowledged.every(result => "id" in result)).toBe(true);
    for (const result of acknowledged) expect(kept).toContainEqual(expect.objectContaining(result));
    expect(kept).toHaveLength(seeded ? 7 : 6);
  });
}

test("concurrent update and remove of different drafts both take effect", async ({ page }) => {
  const [a, b] = await twoTabs(page);
  const [first, second] = await createIn(a, ["Draft to update", "Draft to remove"]) as { id: string }[];

  await Promise.all([
    a.evaluate(async (id) => {
      const { EncryptedDraftQueue } = await import("/app/src/core/encryptedDraftQueue.ts");
      await new EncryptedDraftQueue(localStorage, "account-ann").update(id, { status: "failed", lastError: "offline" });
    }, first.id),
    b.evaluate(async (id) => {
      const { EncryptedDraftQueue } = await import("/app/src/core/encryptedDraftQueue.ts");
      await new EncryptedDraftQueue(localStorage, "account-ann").remove(id);
    }, second.id),
  ]);

  expect(await stored(a)).toEqual([{ id: first.id, text: "Draft to update", status: "failed" }]);
});

test("two tabs racing for the last free slot: one save succeeds, the other is refused", async ({ page }) => {
  const [a, b] = await twoTabs(page);
  await a.evaluate(async () => {
    const { EncryptedDraftQueue, DRAFT_QUEUE_CAPACITY } = await import("/app/src/core/encryptedDraftQueue.ts");
    const queue = new EncryptedDraftQueue(localStorage, "account-ann");
    for (let i = 0; i < DRAFT_QUEUE_CAPACITY - 1; i += 1) await queue.create(`Fictional draft ${i}`, "queued");
  });

  const [fromA, fromB] = await Promise.all([createIn(a, ["Last slot from A"]), createIn(b, ["Last slot from B"])]);
  const outcomes = [...fromA, ...fromB];

  expect(outcomes.filter(result => "id" in result)).toHaveLength(1);
  expect(outcomes.filter(result => "refused" in result)).toHaveLength(1);
  expect(await stored(a)).toHaveLength(250);
});

test("an unreadable queue refuses a new draft instead of replacing it", async ({ page }) => {
  const [a] = await twoTabs(page);
  await createIn(a, ["A draft that must survive"]);
  const before = await a.evaluate(() => localStorage.getItem("thoughtpins.encryptedCaptureDrafts.v2.account-ann"));
  await a.evaluate(() => localStorage.setItem("thoughtpins.encryptedCaptureDrafts.key.v2.account-ann", "not-a-key"));

  const [outcome] = await createIn(a, ["A new draft"]);

  expect(outcome).toHaveProperty("refused");
  expect(await a.evaluate(() => localStorage.getItem("thoughtpins.encryptedCaptureDrafts.v2.account-ann"))).toBe(before);
});
