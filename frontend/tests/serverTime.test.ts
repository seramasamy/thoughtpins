import assert from "node:assert/strict";
import test from "node:test";
import { formatConversationDay, parseServerTime } from "../src/components/format.ts";

// CI runs in UTC, where a bare time reads the same either way; the bug needs an offset.
process.env.TZ = "America/New_York";

// The API sends UTC without an offset. Read as local time, a chat message saved
// at 23:12 in New York reloaded as 04:12 and landed under the next day.
test("a server time without an offset is read as UTC", () => {
  assert.equal(parseServerTime("2026-12-09T04:12:33.123456").toISOString(), "2026-12-09T04:12:33.123Z");
  assert.equal(parseServerTime("2026-12-09T04:12").toISOString(), "2026-12-09T04:12:00.000Z");
});

test("a time that carries an offset, or a bare date, is left alone", () => {
  assert.equal(parseServerTime("2026-12-09T04:12:33Z").toISOString(), "2026-12-09T04:12:33.000Z");
  assert.equal(parseServerTime("2026-12-08T23:12:33-05:00").toISOString(), "2026-12-09T04:12:33.000Z");
  assert.equal(parseServerTime("2026-12-09").toISOString(), new Date("2026-12-09").toISOString());
  assert.ok(Number.isNaN(parseServerTime("not a date").valueOf()));
});

test("a reloaded message falls on the same day as it did when it was sent", () => {
  const sent = new Date("2026-12-09T04:12:33Z");
  assert.equal(formatConversationDay("2026-12-09T04:12:33", sent), "Today");
});
