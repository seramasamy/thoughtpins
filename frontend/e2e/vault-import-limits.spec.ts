import { expect, test, type Page } from "@playwright/test";
import { installMockApi } from "./mockApi";

/**
 * A large vault sends more chunks than the per-minute upload allowance, and the
 * browser knows an import only by the id it keeps in storage.
 */

const STORAGE_KEY = "thoughtpins.vault_import_session.v1";
const session = { accessToken: "fixture-access", refreshToken: "fixture-refresh" };

async function signedIn(page: Page) {
  await installMockApi(page, "auth", 0, "product", { aiConsentAccepted: true });
  await page.addInitScript(value => localStorage.setItem("thoughtpins.session.v1", JSON.stringify(value)), session);
}

async function openSettings(page: Page) {
  await page.goto("/app/");
  await expect(page.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
  await page.locator(".profile-button").click();
  await page.getByRole("dialog", { name: "Thought Pins menu" }).getByRole("button", { name: "Settings & account", exact: true }).click();
}

test("an upload that reaches the rate limit waits and finishes", async ({ page }) => {
  await signedIn(page);
  let chunks = 0;
  await page.route("**/v1/import/obsidian/uploads/*/chunks", route => {
    chunks += 1;
    if (chunks === 2) {
      return route.fulfill({ status: 429, headers: { "Retry-After": "5" }, json: { error: { code: "rate_limit_exceeded", message: "Rate limit exceeded" } } });
    }
    return route.fallback();
  });
  await openSettings(page);
  await page.getByLabel("Import Obsidian vault ZIP").setInputFiles({
    name: "review-vault.zip", mimeType: "application/zip", buffer: Buffer.alloc(1_200_000, 7),
  });

  await expect(page.getByRole("button", { name: "Apply import", exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".vault-transfer .inline-error")).toHaveCount(0);
  // Three chunks, and the second sent twice: once refused, once after the wait.
  expect(chunks).toBe(4);
});

test("a network error while reopening settings keeps the import's id", async ({ page }) => {
  await signedIn(page);
  await page.addInitScript(key => localStorage.setItem(key, "fixture-transfer-1"), STORAGE_KEY);
  await page.route("**/v1/import/obsidian/uploads/fixture-transfer-1", route => route.abort("failed"));

  await openSettings(page);
  await expect(page.getByLabel("Import Obsidian vault ZIP")).toBeVisible();

  expect(await page.evaluate(key => localStorage.getItem(key), STORAGE_KEY)).toBe("fixture-transfer-1");
});

test("an import the server no longer knows is forgotten", async ({ page }) => {
  await signedIn(page);
  await page.addInitScript(key => localStorage.setItem(key, "fixture-transfer-2"), STORAGE_KEY);
  await page.route("**/v1/import/obsidian/uploads/fixture-transfer-2", route =>
    route.fulfill({ status: 404, json: { error: { code: "not_found", message: "Vault import session not found" } } }),
  );

  await openSettings(page);

  await expect.poll(() => page.evaluate(key => localStorage.getItem(key), STORAGE_KEY)).toBeNull();
});
