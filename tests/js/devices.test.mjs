// Pure part of the device list (#devices): one row per device, sorted by address, the age of the reading as text, a text filter.
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const D = require(fileURLToPath(new URL("../../src/knxplain/web/static/devices.js", import.meta.url)));

const device = (extra) => ({ id: "a".repeat(32), address: "1.1.2", name: "Aktor Küche", hardware: "AKS-0816.03", location: ["EG", "Küche"], space_id: "R-1",
  identity_only: false, reading: "fresh", ...extra });
const ok = (data) => ({ ok: true, status: 200, data });

test("a device becomes a row with links to its parameters and its room", () => {
  const [row] = D.deviceListModel(ok([device()])).rows;
  assert.deepEqual(row, { id: "a".repeat(32), name: "Aktor Küche", href: `#parameters/${"a".repeat(32)}`, address: "1.1.2", product: "AKS-0816.03",
    room: "EG › Küche", roomHref: "#rooms/R-1", readingText: "aktuell", reading: "fresh" });
});

test("a device without room, product, name or address still has a row", () => {
  const [row] = D.deviceListModel(ok([device({ name: null, hardware: null, location: [], space_id: null, address: null })])).rows;
  assert.deepEqual([row.name, row.product, row.room, row.roomHref, row.address], ["Gerät ohne Namen", "keine Produktdaten", "Ohne Raum", "#rooms/ohne-raum", ""]);
});

test("the reading is a text, never only a colour", () => {
  const texts = ["fresh", "stale", "missing", "invalid", "odd"].map((reading) => D.deviceListModel(ok([device({ reading })])).rows[0].readingText);
  assert.deepEqual(texts, ["aktuell", "älter als 24 Stunden", "fehlt", "unbrauchbar", "unbekannt"]);
});

test("the rows are sorted by address, numbers as numbers, devices without address last", () => {
  const rows = D.deviceListModel(ok([device({ id: "1", address: "1.1.10" }), device({ id: "2", address: null }), device({ id: "3", address: "1.1.2" }),
    device({ id: "4", address: "1.0.20" })])).rows;
  assert.deepEqual(rows.map((row) => row.id), ["4", "3", "1", "2"]);
});

test("the filter looks in name, address, product and room, without case", () => {
  const rows = D.deviceListModel(ok([device({ id: "1" }), device({ id: "2", name: "Dimmer Flur", address: "1.1.3", hardware: "DIM", location: ["OG", "Flur"] })])).rows;
  for (const [query, ids] of [["küche", ["1"]], ["1.1.3", ["2"]], ["dim", ["2"]], ["flur", ["2"]], ["  ", ["1", "2"]], ["xyz", []]]) {
    assert.deepEqual(D.filterRows(rows, query).map((row) => row.id), ids, query);
  }
});

test("no device is the empty state, an odd answer the error state", () => {
  assert.equal(D.deviceListModel(ok([])).state, "empty");
  for (const odd of [null, {}, ok(null), ok({})]) assert.equal(D.deviceListModel(odd).state, "error");
  assert.equal(D.deviceListModel({ ok: false, error: { message: "Kaputt." } }).message, "Kaputt.");
});

test("in English the row texts, the reading texts and the error text are the texts of the code", () => {
  inEnglish(() => {
    const [row] = D.deviceListModel(ok([device({ name: null, hardware: null, location: [], space_id: null })])).rows;
    assert.deepEqual([row.name, row.product, row.room, row.readingText], ["Device without a name", "no product data", "No room", "current"]);
    const texts = ["stale", "missing", "invalid", "odd"].map((reading) => D.deviceListModel(ok([device({ reading })])).rows[0].readingText);
    assert.deepEqual(texts, ["older than 24 hours", "missing", "unusable", "unknown"]);
    assert.equal(D.deviceListModel(null).message, "The devices could not be read.");
  });
});
