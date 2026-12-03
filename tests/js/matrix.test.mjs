// Tests of the pure functions in web/static/matrix.js (cellAction, cellKey, matrixModel, moveFocus, pageLabel, ...).
// Plain `node --test`, no DOM: the table, the side panel and the keyboard handling are checked in the browser (Task 4).
// The texts are English in the code; these tests run in German with the real catalog (as /i18n.js serves it), one test in English.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { inEnglish } from "./german.mjs";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Matrix = require(fileURLToPath(new URL("matrix.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const { cellAction, cellKey, matrixModel, moveFocus, pageLabel, clampOffset, roomOptions, previewBody, previewModel, commitBody, canCommit,
  failureNotice, roomItems, queryParams } = Matrix;

const ROW = "d956304dff2b56398d1da7d0929d43d1/O-1";
const COL = "2917dbd20f7b5633ba519ca8077600e1/O-2";
const payload = (extra = {}) => ({
  rows: [{ id: "r1", name: "Taster Küche", sub: "Wippe 1" }],
  cols: [{ id: "c1", name: "Licht Küche", sub: "Schalten", tag: "1.001" }, { id: "c2", name: "Dimmer", sub: "Dimmen", tag: "3.007" }],
  cells: { "r1|c1": "possible", "r1|c2": "incompatible" }, reasons: { "r1|c2": "Datentypen passen nicht zusammen: 1.001 und 3.007." },
  total_rows: 1, total_cols: 2, ...extra,
});

test("in English the texts are the ones of the code", () => {
  inEnglish(() => {
    const errorModel = matrixModel(null);
    assert.match(errorModel.message, /could not be read/);
    const emptyModel = matrixModel({ rows: [], cols: [] });
    assert.match(emptyModel.message, /No senders and no receivers/);
  });
});

// --- cellAction, cellKey ---

test("cellAction: only a possible cell asks for a preview", () => {
  assert.equal(cellAction("possible"), "preview");
  assert.equal(cellAction("linked"), "none");
  assert.equal(cellAction("incompatible"), "none");
});

test("cellAction: an unknown or missing state does nothing", () => {
  for (const odd of ["blocked", "", undefined, null, 3, {}, "POSSIBLE"]) assert.equal(cellAction(odd), "none", String(odd));
});

test("cellKey joins row and column the way the server keys the cells", () => {
  assert.equal(cellKey("a/O-1", "b/O-2"), "a/O-1|b/O-2");
});

// --- matrixModel ---

test("matrixModel of the contract example: one row, two columns, states, labels", () => {
  const model = matrixModel(CONTRACT.endpoints["matrix.get"].example);
  assert.equal(model.state, "ready");
  assert.equal(model.rows.length, 1);
  assert.equal(model.cols.length, 2);
  assert.deepEqual(model.grid[0].map((cell) => cell.state), ["possible", "incompatible"]);
  assert.equal(model.totalRows, 1);
  assert.equal(model.totalCols, 2);
});

test("matrixModel: a possible cell has symbol, word, action and the label of the brief", () => {
  const cell = matrixModel(payload()).grid[0][0];
  assert.equal(cell.label, "Taster Küche, Wippe 1 → Licht Küche, Schalten: möglich, 1 Klick");
  assert.equal(cell.action, "preview");
  assert.equal(cell.key, "r1|c1");
  assert.equal(cell.rowId, "r1");
  assert.equal(cell.colId, "c1");
  assert.ok(cell.symbol && cell.word, "symbol and visible word, never colour alone");
});

test("matrixModel: every state has its own symbol and its own word", () => {
  const model = matrixModel(payload({ cells: { "r1|c1": "linked", "r1|c2": "incompatible" } }));
  const [linked, incompatible] = model.grid[0];
  const possible = matrixModel(payload()).grid[0][0];
  assert.equal(new Set([linked.symbol, incompatible.symbol, possible.symbol]).size, 3);
  assert.equal(new Set([linked.word, incompatible.word, possible.word]).size, 3);
  assert.match(linked.label, /verknüpft$/);
  assert.match(incompatible.label, /nicht kompatibel$/);
  assert.equal(linked.action, "none");
  assert.equal(incompatible.action, "none");
});

test("matrixModel: the reason of a cell is carried to the cell, an empty reason stays empty", () => {
  const [possible, incompatible] = matrixModel(payload()).grid[0];
  assert.equal(incompatible.reason, "Datentypen passen nicht zusammen: 1.001 und 3.007.");
  assert.equal(possible.reason, "");
});

test("matrixModel: an empty answer is an empty state with a German text", () => {
  for (const empty of [{}, { rows: [], cols: [], cells: {}, reasons: {}, total_rows: 0, total_cols: 0 }]) {
    const model = matrixModel(empty);
    assert.equal(model.state, "empty");
    assert.match(model.message, /Keine Sender und keine Empfänger/);
    assert.deepEqual([model.rows, model.cols, model.grid], [[], [], []]);
  }
});

test("matrixModel: no rows or no columns say which axis is empty", () => {
  assert.match(matrixModel(payload({ rows: [], total_rows: 0 })).message, /Keine Sender/);
  assert.match(matrixModel(payload({ cols: [], total_cols: 0 })).message, /Keine Empfänger/);
  assert.equal(matrixModel(payload({ rows: [], total_rows: 0 })).state, "empty");
});

test("matrixModel: a missing payload or a payload of the wrong type is an error state, never a throw", () => {
  for (const broken of [undefined, null, "text", 42, true, [], () => 1]) {
    const model = matrixModel(broken);
    assert.equal(model.state, "error", String(broken));
    assert.match(model.message, /Matrix/);
    assert.deepEqual(model.rows, []);
    assert.deepEqual(model.cols, []);
  }
});

test("matrixModel: missing optional fields (sub, tag, reasons, totals) take defaults", () => {
  const model = matrixModel({ rows: [{ id: "r1", name: "Taster" }], cols: [{ id: "c1", name: "Aktor" }], cells: { "r1|c1": "possible" } });
  assert.equal(model.state, "ready");
  assert.equal(model.rows[0].sub, "");
  assert.equal(model.cols[0].tag, "");
  assert.equal(model.cols[0].tagLabel, "kein Datentyp");
  assert.equal(model.grid[0][0].label, "Taster → Aktor: möglich, 1 Klick");
  assert.equal(model.grid[0][0].reason, "");
  assert.equal(model.totalRows, 1);
  assert.equal(model.totalCols, 1);
});

test("matrixModel: a row without a name still has a readable title", () => {
  const model = matrixModel({ rows: [{ id: "r1" }], cols: [{ id: "c1", name: "A" }], cells: {} });
  assert.equal(model.rows[0].title, "Unbenanntes Objekt");
});

test("matrixModel: an unknown cell state is neutral, has a text and does nothing", () => {
  const model = matrixModel(payload({ cells: { "r1|c1": "blocked", "r1|c2": "linked" } }));
  const cell = model.grid[0][0];
  assert.equal(cell.state, "unknown");
  assert.equal(cell.action, "none");
  assert.equal(cell.word, "unbekannt");
  assert.match(cell.label, /unbekannt$/);
  assert.match(cell.reason, /Unbekannter Zustand/);
  assert.match(cell.reason, /blocked/);
});

test("matrixModel: a cell the server did not send is unknown, not a crash", () => {
  const model = matrixModel(payload({ cells: {} }));
  assert.deepEqual(model.grid[0].map((cell) => cell.state), ["unknown", "unknown"]);
});

test("matrixModel: odd cell values and odd reasons never throw", () => {
  const model = matrixModel(payload({ cells: { "r1|c1": null, "r1|c2": { state: "linked" } }, reasons: "kaputt" }));
  assert.deepEqual(model.grid[0].map((cell) => cell.state), ["unknown", "unknown"]);
  const lists = matrixModel({ rows: ["x", 3, null, { id: 7 }, { id: "r1", name: "T" }], cols: "kaputt", cells: [], reasons: [], total_rows: "viele", total_cols: -4 });
  assert.equal(lists.state, "empty");
  assert.equal(lists.totalRows, 1);
  assert.equal(lists.totalCols, 0);
});

test("matrixModel: an id like __proto__ is no way to read the prototype", () => {
  const model = matrixModel({ rows: [{ id: "__proto__", name: "T" }], cols: [{ id: "constructor", name: "A" }], cells: {}, reasons: {} });
  assert.equal(model.grid[0][0].state, "unknown");
});

test("matrixModel: names with markup stay plain text in the model", () => {
  const model = matrixModel(payload({ rows: [{ id: "r1", name: "<b>x</b>", sub: "" }] }));
  assert.equal(model.rows[0].name, "<b>x</b>");
});

// --- moveFocus ---

const at = (row, col) => ({ row, col });

test("moveFocus: the arrow keys move one cell", () => {
  assert.deepEqual(moveFocus(at(1, 1), "ArrowDown", 3, 3), at(2, 1));
  assert.deepEqual(moveFocus(at(1, 1), "ArrowUp", 3, 3), at(0, 1));
  assert.deepEqual(moveFocus(at(1, 1), "ArrowRight", 3, 3), at(1, 2));
  assert.deepEqual(moveFocus(at(1, 1), "ArrowLeft", 3, 3), at(1, 0));
});

test("moveFocus: at an edge the focus stays, it does not wrap", () => {
  assert.deepEqual(moveFocus(at(0, 0), "ArrowUp", 3, 3), at(0, 0));
  assert.deepEqual(moveFocus(at(0, 0), "ArrowLeft", 3, 3), at(0, 0));
  assert.deepEqual(moveFocus(at(2, 2), "ArrowDown", 3, 3), at(2, 2));
  assert.deepEqual(moveFocus(at(2, 2), "ArrowRight", 3, 3), at(2, 2));
});

test("moveFocus: Home and End go to the first and last cell of the row", () => {
  assert.deepEqual(moveFocus(at(1, 1), "Home", 3, 5), at(1, 0));
  assert.deepEqual(moveFocus(at(1, 1), "End", 3, 5), at(1, 4));
});

test("moveFocus: Control+Home and Control+End go to the first and last cell of the grid", () => {
  assert.deepEqual(moveFocus(at(2, 3), "Control+Home", 4, 5), at(0, 0));
  assert.deepEqual(moveFocus(at(0, 0), "Control+End", 4, 5), at(3, 4));
});

test("moveFocus: PageUp and PageDown jump several rows and stop at the edge", () => {
  assert.deepEqual(moveFocus(at(0, 2), "PageDown", 20, 5), at(5, 2));
  assert.deepEqual(moveFocus(at(18, 2), "PageDown", 20, 5), at(19, 2));
  assert.deepEqual(moveFocus(at(7, 2), "PageUp", 20, 5), at(2, 2));
  assert.deepEqual(moveFocus(at(3, 2), "PageUp", 20, 5), at(0, 2));
});

test("moveFocus: another key and a foreign position change nothing or are pulled into the grid", () => {
  assert.deepEqual(moveFocus(at(1, 1), "a", 3, 3), at(1, 1));
  assert.deepEqual(moveFocus(at(1, 1), undefined, 3, 3), at(1, 1));
  assert.deepEqual(moveFocus(at(9, 9), "ArrowUp", 3, 3), at(1, 2));
  assert.deepEqual(moveFocus(at(-4, -4), "ArrowLeft", 3, 3), at(0, 0));
  assert.deepEqual(moveFocus(undefined, "ArrowDown", 3, 3), at(1, 0));
  assert.deepEqual(moveFocus({ row: "x", col: NaN }, "ArrowDown", 3, 3), at(1, 0));
});

test("moveFocus: an empty or broken grid answers the origin, never a throw", () => {
  for (const [rows, cols] of [[0, 0], [0, 3], [3, 0], [-1, 2], [undefined, undefined], [NaN, 2]]) {
    assert.deepEqual(moveFocus(at(2, 2), "ArrowDown", rows, cols), at(0, 0), `${rows}x${cols}`);
  }
});

test("moveFocus does not change the position it gets", () => {
  const position = at(1, 1);
  moveFocus(position, "ArrowDown", 3, 3);
  assert.deepEqual(position, at(1, 1));
});

test("isNavigationKey names exactly the keys moveFocus handles", () => {
  for (const key of ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown", "Control+Home", "Control+End"]) {
    assert.equal(Matrix.isNavigationKey(key), true, key);
  }
  for (const key of ["Enter", " ", "Tab", "a", "", undefined, "Shift+Home"]) assert.equal(Matrix.isNavigationKey(key), false, String(key));
});

// --- pageLabel, clampOffset ---

test("pageLabel names the visible range and the total", () => {
  assert.equal(pageLabel(0, 12, 40), "1–12 von 40");
  assert.equal(pageLabel(12, 12, 40), "13–24 von 40");
  assert.equal(pageLabel(36, 12, 40), "37–40 von 40");
  assert.equal(pageLabel(0, 12, 5), "1–5 von 5");
  assert.equal(pageLabel(0, 12, 1), "1 von 1");
});

test("pageLabel with a noun reads like the screen text", () => {
  assert.equal(pageLabel(0, 12, 40, "Zeilen"), "Zeilen 1–12 von 40");
  assert.equal(pageLabel(0, 12, 0, "Spalten"), "Keine Spalten");
  assert.equal(pageLabel(0, 12, 0), "keine");
});

test("pageLabel on a page behind the end and on odd numbers never throws", () => {
  assert.equal(pageLabel(60, 12, 40, "Zeilen"), "Keine Zeilen auf dieser Seite (von 40)");
  for (const [offset, limit, total] of [[-3, 12, 40], [0, 0, 40], [NaN, 12, 40], [0, 12, "viel"], [undefined, undefined, undefined]]) {
    assert.equal(typeof pageLabel(offset, limit, total, "Zeilen"), "string");
  }
  assert.equal(pageLabel(-3, 12, 40), "1–12 von 40");
});

test("clampOffset pulls an offset behind the end back to the last page and keeps a valid one", () => {
  assert.equal(clampOffset(0, 12, 40), 0);
  assert.equal(clampOffset(24, 12, 40), 24);
  assert.equal(clampOffset(36, 12, 40), 36);
  assert.equal(clampOffset(48, 12, 40), 36);
  assert.equal(clampOffset(12, 12, 12), 0);
  assert.equal(clampOffset(5, 12, 0), 0);
  assert.equal(clampOffset(-5, 12, 40), 0);
  assert.equal(clampOffset(undefined, undefined, undefined), 0);
});

// --- roomOptions ---

test("roomOptions flattens the space tree and names the hierarchy as a path text, not as indentation", () => {
  const tree = [{ id: "B-1", name: "Haus", type: "Building", spaces: [{ id: "F-1", name: "EG", type: "Floor", spaces: [
    { id: "R-1", name: "Küche", type: "Room", spaces: [] }, { id: "R-2", name: "Bad", type: "Room" }] }] }];
  const options = roomOptions(tree);
  assert.deepEqual(options.map((option) => [option.id, option.depth]), [["B-1", 0], ["F-1", 1], ["R-1", 2], ["R-2", 2]]);
  assert.deepEqual(options.map((option) => option.label), ["Haus", "Haus › EG", "Haus › EG › Küche", "Haus › EG › Bad"]);
  assert.ok(!options[2].label.includes(" "), "no non-breaking space indentation: the path text carries the hierarchy");
  for (const option of options) assert.equal(option.label, option.label.trim(), "no leading or trailing blanks: a browser drops them");
});

test("roomOptions keeps the space type (empty when missing) so a caller can filter rooms", () => {
  const options = roomOptions([{ id: "B-1", name: "Haus", type: "Building", spaces: [{ id: "R-1", name: "Küche", type: "Room" }, { id: "R-2", name: "Bad", type: 7 }, { id: "R-3" }] }]);
  assert.deepEqual(options.map((option) => option.type), ["Building", "Room", "", ""]);
});

test("roomOptions: a node without id is no option but still part of the path of its children", () => {
  const options = roomOptions([{ id: null, name: "Garage", spaces: [{ id: "R-9", name: "Werkstatt" }, { id: "R-8", name: " " }] }]);
  assert.deepEqual(options.map((option) => option.label), ["Garage › Werkstatt", "Garage › Unbenannter Raum"]);
});

test("roomOptions shortens a very long path to the last levels", () => {
  let node = { id: "R-0", name: "n0", spaces: [] };
  const root = node;
  for (let depth = 1; depth <= 8; depth += 1) { const child = { id: `R-${depth}`, name: `n${depth}`, spaces: [] }; node.spaces.push(child); node = child; }
  assert.equal(roomOptions([root]).pop().label, "… › n5 › n6 › n7 › n8");
});

test("roomOptions tolerates nodes without id or name and odd trees", () => {
  const tree = [{ id: null, name: "Garage", spaces: [{ id: "R-9", name: null }] }, { name: "ohne id" }, "x", null, { id: "R-3" }];
  const options = roomOptions(tree);
  assert.deepEqual(options.map((option) => option.id), ["R-9", "R-3"]);
  assert.equal(options[0].label, "Garage › Unbenannter Raum");
  assert.equal(options[1].label, "Unbenannter Raum");
  for (const broken of [undefined, null, {}, "x", 4]) assert.deepEqual(roomOptions(broken), [], String(broken));
});

test("roomOptions survives a very deep tree", () => {
  let node = { id: "R-0", name: "tief", spaces: [] };
  const root = node;
  for (let depth = 1; depth < 20000; depth += 1) { const child = { id: `R-${depth}`, name: "x", spaces: [] }; node.spaces.push(child); node = child; }
  assert.equal(roomOptions([root]).length, 20000);
});

// --- createSequence: a late answer never overwrites a newer state ---

test("createSequence: only the newest started action is current", () => {
  const sequence = Matrix.createSequence();
  const first = sequence.start();
  assert.equal(sequence.isCurrent(first), true);
  const second = sequence.start();
  assert.equal(sequence.isCurrent(first), false, "a newer action overtakes the older one");
  assert.equal(sequence.isCurrent(second), true);
});

test("createSequence: cancel (cell left, filter or page changed) makes the pending action stale", () => {
  const sequence = Matrix.createSequence();
  const pending = sequence.start();
  sequence.cancel();
  assert.equal(sequence.isCurrent(pending), false);
  assert.equal(sequence.isCurrent(sequence.start()), true, "a new action after a cancel is current again");
});

test("createSequence: a late preview answer is dropped after the user moved on", async () => {
  const sequence = Matrix.createSequence();
  const shown = [];
  const slow = new Promise((resolve) => setTimeout(() => resolve("ready"), 5));
  const open = async () => { const token = sequence.start(); const answer = await slow; if (sequence.isCurrent(token)) shown.push(answer); };
  const pending = open();
  sequence.cancel(); // the user chose a linked cell: showPanel cancels the preview
  await pending;
  assert.deepEqual(shown, []);
});

test("createSequence: independent counters do not disturb each other", () => {
  const [loads, previews] = [Matrix.createSequence(), Matrix.createSequence()];
  const load = loads.start();
  previews.start();
  assert.equal(loads.isCurrent(load), true);
});

test("pageLimitFor gives 12 and, on a narrow viewport, 6", () => {
  assert.equal(Matrix.pageLimitFor(false), 12);
  assert.equal(Matrix.pageLimitFor(true), 6);
  assert.equal(Matrix.pageLimitFor(undefined), 12);
});

// --- preview and commit ---

const cell = { rowId: ROW, colId: COL };
const plan = (extra = {}) => ({ ok: true, entries: [{ kind: "connection", ok: true, address: "1/1/1", errors: [], warnings: [],
  descriptions: ["Verknüpfe Aktor – Channel mit 1/1/1 „Küche-Licht“"], reservation_warnings: [], ...extra }], preview_token: "a".repeat(64) });
const answered = (data) => ({ ok: true, status: 200, data, error: null });

test("previewBody and commitBody fit the contract of their endpoints", () => {
  const preview = CONTRACT.endpoints["connections.preview"];
  const commit = CONTRACT.endpoints["draft.connections.add"];
  assert.deepEqual(Api.validateShape(preview.request, previewBody(cell)), []);
  const ready = previewModel(answered(plan()));
  assert.deepEqual(Api.validateShape(commit.request, commitBody(cell, ready, [])), []);
  assert.deepEqual(previewBody(cell), { entries: [{ kind: "connection", request: { sender: ROW, receiver: COL } }] });
});


test("commitBody sends the entries of the preview, its token and exactly the confirmed ids", () => {
  const ready = previewModel(answered(plan({ reservation_warnings: [{ id: "w1", message: "m1" }, { id: "w2", message: "m2" }] })));
  const body = commitBody(cell, ready, ["w2", "w1"]);
  assert.deepEqual(body.entries, previewBody(cell).entries);
  assert.equal(body.preview_token, "a".repeat(64));
  assert.deepEqual(body.confirmed_reservations, ["w2", "w1"]);
});

test("commitBody sends only ids the preview knows, never a stray one", () => {
  const ready = previewModel(answered(plan({ reservation_warnings: [{ id: "w1", message: "m1" }] })));
  assert.deepEqual(commitBody(cell, ready, ["w1", "zzz"]).confirmed_reservations, ["w1"]);
  assert.deepEqual(commitBody(cell, ready, undefined).confirmed_reservations, []);
});

test("previewModel of a good preview: address, descriptions, warnings, no reservations", () => {
  const ready = previewModel(answered(plan({ warnings: ["Datentypen unterschiedlich: 1.001 und 1.002."] })));
  assert.equal(ready.kind, "ready");
  assert.equal(ready.address, "1/1/1");
  assert.deepEqual(ready.descriptions, ["Verknüpfe Aktor – Channel mit 1/1/1 „Küche-Licht“"]);
  assert.deepEqual(ready.warnings, ["Datentypen unterschiedlich: 1.001 und 1.002."]);
  assert.deepEqual(ready.reservations, []);
  assert.equal(ready.token, "a".repeat(64));
});

test("previewModel: a preview with ok false lists the German errors and has no commit", () => {
  const blocked = previewModel(answered({ ok: false, preview_token: "b".repeat(64),
    entries: [{ kind: "connection", ok: false, errors: ["Neue Gruppenadressen werden über eine Funktion angelegt.", "Zweiter Fehler."], warnings: [] }] }));
  assert.equal(blocked.kind, "blocked");
  assert.deepEqual(blocked.errors, ["Neue Gruppenadressen werden über eine Funktion angelegt.", "Zweiter Fehler."]);
  assert.equal(canCommit(blocked, []), false);
});

test("previewModel: ok false without any error text still gives a readable text", () => {
  const blocked = previewModel(answered({ ok: false, entries: [{ ok: false }] }));
  assert.equal(blocked.kind, "blocked");
  assert.match(blocked.errors[0], /nicht möglich/);
});

test("previewModel: a failed call is an error with the normalized text", () => {
  const model = previewModel({ ok: false, status: 500, data: null, error: { status: 500, message: "Server nicht erreichbar oder Fehler (HTTP 500)", fields: [] } });
  assert.deepEqual(model, { kind: "error", message: "Server nicht erreichbar oder Fehler (HTTP 500)" });
});

test("previewModel: broken answers are errors with a text, never a throw", () => {
  for (const broken of [undefined, null, "x", 7, {}, { ok: true }, { ok: true, data: null }, { ok: true, data: {} }, { ok: true, data: { entries: [] } },
    { ok: true, data: { ok: true, entries: [null] } }, { ok: true, data: { ok: true, entries: [{ ok: true }] } },
    { ok: false, error: { message: {} } }, { ok: false, error: null }]) {
    const model = previewModel(broken);
    assert.equal(model.kind === "error" || model.kind === "blocked", true, JSON.stringify(broken));
    assert.equal(typeof (model.message ?? model.errors[0]), "string", JSON.stringify(broken));
    assert.doesNotMatch(String(model.message ?? model.errors[0]), /\[object Object\]|undefined/);
  }
});

test("previewModel: a preview without a usable token cannot be committed", () => {
  const model = previewModel(answered({ ok: true, entries: [{ ok: true, errors: [] }] }));
  assert.equal(model.kind, "error");
  assert.match(model.message, /Freigabe/);
});

test("previewModel: reservation warnings become entries with id and text; one without an id is dropped", () => {
  const ready = previewModel(answered(plan({ reservation_warnings: [{ id: "w1", message: "1/1/7 liegt im reservierten Block." }, { message: "ohne id" }, null] })));
  assert.deepEqual(ready.reservations, [{ id: "w1", message: "1/1/7 liegt im reservierten Block." }]);
});

test("canCommit: a ready preview needs every reservation confirmed", () => {
  const plain = previewModel(answered(plan()));
  assert.equal(canCommit(plain, []), true);
  const reserved = previewModel(answered(plan({ reservation_warnings: [{ id: "w1", message: "m" }, { id: "w2", message: "m" }] })));
  assert.equal(canCommit(reserved, []), false);
  assert.equal(canCommit(reserved, ["w1"]), false);
  assert.equal(canCommit(reserved, ["w1", "w2"]), true);
  assert.equal(canCommit(null, []), false);
  assert.equal(canCommit({ kind: "error", message: "x" }, []), false);
  assert.equal(canCommit(undefined, undefined), false);
});

// --- failureNotice ---

test("failureNotice: 409 and 422 reload the matrix and show the text, other errors only show it", () => {
  const stale = failureNotice({ ok: false, status: 409, error: { message: "Der Projektstand hat sich geändert. Bitte eine neue Vorschau erstellen." } });
  assert.deepEqual(stale, { text: "Der Projektstand hat sich geändert. Bitte eine neue Vorschau erstellen.", reload: true });
  assert.equal(failureNotice({ ok: false, status: 422, error: { message: "Bitte bestätigen." } }).reload, true);
  assert.equal(failureNotice({ ok: false, status: 500, error: { message: "Server nicht erreichbar oder Fehler (HTTP 500)" } }).reload, false);
  assert.equal(failureNotice({ ok: false, status: 0, error: { message: "Verbindung zum Server unterbrochen" } }).reload, false);
});

test("failureNotice never throws and never prints an object", () => {
  for (const broken of [undefined, null, {}, { ok: false }, { ok: false, status: 409 }, { ok: false, error: { message: {} } }]) {
    const notice = failureNotice(broken);
    assert.equal(typeof notice.text, "string");
    assert.ok(notice.text.length > 0);
    assert.doesNotMatch(notice.text, /\[object Object\]|undefined/);
  }
  assert.match(failureNotice({ ok: false, status: 409 }).text, /Der Projektstand hat sich geändert/);
});

// --- board layout: trades, link details and the room list of the sidebar ---

test("the trades of the answer become sidebar items, odd entries are skipped", () => {
  const model = matrixModel({ ...payload(), trades: [{ id: 1, name: "Beleuchtung" }, { id: 2 }, { id: "x", name: "Falsch" }, 5, { id: 3, name: " Heizung und Klima " }] });
  assert.deepEqual(model.trades, [{ id: 1, name: "Beleuchtung" }, { id: 2, name: "Gewerk 2" }, { id: 3, name: "Heizung und Klima" }]);
  for (const odd of [undefined, null, "x", {}, 5]) assert.deepEqual(matrixModel({ ...payload(), trades: odd }).trades, [], String(odd));
  assert.deepEqual(matrixModel(payload()).trades, []);
  assert.deepEqual(matrixModel(null).trades, []);
});

test("a linked cell carries its address and the function that owns it", () => {
  const body = { ...payload(), cells: { ...payload().cells }, links: {} };
  const key = "r1|c1";
  body.cells[key] = "linked";
  body.links[key] = { address: "1/1/12", function_id: "f1" };
  const cell = matrixModel(body).grid[0][0];
  assert.deepEqual(cell.link, { address: "1/1/12", functionId: "f1" });
  assert.equal(matrixModel(payload()).grid[0][0].link, null);
  body.links[key] = { address: "1/1/12" };
  assert.deepEqual(matrixModel(body).grid[0][0].link, { address: "1/1/12", functionId: "" });
  for (const odd of [null, 5, "x", [], { address: 5 }, {}]) { body.links[key] = odd; assert.equal(matrixModel(body).grid[0][0].link, null, JSON.stringify(odd)); }
});

test("the room list of the sidebar keeps the order and shows the last name with its depth", () => {
  const items = roomItems([{ id: "B-1", depth: 0, label: "Haus" }, { id: "F-1", depth: 1, label: "Haus › EG" }, { id: "R-1", depth: 2, label: "Haus › EG › Küche" }, { id: "R-2", depth: 2, label: "Haus › EG › Bad" }]);
  assert.deepEqual(items.map((item) => [item.id, item.name, item.depth]), [["B-1", "Haus", 0], ["F-1", "EG", 1], ["R-1", "Küche", 2], ["R-2", "Bad", 2]]);
  assert.deepEqual(roomItems(undefined), []);
  assert.deepEqual(roomItems([5, null, { depth: 1 }, { id: "x", depth: "deep", label: "" }]).map((item) => [item.id, item.name, item.depth]), [["x", "Unbenannter Raum", 0]]);
});

test("the request parameters carry the trade only when one is chosen", () => {
  assert.deepEqual(queryParams({ space: "R-1", onlyUnlinked: true, offset: 2, colOffset: 3, trade: 1 }, 12), { space: "R-1", only_unlinked: "true", offset: 2, limit: 12, col_offset: 3, trade: 1 });
  const plain = queryParams({ space: "", onlyUnlinked: false, offset: 0, colOffset: 0, trade: null }, 6);
  assert.deepEqual(plain, { space: undefined, only_unlinked: undefined, offset: 0, limit: 6, col_offset: 0, trade: undefined });
  assert.deepEqual(queryParams(undefined, 12), { space: undefined, only_unlinked: undefined, offset: 0, limit: 12, col_offset: 0, trade: undefined });
});

test("an own address asks for that address with a name, the plain request stays as it was", () => {
  const cell = { rowId: "r1", colId: "c1" };
  assert.deepEqual(previewBody(cell).entries[0].request, { sender: "r1", receiver: "c1" });
  assert.deepEqual(previewBody(cell, { address: " 1/0/20 ", name: "Taste → Kanal" }).entries[0].request, { sender: "r1", receiver: "c1", custom_address: "1/0/20", name: "Taste → Kanal" });
  assert.equal(previewBody(cell, { address: "1/0/20", name: "x".repeat(200) }).entries[0].request.name.length, 120);
  for (const odd of [null, undefined, "1/0/20", {}, { address: "  " }, { name: "x" }]) assert.deepEqual(previewBody(cell, odd).entries[0].request, { sender: "r1", receiver: "c1" }, JSON.stringify(odd));
  const body = commitBody(cell, { kind: "ready", token: "t", reservations: [{ id: "a" }] }, ["a", "zzz"], { address: "1/0/20", name: "N" });
  assert.deepEqual(body.entries[0].request, { sender: "r1", receiver: "c1", custom_address: "1/0/20", name: "N" });
  assert.deepEqual(body.confirmed_reservations, ["a"]);
});

test("a trade keeps the number of its functions when the server sends it", () => {
  const model = matrixModel({ ...payload(), trades: [{ id: 1, name: "Beleuchtung", functions: 2 }, { id: 2, name: "Beschattung", functions: 0 }, { id: 3, name: "Heizung", functions: -1 }] });
  assert.deepEqual(model.trades, [{ id: 1, name: "Beleuchtung", functions: 2 }, { id: 2, name: "Beschattung", functions: 0 }, { id: 3, name: "Heizung" }]);
});
