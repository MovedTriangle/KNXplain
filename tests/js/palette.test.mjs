// Tests of the pure functions in web/static/palette.js (rankHits, buildEntries, foldText). Plain `node --test`, no DOM:
// the dialog itself is checked in the browser (Task 2 browser check).
import "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const Palette = require(fileURLToPath(new URL("../../src/knxplain/web/static/palette.js", import.meta.url)));
const { rankHits, buildEntries, foldText } = Palette; // the dialog part of the module only starts when a document exists

const Nav = require(fileURLToPath(new URL("../../src/knxplain/web/static/nav.js", import.meta.url)));
// nav.js is the one source of the views, the palette lists the same; without the advanced view the matrix is missing
const NAV_VIEWS = Nav.NAV_GROUPS.flatMap((group) => group.views).filter((view) => !view.advanced);
const VIEW_HASHES = NAV_VIEWS.map((view) => `#${view.name}`);

test("the palette lists the matrix only in the advanced view", () => {
  const hashes = () => buildEntries(null).map((entry) => entry.href);
  assert.ok(!hashes().includes("#matrix"));
  Nav.setAdvanced(true);
  try { assert.ok(hashes().includes("#matrix")); } finally { Nav.setAdvanced(false); }
});
const entry = (label, extra = {}) => ({ kind: "room", label, hint: "", href: "#matrix", ...extra });
const labels = (hits) => hits.map((hit) => hit.label);

const DATA = {
  tree: [{ id: "B-1", name: "Haus", type: "Building", spaces: [{ id: "F-1", name: "EG", type: "Floor", spaces: [
    { id: "R-1", name: "Küche", type: "Room", spaces: [] }, { id: "R-2", name: "Bad", type: "Room", spaces: [] }] }] }],
  devices: [{ id: "2917dbd20f7b5633ba519ca8077600e1", address: "1.1.1", name: "Aktor", hardware: "ACT-4", location: ["EG", "Küche"] }],
  gas: [{ address: "1/1/1", name: "Küche-Licht", dpt: "1.001" }, { address: "9/9/9", name: "Unbenutzt", dpt: null }],
  functions: [{ id: "5e2a0c4b9d7f4b36a1c8e0f2d4b6a8c0", name: "Küche-Tischlicht", room_id: "R-1", scope: "area", planned: false },
    { id: "f2", name: "Zentrale Szene", room_id: null, scope: "central", planned: true }],
};

test("foldText ignores case, umlaut marks and folds ß to ss", () => {
  assert.equal(foldText("Küche"), "kuche");
  assert.equal(foldText("STRAßE"), "strasse");
  assert.equal(foldText("Ärger Öl Übung"), "arger ol ubung");
  assert.equal(foldText(null), "");
  assert.equal(foldText(undefined), "");
  assert.equal(foldText(42), "");
});

test("kuche finds Küche and strasse finds Straße", () => {
  assert.deepEqual(labels(rankHits("kuche", [entry("Küche"), entry("Bad")])), ["Küche"]);
  assert.deepEqual(labels(rankHits("strasse", [entry("Straße"), entry("Bad")])), ["Straße"]);
  assert.deepEqual(labels(rankHits("KÜCHE", [entry("küche")])), ["küche"]);
});

test("ranking: exact, then prefix, then word prefix, then substring", () => {
  const entries = [entry("Wohnküche"), entry("Gäste Küche"), entry("Küchenlicht"), entry("Küche")];
  assert.deepEqual(labels(rankHits("küche", entries)), ["Küche", "Küchenlicht", "Gäste Küche", "Wohnküche"]);
});

test("a word prefix is found after a hyphen or a slash", () => {
  assert.deepEqual(labels(rankHits("tisch", [entry("Wohnzimmertisch"), entry("Küche-Tischlicht")])), ["Küche-Tischlicht", "Wohnzimmertisch"]);
});

test("entries of the same rank keep their order", () => {
  const entries = [entry("Licht C"), entry("Licht A"), entry("Licht B")];
  assert.deepEqual(labels(rankHits("licht", entries)), ["Licht C", "Licht A", "Licht B"]);
});

test("a match in the hint ranks behind every match in the label", () => {
  const entries = [entry("Unbenutzt", { kind: "ga", hint: "9/9/9 · DPT 1.001" }), entry("Raum 9/9/9"), entry("Licht", { kind: "ga", hint: "1/1/1" })];
  assert.deepEqual(labels(rankHits("9/9/9", entries)), ["Raum 9/9/9", "Unbenutzt"]);
  assert.deepEqual(labels(rankHits("1/1/1", entries)), ["Licht"]);
});

test("an empty or blank query lists all views, even among other entries", () => {
  const views = buildEntries(null);
  const entries = [entry("Küche"), ...views, entry("Bad")];
  for (const query of ["", "   ", null, undefined]) {
    const hits = rankHits(query, entries);
    assert.deepEqual(hits.map((hit) => hit.href), VIEW_HASHES, String(query));
    assert.ok(hits.every((hit) => hit.kind === "view"));
  }
});

test("at most 20 hits", () => {
  const many = Array.from({ length: 60 }, (_, index) => entry(`Raum ${index}`));
  assert.equal(rankHits("raum", many).length, 20);
});

test("no hit gives an empty list", () => {
  assert.deepEqual(rankHits("zzz", [entry("Küche")]), []);
});

test("odd queries and odd entries never throw", () => {
  const odd = [null, undefined, 3, "text", [], {}, { label: null }, { label: 7, hint: {} }, { kind: "room" }];
  assert.deepEqual(rankHits("a", odd), []);
  assert.deepEqual(rankHits({}, [entry("Küche")]), []);
  assert.deepEqual(rankHits(12, [entry("Raum 12")]), []); // a non-string query counts as empty: no views among the entries
  for (const bad of [null, undefined, "x", 5, {}]) assert.deepEqual(rankHits("a", bad), []);
});

test("a query with regex characters is plain text", () => {
  assert.deepEqual(labels(rankHits("(", [entry("Küche (EG)"), entry("Bad")])), ["Küche (EG)"]);
  assert.deepEqual(rankHits(".*", [entry("Küche")]), []);
});

test("buildEntries gives all views with their hash routes first", () => {
  const entries = buildEntries(DATA);
  assert.deepEqual(entries.filter((e) => e.kind === "view").map((e) => e.href), VIEW_HASHES);
  assert.deepEqual(entries.filter((e) => e.kind === "view").map((e) => e.label), NAV_VIEWS.map((view) => view.label));
});

test("rooms come from the tree with their path and id, structural nodes do not", () => {
  const rooms = buildEntries(DATA).filter((e) => e.kind === "room");
  assert.deepEqual(rooms, [
    { kind: "room", label: "Küche", hint: "Raum · Haus › EG", href: "#rooms/R-1", id: "R-1" },
    { kind: "room", label: "Bad", hint: "Raum · Haus › EG", href: "#rooms/R-2", id: "R-2" },
  ]);
});

test("buildEntries leaves the data it reads untouched", () => {
  const before = JSON.stringify(DATA);
  buildEntries(DATA);
  buildEntries(DATA);
  assert.equal(JSON.stringify(DATA), before);
});

test("devices link by their UUID, never by the individual address", () => {
  const [device] = buildEntries(DATA).filter((e) => e.kind === "device");
  assert.equal(device.label, "Aktor");
  assert.equal(device.href, "#parameters/2917dbd20f7b5633ba519ca8077600e1");
  assert.equal(device.id, "2917dbd20f7b5633ba519ca8077600e1");
  assert.ok(device.hint.includes("1.1.1") && device.hint.includes("EG › Küche"));
  assert.ok(!device.href.includes("1.1.1"));
});

test("group addresses open the matrix and show the address in the hint", () => {
  const gas = buildEntries(DATA).filter((e) => e.kind === "ga");
  assert.deepEqual(gas, [
    { kind: "ga", label: "Küche-Licht", hint: "1/1/1 · DPT 1.001", href: "#matrix", id: "1/1/1" },
    { kind: "ga", label: "Unbenutzt", hint: "9/9/9", href: "#matrix", id: "9/9/9" },
  ]);
});

test("functions are function units: they open the focus view with the unit id and show where they are", () => {
  const entries = buildEntries(DATA).filter((e) => e.kind === "function");
  assert.deepEqual(entries, [
    { kind: "function", label: "Küche-Tischlicht", hint: "Haus › EG › Küche", href: "#focus/5e2a0c4b9d7f4b36a1c8e0f2d4b6a8c0", id: "5e2a0c4b9d7f4b36a1c8e0f2d4b6a8c0" },
    { kind: "function", label: "Zentrale Szene", hint: "Bereichsübergreifend · im Entwurf", href: "#focus/f2", id: "f2" },
  ]);
});

test("a function whose room is not in the tree still has a hint and a focus link", () => {
  const [fn] = buildEntries({ functions: [{ id: "u1", name: "Licht", room_id: "R-99" }] }).filter((e) => e.kind === "function");
  assert.deepEqual(fn, { kind: "function", label: "Licht", hint: "Funktion", href: "#focus/u1", id: "u1" });
});

test("the id of a function with special characters is escaped in the focus hash", () => {
  const [fn] = buildEntries({ functions: [{ id: "a b/c", name: "X" }] }).filter((e) => e.kind === "function");
  assert.equal(fn.href, "#focus/a%20b%2Fc");
});

test("an id with special characters is escaped in the hash", () => {
  const [device] = buildEntries({ devices: [{ id: "a b/c", name: "X" }] }).filter((e) => e.kind === "device");
  assert.equal(device.href, "#parameters/a%20b%2Fc");
});

test("a typed search finds a room, a device, an address and a function through the real builder", () => {
  const entries = buildEntries(DATA);
  assert.deepEqual(rankHits("kuche", entries).map((hit) => [hit.kind, hit.label]),
    [["room", "Küche"], ["ga", "Küche-Licht"], ["function", "Küche-Tischlicht"], ["device", "Aktor"]]);
  assert.deepEqual(rankHits("tischlicht", entries).map((hit) => [hit.kind, hit.label]), [["function", "Küche-Tischlicht"]]);
});

test("missing or odd data gives the views and never throws", () => {
  for (const data of [undefined, null, {}, 5, "x", { tree: "x", devices: {}, gas: 3, functions: null }, { functions: "x", tree: [null] }]) {
    assert.deepEqual(buildEntries(data).map((e) => e.href), VIEW_HASHES, JSON.stringify(data));
  }
});

test("odd rows are skipped or get a neutral label, a null name never prints null", () => {
  const entries = buildEntries({
    tree: [null, { id: "R-9", name: null, type: "Room" }, { name: "ohne Id", type: "Room" }, "x"],
    devices: [null, { id: 5 }, { id: "d1", name: null, hardware: null, address: null, location: null }],
    gas: [null, {}, { address: "2/2/2", name: null, dpt: null }],
    functions: [null, 5, { id: "u", name: null }, { id: "u2", name: "G", room_id: 5, scope: {}, planned: "yes" }, { name: "ohne Id" }],
  });
  const rest = entries.filter((e) => e.kind !== "view");
  assert.ok(rest.length >= 4);
  for (const row of rest) {
    for (const text of [row.label, row.hint]) assert.ok(typeof text === "string" && !/null|undefined|\[object/.test(text), JSON.stringify(row));
    assert.ok(row.label.trim() !== "", JSON.stringify(row));
  }
  assert.ok(entries.some((e) => e.kind === "ga" && e.label === "2/2/2"));
});

test("statusText counts the hits for the live region and mentions a running load", () => {
  assert.equal(Palette.statusText(0, false), "Keine Treffer");
  assert.equal(Palette.statusText(1, false), "1 Treffer");
  assert.equal(Palette.statusText(7, false), "7 Treffer");
  assert.equal(Palette.statusText(7, true), "7 Treffer, weitere Einträge werden geladen");
  assert.equal(Palette.statusText("x", false), "Keine Treffer");
});

test("kindLabel names every kind in German and never throws", () => {
  assert.deepEqual(["view", "room", "device", "ga", "function"].map(Palette.kindLabel), ["Ansicht", "Raum", "Gerät", "Adresse", "Funktion"]);
  assert.equal(Palette.kindLabel("neu"), "Eintrag");
  assert.equal(Palette.kindLabel(undefined), "Eintrag");
});

test("tree nodes without id, name or type are skipped or neutral, never a throw (project.get allows them)", () => {
  const tree = [{ id: null, name: "Garage", type: "Building", devices: [], spaces: [{ id: null, name: "Werkstatt", type: "Room", spaces: [] }] },
    { id: null, name: null, type: null }, { id: "R-7", name: null, type: null, spaces: [{ id: "R-8", name: "Keller", type: "Room" }] }];
  const rooms = buildEntries({ tree }).filter((e) => e.kind === "room");
  assert.deepEqual(rooms.map((room) => room.id), ["R-7", "R-8"]);
  assert.equal(rooms[0].label, "Unbenannter Raum");
  assert.equal(rooms[1].hint, "Raum");
});

test("a very deep or wide tree is walked without recursion errors", () => {
  let node = { id: "R-0", name: "Tief", type: "Room", spaces: [] };
  for (let depth = 1; depth < 5000; depth += 1) node = { id: `S-${depth}`, name: "Etage", type: "Floor", spaces: [node] };
  assert.equal(buildEntries({ tree: [node] }).filter((e) => e.kind === "room").length, 1);
});

