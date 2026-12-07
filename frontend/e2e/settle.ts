import type { Page } from "@playwright/test";

/**
 * Wait until no CSS transition is running before an axe scan.
 *
 * axe reads colours as they are painted. A transition still in flight, such as
 * muted text easing to its final colour after the first paint, hands it an
 * in-between colour, and contrast then fails intermittently. One transition
 * finishing can start another, so this waits in rounds (at most ten). Only
 * transitions are awaited: they always end, unlike an infinite animation.
 */
export async function settleTransitions(page: Page): Promise<void> {
  await page.evaluate(async () => {
    for (let round = 0; round < 10; round += 1) {
      const running = document
        .getAnimations()
        .filter((animation) => animation instanceof CSSTransition && animation.playState === "running");
      if (running.length === 0) return;
      await Promise.all(running.map((animation) => animation.finished.catch(() => undefined)));
    }
  });
}
