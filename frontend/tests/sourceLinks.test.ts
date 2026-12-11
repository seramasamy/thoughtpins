import assert from "node:assert/strict";
import test from "node:test";
import { firstWebUrl } from "../src/components/format.ts";

// A saved page chooses its own canonical link. "Open original" must not hand
// the browser an app or script scheme from it; the mobile apps filter the same way.
test("open original skips a link that is not a web address and uses the next one", () => {
  assert.equal(firstWebUrl("javascript:alert(1)", "https://example.com/a"), "https://example.com/a");
  assert.equal(firstWebUrl("thoughtpins://open", null, "http://example.com/b"), "http://example.com/b");
  assert.equal(firstWebUrl("/relative/path", "HTTPS://Example.com/c"), "HTTPS://Example.com/c");
});

test("open original is hidden when no candidate is a web address", () => {
  assert.equal(firstWebUrl("data:text/html,hi", "mailto:a@example.com", "not a url"), "");
  assert.equal(firstWebUrl(null, undefined, ""), "");
});

test("the first web address wins, as before", () => {
  assert.equal(firstWebUrl("https://example.com/canonical", "https://example.com/source"), "https://example.com/canonical");
});
