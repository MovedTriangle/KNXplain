// Tests of the pure functions in web/static/docs.js (docsModel, docTabs, csvUrl, footerText). Plain `node --test`, no DOM: the view and the print
// preview are checked in the browser against the demo server.
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Docs = require(fileURLToPath(new URL("docs.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const ENTRY = CONTRACT.endpoints["documents.get"];
const { docsModel, docTabs, csvUrl, footerText, failureText } = Docs;

const BOOK = { name: "room-book", title: "Raumbuch", project_name: "Testhaus", project_version: "Änderung 3", as_of: "2026-11-18T10:00:00+00:00",
  rooms: [{ id: "R-1", name: "Küche", path: ["Haus", "EG", "Küche"], devices: [{ id: "d", name: "Taster", hardware: "Taster 4-fach", address: "1.1.2" }],
    functions: [{ id: "f", name: "Deckenlicht", template: "Licht schalten", addresses: ["1/0/10"] }],
    rockers: [{ device: "Taster", object: "Wippe 1", address: "1/1/1", function: "Deckenlicht", targets: ["Aktor, Kanal 1"] }] }] };

test("the contract example fits its shape and becomes a table", () => {
  assert.deepEqual(Api.validateShape(ENTRY.response, ENTRY.example), []);
  const model = docsModel(ENTRY.example, "UTC");
  assert.deepEqual([model.state, model.kind, model.title], ["ready", "table", "Adressliste"]);
  assert.deepEqual(model.columns, [{ key: "address", label: "Gruppenadresse" }, { key: "name", label: "Name" }]);
  assert.deepEqual(model.rows, [["1/1/1", "Küche-Licht"]]);
  assert.equal(model.countText, "1 Eintrag");
});

test("the footer of each page names the project, its version and the time of the project file", () => {
  assert.equal(footerText(ENTRY.example, "UTC"), "Testhaus · Änderung 3 · Stand 18.11.2026, 10:00 Uhr");
  assert.equal(docsModel(ENTRY.example, "UTC").footer, "Testhaus · Änderung 3 · Stand 18.11.2026, 10:00 Uhr");
  assert.equal(footerText({ project_version: "Änderung 3" }), "Änderung 3");
  assert.equal(footerText({}), "");
  assert.equal(footerText(null), "");
});

test("the room book becomes one section per room with devices, functions and the rocker assignment", () => {
  const model = docsModel(BOOK, "UTC");
  assert.deepEqual([model.state, model.kind, model.rooms.length], ["ready", "rooms", 1]);
  const [room] = model.rooms;
  assert.deepEqual([room.name, room.pathText], ["Küche", "Haus › EG › Küche"]);
  assert.deepEqual(room.devices, ["Taster (Taster 4-fach) · 1.1.2"]);
  assert.deepEqual(room.functions, ["Deckenlicht · Licht schalten · 1/0/10"]);
  assert.deepEqual(room.rockers, ["Taster, Wippe 1 sendet auf 1/1/1 · Funktion Deckenlicht · Empfänger: Aktor, Kanal 1"]);
  assert.equal(model.countText, "1 Raum");
});

test("an empty room has texts instead of empty lists", () => {
  const model = docsModel({ ...BOOK, rooms: [{ id: "R-2", name: "Bad", path: ["Haus", "EG", "Bad"] }] });
  assert.deepEqual(model.rooms[0].devices, []);
  assert.deepEqual([model.rooms[0].emptyDevices, model.rooms[0].emptyFunctions, model.rooms[0].emptyRockers], ["Keine Geräte in diesem Raum.", "Keine Funktionen in diesem Raum.", "Keine Wippen mit Verknüpfung."]);
});

test("a rocker without a function or receivers is still a readable line", () => {
  const model = docsModel({ ...BOOK, rooms: [{ id: "R", name: "R", path: ["R"], rockers: [{ device: "T", object: "W", address: "1/1/1", function: "", targets: [] }, {}] }] });
  assert.deepEqual(model.rooms[0].rockers, ["T, W sendet auf 1/1/1 · ohne Empfänger", "Wippe ohne Angaben"]);
});

test("rows follow the columns, odd cells are text and nothing prints undefined", () => {
  const model = docsModel({ ...ENTRY.example, columns: [{ key: "a", label: "A" }, { key: "b" }, { label: "ohne Schlüssel" }, 5], rows: [{ a: 1, b: ["x", "y"], z: "unused" }, { a: null }, 7, { a: { o: 1 } }] });
  assert.deepEqual(model.columns, [{ key: "a", label: "A" }, { key: "b", label: "b" }]);
  assert.deepEqual(model.rows, [["1", "x, y"], ["", ""], ["", ""], ["", ""]]);
  assert.ok(!/undefined|null|\[object/.test(model.rows.flat().join(" ")));
});

test("no entries is an empty state with a text, a count is plural", () => {
  const empty = docsModel({ ...ENTRY.example, rows: [] });
  assert.deepEqual([empty.state, empty.message], ["empty", "Keine Einträge in diesem Dokument."]);
  assert.equal(docsModel({ ...BOOK, rooms: [] }).message, "Keine Räume im Projekt.");
  assert.equal(docsModel({ ...ENTRY.example, rows: [{ address: "a" }, { address: "b" }] }).countText, "2 Einträge");
  assert.equal(docsModel({ ...BOOK, rooms: [BOOK.rooms[0], BOOK.rooms[0]] }).countText, "2 Räume");
});

test("a broken answer is an error state with a text and never throws", () => {
  for (const odd of [undefined, null, [], "x", 5, {}, { rows: "x" }, { rows: [] }, { columns: [] }, { rooms: "x" }]) {
    const model = docsModel(odd);
    assert.equal(model.state, "error", JSON.stringify(odd));
    assert.match(model.message, /Das Dokument konnte nicht gelesen werden/);
  }
});

test("a missing title and an unknown name are neutral", () => {
  assert.equal(docsModel({ ...ENTRY.example, title: undefined, name: "new-document" }).title, "Dokument new-document");
  assert.equal(docsModel({ ...ENTRY.example, title: " ", name: undefined }).title, "Dokument");
});

test("the tabs are the seven documents and the CSV link carries format and room", () => {
  assert.deepEqual(docTabs().map((tab) => tab.name), ["room-book", "function-list", "button-list", "terminal-plan", "address-list", "bill-of-materials", "handover"]);
  assert.deepEqual(docTabs().slice(1, 3).map((tab) => tab.label), ["Funktionsliste", "Tasterliste"]);
  assert.equal(docTabs().at(-1).label, "Übergabeprotokoll");
  assert.equal(Docs.archiveUrl(), "/api/documents-archive");
  assert.equal(docTabs().find((tab) => tab.name === "room-book").label, "Raumbuch");
  assert.equal(csvUrl("address-list", ""), "/api/documents/address-list?format=csv");
  assert.equal(csvUrl("room-book", "R-1"), "/api/documents/room-book?format=csv&space=R-1");
  assert.equal(csvUrl("room book/../x", " "), "/api/documents/room%20book%2F..%2Fx?format=csv");
  assert.equal(csvUrl(undefined, undefined), "/api/documents/?format=csv");
});

test("the failure text is the server text or a German fallback", () => {
  assert.equal(failureText({ ok: false, status: 422, error: { message: "Raum oder Bereich nicht gefunden." } }), "Raum oder Bereich nicht gefunden.");
  for (const odd of [undefined, null, {}, { error: {} }]) assert.match(failureText(odd), /konnte nicht geladen werden/);
});

test("in English the footer, the room book, the counts and the tabs are the texts of the code, with the locale for the time", () => {
  inEnglish(() => {
    assert.equal(footerText(ENTRY.example, "UTC"), "Testhaus · Änderung 3 · As of 11/18/2026, 10:00");
    const [room] = docsModel(BOOK, "UTC").rooms;
    assert.deepEqual(room.rockers, ["Taster, Wippe 1 sends to 1/1/1 · Function Deckenlicht · Receivers: Aktor, Kanal 1"]);
    assert.deepEqual([room.emptyDevices, room.emptyFunctions, room.emptyRockers], ["No devices in this room.", "No functions in this room.", "No rockers with a link."]);
    assert.deepEqual([docsModel(ENTRY.example, "UTC").countText, docsModel({ ...BOOK, rooms: [BOOK.rooms[0], BOOK.rooms[0]] }).countText], ["1 entry", "2 rooms"]);
    assert.deepEqual(docTabs().map((tab) => tab.label), ["Room book", "Function list", "Button list", "Terminal plan", "Address list", "Bill of materials", "Handover report"]);
    assert.equal(docsModel(null).message, "The document could not be read.");
  });
});
