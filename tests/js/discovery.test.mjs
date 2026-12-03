// Tests of the pure part of the bus search view (web/static/discovery.js). Plain `node --test`, no DOM.
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const D = require(fileURLToPath(new URL("../../src/knxplain/web/static/discovery.js", import.meta.url)));

const ok = (data) => ({ ok: true, status: 200, data, error: null });
const failed = (status, message) => ({ ok: false, status, data: null, error: { status, message, fields: [] } });
const device = (extra) => ({ observation_id: "5320a44e489c544fa2b5c63adab3a7eb", address: "1.1.5", status: "new", device_id: null, differences: null,
  program: { manufacturer: 131, number: 41, version: 18 }, application: { name: "Schaltaktor", exact: true }, product: { name: "AKI-0416.03" },
  manufacturer_name: "MDT technologies", mask: "0x07b0", problem: null, ...extra });
const SNAPSHOT = { state: "idle", progress: { phase: null, done: 0, total: 0, current: null }, line: "1.1", finished: "2026-11-27T10:00:00+00:00",
  bus_available: true, bus_connected: false, products: ["mdt.knxprod"], devices: [device(), device({ observation_id: "b".repeat(32), address: "1.1.7", status: "known", device_id: "d1", differences: 0 })],
  not_found: [{ address: "1.1.9", device_id: "d2", name: "Dimmer Flur" }] };

test("the line must be area.line with 0 to 15 like the server", () => {
  for (const good of ["1.1", "0.0", "15.15", " 1.1 "]) assert.equal(D.lineProblem(good), "", good);
  for (const bad of ["", "1", "1.1.1", "16.1", "1.16", "a.b", "01.1x", null, 5]) assert.notEqual(D.lineProblem(bad), "", String(bad));
  assert.deepEqual(D.startBody(" 1.2 "), { line: "1.2" });
});

test("a finished search is summed up and grouped, new devices first", () => {
  const model = D.snapshotModel(ok(SNAPSHOT), { editable: true });
  assert.equal(model.state, "ready");
  assert.equal(model.running, false);
  assert.match(model.summary, /^Linie 1\.1: 2 Geräte gefunden, 1 davon neu, 1 Projektgerät nicht gefunden\. Stand: /);
  assert.deepEqual(model.groups.map((group) => [group.status, group.items.length]), [["new", 1], ["known", 1]]);
  const fresh = model.groups[0].items[0];
  assert.equal(fresh.title, "AKI-0416.03");
  assert.equal(fresh.meta, "1.1.5 · MDT technologies · Maskenversion 0x07b0");
  assert.equal(fresh.adopt.allowed, true);
  assert.equal(fresh.adopt.label, "Ins Projekt übernehmen");
  assert.equal(model.groups[1].items[0].adopt, null);
  assert.deepEqual(model.groups[1].items[0].lines.at(-1), "Die Verknüpfungen stimmen mit dem Projekt überein.");
  assert.deepEqual(model.notFound, [{ address: "1.1.9", name: "Dimmer Flur" }]);
});

test("nothing searched yet and a running search have their own texts", () => {
  assert.equal(D.snapshotModel(ok({ ...SNAPSHOT, finished: null, line: null, devices: [], not_found: [] }), { editable: true }).summary, "Noch keine Suche durchgeführt.");
  const running = D.snapshotModel(ok({ ...SNAPSHOT, state: "running", progress: { phase: "search", done: 17, total: 254, current: "1.1.17" } }), { editable: true });
  assert.equal(running.running, true);
  assert.equal(running.summary, "Suche (1.1.17): 17 von 254");
  assert.equal(running.canStart, false);
  assert.equal(running.groups.length, 0);
});

test("the start needs a gateway, not a connection, and no running search, and says why not", () => {
  assert.equal(D.snapshotModel(ok(SNAPSHOT), { editable: true }).canStart, true);
  const offline = D.snapshotModel(ok({ ...SNAPSHOT, bus_available: false }), { editable: true });
  assert.equal(offline.canStart, false);
  assert.equal(offline.blocked, "Es ist kein Gateway eingetragen. Das Gateway tragen Sie in den Projekteinstellungen ein.");
  assert.equal(offline.groups[0].items[0].adopt.allowed, false);
});

test("without product data the hint warns, the adopt button says so", () => {
  const model = D.snapshotModel(ok({ ...SNAPSHOT, devices: [device({ application: null, product: null })] }), { editable: true, productFiles: 0 });
  assert.match(model.productHint, /ohne Parameter/);
  assert.equal(D.snapshotModel(ok(SNAPSHOT), { editable: true, productFiles: 2 }).productHint, "");
  const item = model.groups[0].items[0];
  assert.equal(item.title, "Unbekanntes Produkt");
  assert.equal(item.adopt.label, "Ohne Herstellerdaten übernehmen");
  assert.equal(D.snapshotModel(ok(SNAPSHOT), { editable: true }).productHint, "");
});

test("a device without application or a read-only project cannot be adopted", () => {
  const empty = D.snapshotModel(ok({ ...SNAPSHOT, devices: [device({ program: { manufacturer: 0, number: 65535, version: 255 } })] }), { editable: true });
  assert.equal(empty.groups[0].items[0].adopt.allowed, false);
  assert.match(empty.groups[0].items[0].adopt.reason, /keine Applikation geladen/);
  const notLoaded = D.snapshotModel(ok({ ...SNAPSHOT, devices: [device({ reason: "not_loaded" })] }), { editable: true });
  assert.equal(notLoaded.groups[0].items[0].adopt.allowed, false);
  const readOnly = D.snapshotModel(ok(SNAPSHOT), { editable: false });
  assert.equal(readOnly.groups[0].items[0].adopt.allowed, false);
  assert.match(readOnly.groups[0].items[0].adopt.reason, /schreibgeschützt/);
});

test("odd answers give an error state and never throw", () => {
  assert.deepEqual(D.snapshotModel(failed(500, "Server weg"), {}), { state: "error", message: "Server weg" });
  for (const odd of [null, undefined, 4, ok(null), ok({}), ok({ devices: 3 })]) assert.equal(D.snapshotModel(odd, {}).state, "error");
  const strange = D.snapshotModel(ok({ ...SNAPSHOT, devices: [null, 4, device({ status: "brand_new" })] }), { editable: true });
  assert.deepEqual(strange.groups.map((group) => group.status), ["other"]);
});

test("the texts after a start and an adoption", () => {
  assert.equal(D.failureText(failed(409, "Der Bus ist nicht verbunden.")), "Der Bus ist nicht verbunden.");
  assert.equal(D.failureText(null), "Die Anfrage ist fehlgeschlagen.");
  assert.deepEqual(D.adoptResult(ok({ messages: ["1.1.5: Gerät übernommen"], dropped_plans: [], device: { id: "e8" } })),
    { ok: true, text: "1.1.5: Gerät übernommen", href: "#parameters/e8" });
  assert.deepEqual(D.adoptResult(ok({ messages: [], dropped_plans: [], device: {} })), { ok: true, text: "Gerät übernommen.", href: "" });
  assert.deepEqual(D.adoptResult(failed(422, "Das Gerät antwortet nicht.")), { ok: false, text: "Das Gerät antwortet nicht.", href: "" });
});

const linesOf = (extra) => D.snapshotModel(ok({ ...SNAPSHOT, devices: [device(extra)] }), { editable: true }).groups[0].items[0].lines;

test("the serial number is shown like on the label of the device, manufacturer first", () => {
  assert.ok(linesOf({ serial_number: "00837b821459" }).includes("Seriennummer 0083:7B821459"));
});

test("a device without a readable serial number says so", () => {
  assert.ok(linesOf({ serial_number: null }).includes("Keine Seriennummer gelesen"));
});

test("a result of an older version without the field shows no serial line", () => {
  assert.ok(!linesOf({}).some((line) => line.includes("Seriennummer")));
});

test("the singular of the differences is German too", () => {
  const one = D.snapshotModel(ok({ ...SNAPSHOT, devices: [device({ status: "known", differences: 1 })] }), { editable: true }).groups[0].items[0].lines;
  const three = D.snapshotModel(ok({ ...SNAPSHOT, devices: [device({ status: "known", differences: 3 })] }), { editable: true }).groups[0].items[0].lines;
  assert.ok(one.includes("1 Unterschied zu den Verknüpfungen im Projekt."));
  assert.ok(three.includes("3 Unterschiede zu den Verknüpfungen im Projekt."));
});

test("in English the search keeps every condition of the texts before a bus access", () => inEnglish(() => {
  const model = D.snapshotModel(ok(SNAPSHOT), { editable: true });
  assert.match(model.summary, /^Line 1\.1: 2 devices found, 1 of them new, 1 project device not found\. As of /);
  assert.equal(model.groups[0].label, "New on the bus, not in the project");
  assert.equal(model.groups[0].items[0].adopt.label, "Adopt into the project");
  assert.equal(D.lineProblem("1"), "The line has the form area.line, for example 1.1 (area and line 0 to 15).");
  const offline = D.snapshotModel(ok({ ...SNAPSHOT, bus_available: false }), { editable: true });
  assert.equal(offline.blocked, "No gateway is set. Enter the gateway in the project settings.");
  assert.equal(offline.groups[0].items[0].adopt.reason, "No gateway is set.");
  const empty = D.snapshotModel(ok({ ...SNAPSHOT, devices: [device({ reason: "not_loaded" })] }), { editable: true });
  assert.equal(empty.groups[0].items[0].adopt.reason, "Adoption is not possible: No application is loaded in the device.");
  assert.equal(D.snapshotModel(ok(SNAPSHOT), { editable: false }).groups[0].items[0].adopt.reason, "This project is read-only.");
  assert.equal(D.adoptResult(ok({ messages: [], dropped_plans: [], device: {} })).text, "Device adopted.");
}));
