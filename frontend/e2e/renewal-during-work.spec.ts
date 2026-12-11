import { expect, test, type Page } from "@playwright/test";
import { installMockApi } from "./mockApi";

/**
 * Work that takes many requests can outlive the access token it started with.
 * After a renewal, the old token's server session is revoked, so every later
 * step has to use the renewed token, not the one the work began with.
 */

const first = { accessToken: "first-fixture-access", refreshToken: "first-fixture-refresh" };

async function signedInWithExpiringToken(page: Page) {
  await installMockApi(page, "auth", 0, "product", { aiConsentAccepted: true });
  await page.addInitScript(session => localStorage.setItem("thoughtpins.session.v1", JSON.stringify(session)), first);
  const state = { expired: false, renewals: 0, chunks: 0 };
  await page.route("**/v1/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/v1/auth/refresh") {
      state.renewals += 1;
      return route.fulfill({ json: { access_token: "second-fixture-access", refresh_token: "second-fixture-refresh", token_type: "bearer", expires_in: 3600 } });
    }
    if (state.expired && request.headers().authorization === `Bearer ${first.accessToken}`) {
      return route.fulfill({ status: 401, json: { error: { message: "Missing or invalid API credentials" } } });
    }
    return route.fallback();
  });
  return state;
}

async function openUtility(page: Page, name: string) {
  await page.locator(".profile-button").click();
  await page.getByRole("dialog", { name: "Thought Pins menu" }).getByRole("button", { name, exact: true }).click();
}

test("a draft sync that renews the session part-way sends every draft", async ({ page }) => {
  const state = await signedInWithExpiringToken(page);
  let offline = true;
  await page.route("**/v1/entries", route => offline && route.request().method() === "POST" ? route.abort("failed") : route.fallback());
  await page.goto("/app/");
  await expect(page.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
  await openUtility(page, "New journal entry");
  const input = page.getByRole("textbox", { name: "Journal entry text" });
  for (const note of ["First fictional offline note.", "Second fictional offline note."]) {
    await input.fill(note);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(input).toHaveValue("");
  }
  await expect(page.locator(".draft-item")).toHaveCount(2);

  offline = false;
  state.expired = true;
  await page.getByRole("button", { name: "Sync queued", exact: true }).click();
  await expect(page.getByText("Queued drafts synced.", { exact: true })).toBeVisible();
  await expect(page.locator(".draft-item")).toHaveCount(0);
  expect(state.renewals).toBe(1);
});

test("a vault import that renews the session part-way finishes uploading", async ({ page }) => {
  const state = await signedInWithExpiringToken(page);
  await page.route("**/v1/import/obsidian/uploads/*/chunks", route => {
    // The token expires once the first chunk is in; the rest must use the renewed one.
    state.chunks += 1;
    if (state.chunks === 2) state.expired = true;
    return route.fallback();
  });
  await page.goto("/app/");
  await expect(page.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
  await openUtility(page, "Settings & account");
  await page.getByLabel("Import Obsidian vault ZIP").setInputFiles({
    name: "review-vault.zip", mimeType: "application/zip", buffer: Buffer.alloc(1_200_000, 7),
  });
  await expect(page.getByRole("button", { name: "Apply import", exact: true })).toBeVisible();
  await expect(page.locator(".vault-transfer .inline-error")).toHaveCount(0);
  expect(state.renewals).toBe(1);
  // Three chunks, and the second sent twice: once refused, once after renewal.
  expect(state.chunks).toBe(4);
});

// Access tokens are JWTs. The app reads only which account one names.
const account = (name: string) => ({
  accessToken: `header.${Buffer.from(JSON.stringify({ sub: "product-user" })).toString("base64url")}.${name}`,
  refreshToken: `${name}-refresh`,
});

test("a second tab that renewed first does not sign this tab out", async ({ context }) => {
  const original = account("original");
  const renewed = account("renewed");
  const revoked = new Set<string>();
  const spent = new Set<string>();
  let refreshes = 0;
  await context.addInitScript(session => {
    if (!localStorage.getItem("thoughtpins.session.v1")) localStorage.setItem("thoughtpins.session.v1", JSON.stringify(session));
  }, original);
  const tabs = [await context.newPage(), await context.newPage()];
  for (const tab of tabs) {
    await installMockApi(tab, "auth", 0, "product", { aiConsentAccepted: true });
    await tab.route("**/v1/**", async route => {
      const request = route.request();
      if (new URL(request.url()).pathname === "/v1/auth/refresh") {
        // A refresh token works once; the second tab to try it is refused.
        refreshes += 1;
        const token = (request.postDataJSON() as { refresh_token: string }).refresh_token;
        if (spent.has(token)) return route.fulfill({ status: 401, json: { error: { message: "Session expired. Please sign in again." } } });
        spent.add(token);
        return route.fulfill({ json: { access_token: renewed.accessToken, refresh_token: renewed.refreshToken, token_type: "bearer", expires_in: 3600 } });
      }
      if (revoked.has((request.headers().authorization || "").replace("Bearer ", ""))) {
        return route.fulfill({ status: 401, json: { error: { message: "Access token expired" } } });
      }
      return route.fallback();
    });
    await tab.goto("/app/");
    await expect(tab.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
  }
  const [thisTab, otherTab] = tabs;
  const stored = () => thisTab.evaluate(() => JSON.parse(localStorage.getItem("thoughtpins.session.v1") || "null")?.accessToken);

  revoked.add(original.accessToken);
  await otherTab.getByRole("button", { name: "Restore conversation", exact: true }).click();
  await expect.poll(stored).toBe(renewed.accessToken);

  // This tab's refresh is refused; it carries on with the other tab's renewal.
  const retried = thisTab.waitForRequest(request => new URL(request.url()).pathname === "/v1/chat/conversations"
    && request.headers().authorization === `Bearer ${renewed.accessToken}`);
  await thisTab.getByRole("button", { name: "Restore conversation", exact: true }).click();
  await retried;
  expect(refreshes).toBe(2);
  await expect(thisTab.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
  await expect(thisTab.getByRole("heading", { name: "Welcome back", exact: true })).toHaveCount(0);
  expect(await stored()).toBe(renewed.accessToken);
});
