import { expect, test, type Page } from "@playwright/test";

// The hero's final layout is decided by constellation.js, a module that runs
// after the first paint. A cover in the page colour hides the provisional
// layout until then and fades out, so the page opens without a jump.
const cover = (page: Page) => page.evaluate(() => {
  const style = getComputedStyle(document.body, "::after");
  return { drawn: style.content !== "none", opacity: Number(style.opacity), visibility: style.visibility };
});

async function holdModule(page: Page) {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/assets/constellation.js*", async route => {
    await held;
    await route.continue();
  });
  return () => release();
}

test("the page stays covered until the hero layout is final, then fades in", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  const release = await holdModule(page);
  // A pending module also holds DOMContentLoaded, so wait on the page itself.
  await page.goto("/", { waitUntil: "commit" });
  await expect.poll(() => cover(page)).toEqual({ drawn: true, opacity: 1, visibility: "visible" });
  await expect(page.locator("[data-hero-wrap]")).not.toHaveAttribute("data-constellation-morph", /./);
  release();
  await expect(page.locator("[data-hero-wrap]")).toHaveAttribute("data-constellation-morph", /ready|static/);
  await expect.poll(() => cover(page)).toEqual({ drawn: true, opacity: 0, visibility: "hidden" });
});

test("the cover lifts on its own when the module never runs", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.route("**/assets/constellation.js*", route => route.abort());
  const started = Date.now();
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await expect.poll(() => cover(page), { timeout: 5_000 }).toEqual({ drawn: true, opacity: 0, visibility: "hidden" });
  expect(Date.now() - started).toBeLessThan(4_000);
  await expect(page.locator("[data-primary-cta]")).toBeVisible();
});

test("Reduce Motion opens the page without a cover or fade", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const release = await holdModule(page);
  await page.goto("/", { waitUntil: "commit" });
  await expect(page.locator("[data-primary-cta]")).toBeVisible();
  await expect(page.locator(".lab-hero-sticky")).toHaveCSS("position", "relative");
  await expect(page.locator("[data-hero-wrap]")).not.toHaveAttribute("data-constellation-morph", /./);
  // Without motion there is no morph, so the provisional layout is the final one.
  expect((await cover(page)).drawn).toBe(false);
  release();
});
