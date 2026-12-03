// Tests of the pure part of the function view (web/static/function-new.js). Plain `node --test`, no DOM.
import { inEnglish } from "./german.mjs"; // importing it runs the texts in German with the real catalog
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const F = require(fileURLToPath(new URL("../../src/knxplain/web/static/function-new.js", import.meta.url)));

const CATALOG = {
  templates: [{ id: "switch", name: "Licht schalten", trade: 1, allowed_trades: [1, 4], block_size: 10,
    roles: [{ id: "switch", label: "Schalten", dpt: "1.001", required: true, direction: "command" }, { id: "switch_status", label: "Schaltstatus", dpt: "1.001", required: false, direction: "status" }] }],
  trades: [{ id: 1, name: "Licht" }, { id: 4, name: "Heizung" }],
  spaces: [{ id: "B-1", name: "Haus", type: "Building", path: ["Haus"] }, { id: "R-1", name: "Küche", type: "Room", path: ["Haus", "EG", "Küche"] }],
};
const OBJECTS = [
  { id: "a/O-1", label: "Schalten (Objekt 1)", device_name: "Aktor", location: ["EG", "Küche"], dpts: ["1.001"], sends: false, receives: true },
  { id: "a/O-2", label: "Dimmen (Objekt 2)", device_name: "Aktor", location: ["EG"], dpts: ["3.007"], sends: false, receives: true },
  { id: "b/O-1", label: "Taste", device_name: "Taster", location: [], dpts: [], sends: true, receives: false },
  { id: "c/O-9", label: "Nichts", device_name: "Leer", location: [], dpts: ["1.001"], sends: false, receives: false },
];

test("the catalog gives kinds with roles, trades and only rooms", () => {
  const model = F.catalogModel(CATALOG);
  assert.equal(model.state, "ready");
  assert.deepEqual(model.rooms, [{ id: "R-1", label: "Haus › EG › Küche", path: ["Haus", "EG", "Küche"], areaId: null }]);
  assert.deepEqual(model.kinds[0].roles.map((role) => [role.id, role.required]), [["switch", true], ["switch_status", false]]);
  assert.deepEqual(F.tradesOf(model.kinds[0], model.trades).map((trade) => trade.id), [1, 4]);
});

test("an odd catalog gives a neutral state with a text and never throws", () => {
  for (const odd of [null, {}, { templates: "x" }, 5]) assert.equal(F.catalogModel(odd).state, "error");
  assert.match(F.catalogModel({ ...CATALOG, spaces: [] }).message, /Raum/);
  assert.equal(F.catalogModel({ ...CATALOG, templates: [] }).state, "empty");
});

test("the objects of one side of a role: the direction, the data point type and the search text decide", () => {
  const role = { dpt: "1.001" };
  assert.deepEqual(F.objectChoices(OBJECTS, role, "", [], 60, { direction: "receives" }).items.map((item) => item.id), ["a/O-1"]);
  assert.deepEqual(F.objectChoices(OBJECTS, role, "", [], 60, { direction: "sends" }).items.map((item) => item.id), ["b/O-1"]);
  assert.deepEqual(F.objectChoices(OBJECTS, role, "", []).items.map((item) => item.id), ["a/O-1", "b/O-1"]);
  assert.deepEqual(F.objectChoices(OBJECTS, role, "taster", [], 60, { direction: "sends" }).items.map((item) => item.id), ["b/O-1"]);
  assert.equal(F.objectChoices(OBJECTS, role, "", ["a/O-2"], 60, { direction: "receives" }).items[0].id, "a/O-2");
  assert.equal(F.objectChoices(OBJECTS, role, "", [], 1).total, 2);
  assert.match(F.objectChoices(OBJECTS, role, "", [], 60, { direction: "receives" }).items[0].hint, /Küche.*1\.001/);
});

test("the objects in the chosen room come first, after the chosen ones", () => {
  const more = [...OBJECTS, { id: "z/O-1", label: "Kanal", device_name: "Aktor 2", location: ["OG", "Bad"], dpts: ["1.001"], sends: false, receives: true }];
  const role = { dpt: "1.001" };
  const found = F.objectChoices(more, role, "", [], 60, { direction: "receives", roomPath: ["Haus", "OG", "Bad"] }).items;
  assert.deepEqual(found.map((item) => [item.id, item.inRoom]), [["z/O-1", true], ["a/O-1", false]]);
  assert.equal(F.objectChoices(more, role, "", ["a/O-1"], 60, { direction: "receives", roomPath: ["Haus", "OG", "Bad"] }).items[0].id, "a/O-1");
});

test("a command role needs a receiver, a status role a sender, and the other side is optional", () => {
  const command = F.sidesOf({ direction: "command" });
  assert.deepEqual(command.map((side) => [side.dir, side.label, side.needed]), [["receives", "Empfänger", true], ["sends", "Sender", false]]);
  const status = F.sidesOf({ direction: "status" });
  assert.deepEqual(status.map((side) => [side.dir, side.label, side.needed]), [["sends", "Sender", true], ["receives", "Empfänger", false]]);
  assert.match(status[1].hint, /^Kein Empfänger nötig – nur zum Auslesen/);  // spec Stufe 4: reading a value needs no receiver
  assert.doesNotMatch(command[1].hint, /nur zum Auslesen/);
});

test("a role without a fixed data type takes every object, its type comes from the sender", () => {
  assert.equal(F.dptFits({ dpts: ["9.004"] }, ""), true);
  assert.equal(F.dptFits({ dpts: ["1.001"] }, ""), true);
});

test("a data point type fits with or without leading zeros and by main number", () => {
  assert.equal(F.dptFits({ dpts: ["1.1"] }, "1.001"), true);
  assert.equal(F.dptFits({ dpts: ["1"] }, "1.001"), true);
  assert.equal(F.dptFits({ dpts: ["5.001"] }, "1.001"), false);
});

test("the form problem names what is missing, in order, in the words of the server rule", () => {
  const kind = F.catalogModel(CATALOG).kinds[0];
  assert.match(F.formProblem({ name: "", roomId: "R-1", bindings: {} }, kind, OBJECTS), /Namen/);
  assert.match(F.formProblem({ name: "Licht", roomId: "", bindings: {} }, kind, OBJECTS), /Raum/);
  assert.match(F.formProblem({ name: "Licht", roomId: "R-1", bindings: {} }, kind, OBJECTS), /„Schalten“ fehlt noch ein Empfänger \(der Aktor-Kanal/);
  assert.match(F.formProblem({ name: "Licht", roomId: "R-1", bindings: { switch: ["b/O-1"] } }, kind, OBJECTS), /„Schalten“ fehlt noch ein Empfänger/);
  assert.match(F.formProblem({ name: "Licht", roomId: "R-1", bindings: { switch: ["a/O-1"], switch_status: ["a/O-1"] } }, kind, OBJECTS), /„Schaltstatus“ fehlt noch ein Sender/);
  assert.equal(F.formProblem({ name: "Licht", roomId: "R-1", bindings: { switch: ["a/O-1", "b/O-1"] } }, kind, OBJECTS), "");
  assert.equal(F.formProblem({ name: "Licht", roomId: "R-1", bindings: { switch: ["a/O-1"] } }, kind), "");
  assert.match(F.formProblem({ name: "x".repeat(121), roomId: "R-1", bindings: { switch: ["a"] } }, kind, OBJECTS), /120/);
});

test("the request keeps only roles with objects, a clean name and the trade when given", () => {
  const kind = F.catalogModel(CATALOG).kinds[0];
  const body = F.requestBody({ name: "  Licht   Küche ", roomId: "R-1", trade: 1, bindings: { switch: ["a/O-1"], switch_status: [] } }, kind);
  assert.deepEqual(body, { template_id: "switch", name: "Licht Küche", room_id: "R-1", bindings: { switch: ["a/O-1"] }, trade: 1 });
  assert.equal("trade" in F.requestBody({ name: "L", roomId: "R-1", bindings: {} }, kind), false);
});

test("the commit carries the token and only the confirmations the preview asked for", () => {
  const kind = F.catalogModel(CATALOG).kinds[0];
  const preview = { kind: "ready", token: "t", reservations: [{ id: "r1", message: "m" }] };
  const body = F.commitBody({ name: "L", roomId: "R-1", bindings: { switch: ["a"] } }, kind, preview, ["r1", "other"]);
  assert.equal(body.preview_token, "t");
  assert.deepEqual(body.confirmed_reservations, ["r1"]);
  assert.equal(F.canCommit(preview, []), false);
  assert.equal(F.canCommit(preview, ["r1"]), true);
  assert.equal(F.canCommit({ kind: "blocked" }, []), false);
});

test("the preview answer is ready, blocked or an error, never a throw", () => {
  const ok = { ok: true, data: { ok: true, preview_token: "t", addresses: [{ role: "switch", label: "Schalten", address: "1/0/10", dpt: "1.001", objects: ["a"] }],
    reservation: { start: "1/0/10", end: "1/0/19", size: 10 }, reservation_warnings: [{ id: "r1" }], descriptions: ["d"], warnings: [] } };
  const ready = F.previewModel(ok);
  assert.equal(ready.kind, "ready");
  assert.deepEqual(ready.rows, [{ label: "Schalten", address: "1/0/10", dpt: "1.001", count: 1 }]);
  assert.match(ready.block, /1\/0\/10 bis 1\/0\/19 \(10 Adressen\)/);
  assert.equal(ready.reservations[0].id, "r1");
  assert.equal(F.previewModel({ ok: true, data: { ok: false, errors: ["Kein Platz"] } }).kind, "blocked");
  assert.equal(F.previewModel({ ok: true, data: { ok: true } }).kind, "error");
  assert.equal(F.previewModel({ ok: false, error: { message: "Nein" } }).message, "Nein");
  for (const odd of [null, 3, {}, { ok: true }]) assert.equal(F.previewModel(odd).kind, "error");
});

test("the failure text uses the server text, and 409 and 422 ask for a new preview", () => {
  assert.equal(F.failureText({ error: { message: "Text" } }), "Text");
  assert.match(F.failureText({ status: 409 }), /neue Vorschau/);
  assert.match(F.failureText(null), /fehlgeschlagen/);
});

const UNIT = { id: "u1", name: "Deckenlicht", template_id: "switch", room_id: "R-1", planned: false,
  roles: { switch: { address: "1/0/10", dpt: "1.001", objects: ["a", "b"] }, other: { address: "1/0/11", dpt: "1.001", objects: [] } } };

test("the edit model names kind, room and the roles of the function that exist", () => {
  const model = F.editModel(UNIT, F.catalogModel(CATALOG));
  assert.equal(model.kindName, "Licht schalten");
  assert.equal(model.room, "Haus › EG › Küche");
  assert.deepEqual(model.roles.map((role) => [role.id, role.label, role.address, role.objects]), [["switch", "Schalten", "1/0/10", 2]]);
  assert.equal(F.editModel(null, null), null);
  assert.equal(F.editModel({ id: "x" }, null).roles.length, 0);
});

test("the edit body carries the name and only the addresses and data point types that changed", () => {
  const model = F.editModel(UNIT, F.catalogModel(CATALOG));
  const form = F.editForm(model);
  assert.deepEqual(F.editBody(form, model), { name: "Deckenlicht" });
  form.name = "  Neu  ";
  form.roles.switch.address = "1/0/12";
  form.roles.switch.dpt = "1.001";
  assert.deepEqual(F.editBody(form, model), { name: "Neu", addresses: { switch: "1/0/12" } });
});

test("the edit problem asks for a name and for a change", () => {
  const model = F.editModel(UNIT, F.catalogModel(CATALOG));
  const form = F.editForm(model);
  assert.match(F.editProblem(form, model), /nichts zu ändern/);
  assert.match(F.editProblem({ ...form, name: " " }, model), /Namen/);
  assert.equal(F.editProblem({ ...form, name: "Neu" }, model), "");
  form.roles.switch.address = "1/0/12";
  assert.equal(F.editProblem(form, model), "");
});

test("the edit commit keeps only asked confirmations", () => {
  const model = F.editModel(UNIT, F.catalogModel(CATALOG));
  const body = F.editCommitBody({ ...F.editForm(model), name: "N" }, model, { kind: "ready", token: "t", reservations: [{ id: "r1" }] }, ["r1", "x"]);
  assert.deepEqual([body.name, body.preview_token, body.confirmed_reservations], ["N", "t", ["r1"]]);
});

test("the plan of a planned function is found by the function id", () => {
  const drafts = [{ id: "p1", kind: "function", function: { id: "u1" } }, { id: "p2" }];
  assert.equal(F.planIdOf(drafts, "u1"), "p1");
  assert.equal(F.planIdOf(drafts, "u9"), "");
  assert.equal(F.planIdOf(null, "u1"), "");
});

test("the removal text tells whether the project changes at once", () => {
  const model = F.editModel(UNIT, F.catalogModel(CATALOG));
  assert.match(F.removalText(model), /sofort aus dem Projekt/);
  assert.match(F.removalText({ ...model, planned: true }), /Änderungsliste/);
});

test("the starting Gewerk is the kind's own, or the first the project has when that one is gone", () => {
  const model = F.catalogModel(CATALOG);
  const kind = model.kinds[0];
  assert.equal(F.defaultTrade(kind, model.trades), 1);
  assert.equal(F.defaultTrade(kind, [{ id: 4, name: "Steckdosen" }, { id: 20, name: "Garten" }]), 4);
  assert.equal(F.defaultTrade(kind, []), null);
  assert.equal(F.defaultTrade(null, model.trades), null);
});

test("a function without objects is marked unbound in the edit model", () => {
  const unbound = { id: "u2", name: "Importiert", room_id: "R-1", template_id: "switch", roles: { switch: { address: "1/0/20", objects: [] } } };
  assert.equal(F.editModel(unbound, F.catalogModel(CATALOG)).unbound, true);
  assert.equal(F.editModel(UNIT, F.catalogModel(CATALOG)).unbound, false);
  assert.equal(F.editModel({ id: "u3", name: "Ohne Rollen" }, F.catalogModel(CATALOG)).unbound, false);
});

// --- D3: objects and room of a function ---

const AREA_CATALOG = { ...CATALOG, spaces: [...CATALOG.spaces.map((space) => (space.id === "R-1" ? { ...space, area_id: "F-1" } : space)),
  { id: "R-2", name: "Bad", type: "Room", path: ["Haus", "EG", "Bad"], area_id: "F-1" }, { id: "R-3", name: "Büro", type: "Room", path: ["Haus", "OG", "Büro"], area_id: "F-2" }] };
const AREA_UNIT = { ...UNIT, area_id: "F-1", scope: "area", roles: { switch: { address: "1/0/10", dpt: "1.001", objects: ["a/O-1", "b/O-1"] } } };
const editOf = (unit = AREA_UNIT) => F.editModel(unit, F.catalogModel(AREA_CATALOG));

test("the edit model offers every role of the kind with its objects, and room, area and scope", () => {
  const model = editOf();
  assert.deepEqual([model.roomId, model.areaId, model.scope], ["R-1", "F-1", "area"]);
  assert.deepEqual(model.pickRoles.map((role) => [role.id, role.required, role.objectIds]), [["switch", true, ["a/O-1", "b/O-1"]], ["switch_status", false, []]]);
  assert.deepEqual(model.roles.map((role) => role.id), ["switch"]);
});

test("an unchanged form sends neither room nor bindings, a changed role is sent whole", () => {
  const model = editOf();
  const form = F.editForm(model);
  assert.deepEqual(F.editBody(form, model), { name: "Deckenlicht" });
  form.bindings.switch = ["b/O-1", "a/O-1"];  // the same objects in another order
  assert.deepEqual(F.editBody(form, model), { name: "Deckenlicht" });
  form.bindings.switch_status = ["b/O-1"];
  form.roomId = "R-2";
  assert.deepEqual(F.editBody(form, model), { name: "Deckenlicht", room_id: "R-2", bindings: { switch_status: ["b/O-1"] } });
});

test("the edit problem covers room and objects and a required role without objects", () => {
  const model = editOf();
  const form = F.editForm(model);
  assert.match(F.editProblem(form, model), /nichts zu ändern/);
  assert.equal(F.editProblem({ ...form, roomId: "R-2" }, model), "");
  assert.equal(F.editProblem({ ...form, bindings: { ...form.bindings, switch: [] } }, model), "Bitte Kommunikationsobjekte für „Schalten“ auswählen.");
});

test("the room choice marks rooms of another address area, a central function has none", () => {
  const model = editOf();
  assert.deepEqual(F.roomOptions(F.catalogModel(AREA_CATALOG), model).map((room) => [room.id, room.otherArea]), [["R-1", false], ["R-2", false], ["R-3", true]]);
  assert.deepEqual(F.roomOptions(F.catalogModel(AREA_CATALOG), editOf({ ...AREA_UNIT, scope: "central", room_id: null })), []);
  assert.deepEqual(F.roomOptions(null, model), []);
});

const MOVE_ANSWER = { ok: true, data: { ok: true, preview_token: "t", addresses: [], reservation_warnings: [],
  address_move: { from_area: "EG", to_area: "OG", roles: [{ role: "switch", label: "Schalten", old: "1/0/10", new: "1/1/10" }], devices: [{ id: "a", name: "Aktor" }] } } };

test("an area move needs its own confirmation before the commit", () => {
  const preview = F.previewModel(MOVE_ANSWER);
  assert.deepEqual(preview.addressMove, { fromArea: "EG", toArea: "OG", roles: [{ label: "Schalten", old: "1/0/10", new: "1/1/10" }], devices: ["Aktor"] });
  assert.equal(F.canCommit(preview, []), false);
  assert.equal(F.canCommit(preview, [], true), true);
  assert.equal(F.previewModel({ ok: true, data: { ...MOVE_ANSWER.data, address_move: undefined } }).addressMove, null);
  const model = editOf();
  const form = { ...F.editForm(model), roomId: "R-3" };
  assert.equal(F.editCommitBody(form, model, preview, [], true).confirmed_address_move, true);
  assert.equal("confirmed_address_move" in F.editCommitBody(form, model, preview, [], false), false);
  assert.equal("confirmed_address_move" in F.editCommitBody(form, model, { kind: "ready", token: "t", reservations: [] }, [], true), false);
});

test("an adopted function edits only name and room: no object picker, no other area, its own removal text", () => {
  const model = editOf({ ...AREA_UNIT, area_id: null, origin: "adopted", roles: { switch: { address: "1/1/1", dpt: "1.001", objects: ["a/O-1"], custom_address: true } } });
  assert.equal(model.adopted, true);
  assert.deepEqual(model.pickRoles, []);
  assert.deepEqual(model.roles.map((role) => role.address), ["1/1/1"]);
  assert.ok(F.roomOptions(F.catalogModel(AREA_CATALOG), model).every((room) => room.otherArea === false));
  assert.match(F.removalText(model), /Gruppenadressen und Verknüpfungen bleiben/);
  assert.deepEqual(F.editBody({ ...F.editForm(model), name: "Neu" }, model), { name: "Neu" });
  assert.equal(editOf().adopted, false);
});

test("in English the form problems, the sides of a role and the removal text are the ones of the code", () => {
  inEnglish(() => {
    const kind = F.catalogModel(CATALOG).kinds[0];
    assert.equal(F.formProblem({ name: "", roomId: "R-1", bindings: {} }, kind, OBJECTS), "Please enter a name.");
    assert.equal(F.formProblem({ name: "Licht", roomId: "", bindings: {} }, kind, OBJECTS), "Please choose a room.");
    assert.equal(F.formProblem({ name: "Licht", roomId: "R-1", bindings: {} }, kind, OBJECTS), "“Schalten” still needs a receiver (the actuator channel that switches).");
    assert.deepEqual(F.sidesOf({ direction: "command" }).map((side) => side.label), ["Receiver", "Sender"]);
    assert.equal(F.removalText({ name: "Licht", adopted: false, planned: true }), "“Licht” is taken out of the change list. It was not in the project yet.");
    const ok = { ok: true, data: { ok: true, preview_token: "t", addresses: [], reservation: { start: "1/0/10", end: "1/0/19", size: 1 } } };
    assert.equal(F.previewModel(ok).block, "Reserved block: 1/0/10 to 1/0/19 (1 address).");
  });
});
