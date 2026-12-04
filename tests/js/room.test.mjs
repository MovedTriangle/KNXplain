// Tests of the pure part of the room view (web/static/room.js). Plain `node --test`, no DOM.
// The texts are English in the code; these tests run in German with the real catalog (as /i18n.js serves it), one test in English.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { inEnglish } from "./german.mjs";

const require = createRequire(import.meta.url);
const Room = require(fileURLToPath(new URL("../../src/knxplain/web/static/room.js", import.meta.url)));

const PROJECT = { info: { name: "Haus" }, editable: true, tree: [{ id: "B-1", name: "Haus", type: "Building", devices: [], spaces: [
  { id: "F-1", name: "EG", type: "Floor", devices: [], spaces: [
    { id: "R-1", name: "Küche", type: "Room", devices: ["a1"], spaces: [] },
    { id: "R-2", name: "Bad", type: "Room", devices: [], spaces: [] }] }] }] };
const DEVICES = [{ id: "a1", name: "Aktor", address: "1.1.1", space_id: "R-1" }, { id: "t1", name: "Taster", address: "1.1.2", space_id: "R-1" },
  { id: "x1", name: "Loses Gerät", address: "1.1.9", space_id: null }];
const FUNCTIONS = [{ id: "f1", name: "Deckenlicht", room_id: "R-1", origin: "adopted", planned: false },
  { id: "f2", name: "Spiegel", room_id: "R-2", planned: true }];
const ADOPTION = { digest: "d".repeat(64), proposals: [
  { key: "k1", name: "Licht schalten Küche", room_id: "R-1", roles: { switch: { address: "1/1/1" }, switch_status: { address: "1/5/1" } } },
  { key: "k2", name: "Licht schalten Aktor Channel B", room_id: null, roles: { switch: { address: "1/1/2" } } }],
  existing_links: [{ address: "6/2/0", space_id: "R-1", participants: ["t1"] }, { address: "9/9/9", space_id: null, participants: ["x1"] }] };
const PLANS = [{ id: "p1", kind: "function", function: { name: "Spiegel", room_id: "R-2" } }, { id: "p2", address: "1/1/1" }];
const CONFIGURATIONS = [{ device: "a1", edits: 2, saved_at: null }, { device: "x1", edits: 0, saved_at: null }];
const DATA = { project: PROJECT, functions: FUNCTIONS, devices: DEVICES, adoption: ADOPTION, plans: PLANS, configurations: CONFIGURATIONS };

test("in English the texts are the ones of the code", () => {
  inEnglish(() => {
    const model = Room.roomModel("R-1", DATA);
    assert.equal(model.state, "ready");
    assert.equal(Room.failureText({ status: 409 }), "The project is read-only or a job is running.");
    assert.equal(Room.adoptProblem([{ key: "k1", name: " ", picked: true }]), "Each selected proposal needs a name.");
  });
});

test("room tree marks rooms with proposals", () => {
  const rows = Room.roomTree(PROJECT, DEVICES, FUNCTIONS, ADOPTION);
  assert.deepEqual(rows.map((row) => [row.id, row.depth, row.deviceCount, row.functionCount, row.proposalCount]),
    [["B-1", 0, 0, 0, 0], ["F-1", 1, 0, 0, 0], ["R-1", 2, 2, 1, 1], ["R-2", 2, 0, 1, 0], ["", 0, 1, 0, 1]]);
  assert.equal(rows.at(-1).name, "Ohne Raum");
});

test("room model lists functions, proposals and devices of one room only", () => {
  const model = Room.roomModel("R-1", DATA);
  assert.equal(model.state, "ready");
  assert.equal(model.title, "Haus › EG › Küche");
  assert.deepEqual(model.functions, [{ id: "f1", name: "Deckenlicht", href: "#functions/f1", origin: "adopted", pending: false }]);
  assert.deepEqual(model.proposals, [{ key: "k1", name: "Licht schalten Küche", roomId: "R-1", roles: [{ role: "switch", address: "1/1/1" }, { role: "switch_status", address: "1/5/1" }] }]);
  assert.deepEqual(model.devices.map((d) => [d.id, d.href, d.changed]), [["a1", "#parameters/a1", true], ["t1", "#parameters/t1", false]]);
  assert.deepEqual(model.existingLinks, [{ address: "6/2/0", devices: ["Taster"] }]);
  assert.deepEqual(model.changes, { plans: 0, parameters: 2 });
  assert.equal(model.newFunctionHref, "#functions/new/R-1");
  assert.deepEqual(Room.roomModel("R-2", DATA).changes, { plans: 1, parameters: 0 });
  assert.equal(Room.roomModel("F-1", DATA).state, "empty");
  assert.equal(Room.roomModel("R-404", DATA).state, "error");
});

test("devices without room show under Ohne Raum", () => {
  const model = Room.roomModel("", DATA);
  assert.equal(model.state, "ready");
  assert.equal(model.title, "Ohne Raum");
  assert.deepEqual(model.devices.map((d) => d.id), ["x1"]);
  assert.deepEqual(model.proposals.map((p) => p.key), ["k2"]);
  assert.deepEqual(model.existingLinks.map((link) => link.address), ["9/9/9"]);
  assert.equal(model.newFunctionHref, "#functions/new");
  const moved = Room.roomModel("", { ...DATA, devices: [{ id: "z", name: "Irgendwo", space_id: "R-gone" }] });
  assert.deepEqual(moved.devices.map((d) => d.id), ["z"]);
});

// Each odd answer with the digest that adoptBody keeps: only a string survives as the digest.
const ODD_ANSWERS = [[null, ""], [[], ""], [{}, ""], [5, ""], ["x", "x"]];

for (const [odd, digest] of ODD_ANSWERS) {
  const label = JSON.stringify(odd);
  test(`odd answer ${label}: roomTree gives no rows`, () => {
    assert.deepEqual(Room.roomTree(odd, odd, odd, odd), []);
  });
  test(`odd answer ${label}: roomModel is an error`, () => {
    assert.equal(Room.roomModel(odd, odd).state, "error");
  });
  test(`odd answer ${label}: a room with odd lists is empty`, () => {
    assert.equal(Room.roomModel("R-1", { project: PROJECT, functions: odd, devices: odd, adoption: odd, plans: odd, configurations: odd }).state, "empty");
  });
  test(`odd answer ${label}: odd list entries do not change the room tree`, () => {
    assert.equal(Room.roomTree(PROJECT, [odd], [odd], { proposals: [odd] }).length, 5);
  });
  test(`odd answer ${label}: adoptBody keeps no accepted entry`, () => {
    assert.deepEqual(Room.adoptBody(odd, odd), { digest, accepted: [] });
  });
  test(`odd answer ${label}: adoptProblem still answers with a text`, () => {
    assert.equal(typeof Room.adoptProblem(odd), "string");
  });
  test(`odd answer ${label}: failureText falls back to the generic text`, () => {
    assert.equal(Room.failureText(odd), "Die Anfrage ist fehlgeschlagen.");
  });
}

test("adoptBody keeps only picked keys", () => {
  const body = Room.adoptBody("d".repeat(64), [{ key: "k1", name: "  Deckenlicht   Küche ", roomId: "R-1", picked: true },
    { key: "k2", name: "Nicht", roomId: null, picked: false }, { key: "k3", name: "Ohne Raum", roomId: "", picked: true }]);
  assert.deepEqual(body, { digest: "d".repeat(64), accepted: [{ key: "k1", name: "Deckenlicht Küche", room_id: "R-1" }, { key: "k3", name: "Ohne Raum", room_id: null }] });
  assert.equal(Room.adoptProblem([{ key: "k1", name: "x", picked: false }]), "Bitte mindestens einen Vorschlag auswählen.");
  assert.equal(Room.adoptProblem([{ key: "k1", name: " ", picked: true }]), "Jeder ausgewählte Vorschlag braucht einen Namen.");
  assert.equal(Room.adoptProblem([{ key: "k1", name: "Licht", picked: true }]), "");
});

test("a proposal moves only into rooms, a device into every space", () => {
  assert.deepEqual(Room.placeOptions(PROJECT, true), [{ id: "R-1", label: "Haus › EG › Küche" }, { id: "R-2", label: "Haus › EG › Bad" }]);
  assert.deepEqual(Room.placeOptions(PROJECT, false).map((option) => option.id), ["B-1", "F-1", "R-1", "R-2"]);
  assert.deepEqual(Room.moveBody("R-2"), { space_id: "R-2" });
  assert.deepEqual(Room.moveBody(""), { space_id: null });
  for (const odd of [null, {}, 5, "x"]) assert.deepEqual(Room.placeOptions(odd, true), []);
  assert.equal(Room.failureText({ ok: false, status: 409, error: { message: "" } }), "Das Projekt ist schreibgeschützt oder ein Auftrag läuft.");
});

test("a closed floor hides its rooms and counts their proposals", () => {
  const rows = Room.roomTree(PROJECT, DEVICES, FUNCTIONS, ADOPTION);
  assert.deepEqual(rows.map((row) => [row.id, row.hasChildren, row.ancestors]),
    [["B-1", true, []], ["F-1", true, ["B-1"]], ["R-1", false, ["B-1", "F-1"]], ["R-2", false, ["B-1", "F-1"]], ["", false, []]]);
  const open = Room.visibleRows(rows, new Set());
  assert.deepEqual(open.map((row) => [row.id, row.expanded]), [["B-1", true], ["F-1", true], ["R-1", null], ["R-2", null], ["", null]]);
  const closed = Room.visibleRows(rows, new Set(["F-1"]));
  assert.deepEqual(closed.map((row) => [row.id, row.expanded, row.hiddenProposals]), [["B-1", true, 0], ["F-1", false, 1], ["", null, 0]]);
  assert.deepEqual(Room.visibleRows(rows, new Set(["B-1"])).map((row) => row.id), ["B-1", ""]);
});

test("the first visit closes the floors and starts at the building, later visits start at the last room", () => {
  const rows = Room.roomTree(PROJECT, DEVICES, FUNCTIONS, ADOPTION);
  assert.deepEqual([...Room.firstCollapsed(rows)], ["F-1"]);
  assert.equal(Room.startSpace(rows, null), "B-1");
  assert.equal(Room.startSpace(rows, "R-2"), "R-2");
  assert.equal(Room.startSpace(rows, ""), "");
  assert.equal(Room.startSpace(rows, "gone"), "B-1");
  for (const odd of [null, {}, 5, "x"]) {
    assert.deepEqual([...Room.firstCollapsed(odd)], []);
    assert.equal(Room.startSpace(odd, odd), "");
  }
});

test("the chosen room opens the floors above it", () => {
  const rows = Room.roomTree(PROJECT, DEVICES, FUNCTIONS, ADOPTION);
  assert.deepEqual([...Room.openTo(new Set(["B-1", "F-1", "X"]), rows, "R-1")], ["X"]);
  assert.deepEqual([...Room.openTo(new Set(["F-1"]), rows, "")], ["F-1"]);
  for (const odd of [null, {}, 5, "x"]) {
    assert.deepEqual(Room.visibleRows(odd, odd), []);
    assert.deepEqual([...Room.openTo(odd, odd, odd)], []);
  }
});
