import { expect, test } from "@playwright/test";
import { installMockApi } from "./mockApi";

/**
 * Renewing an expired access token keeps the same person signed in, so nothing
 * they were typing should be lost. The consent and invite checks used to start
 * over on every token change, which put the whole app behind the loading screen
 * and unmounted the chat composer with its draft.
 */
for (const renews of [false, true]) {
  test(`an unsent chat draft survives a conversation refresh${renews ? " that renews the session" : ""}`, async ({ page }) => {
    await installMockApi(page, "auth", 0, "product", { aiConsentAccepted: true });
    await page.addInitScript(() => localStorage.setItem("thoughtpins.session.v1", JSON.stringify({
      accessToken: "first-fixture-access", refreshToken: "first-fixture-refresh",
    })));
    let expired = false;
    let renewals = 0;
    await page.route("**/v1/**", async route => {
      const request = route.request();
      if (new URL(request.url()).pathname === "/v1/auth/refresh") {
        renewals += 1;
        return route.fulfill({ json: { access_token: "second-fixture-access", refresh_token: "second-fixture-refresh", token_type: "bearer", expires_in: 3600 } });
      }
      if (expired && request.headers().authorization === "Bearer first-fixture-access") {
        return route.fulfill({ status: 401, json: { error: { message: "Access token expired" } } });
      }
      return route.fallback();
    });
    await page.goto("/app/");
    await expect(page.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();

    const composer = page.getByLabel("Message Thought Pins");
    const draft = "Ask about the copper lantern at Atlas.";
    await composer.fill(draft);
    expired = renews;
    await page.getByRole("button", { name: "Restore conversation", exact: true }).click();
    if (renews) {
      await expect.poll(() => renewals).toBe(1);
      await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem("thoughtpins.session.v1") || "null")?.accessToken)).toBe("second-fixture-access");
    }
    await expect(page.getByRole("heading", { level: 1, name: "Chat", exact: true })).toBeVisible();
    await expect(composer).toHaveValue(draft);
  });
}
