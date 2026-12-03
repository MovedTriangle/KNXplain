// Tests of the pure functions in web/static/templates.js (templatesModel, catalogModel, functionRows, roomOptions, roomChoices,
// selectionLimit, previewSummary, applyBody, duplicateBody, updateBody, failureNotice, ...).
// Plain `node --test`, no DOM: the lists, the room checklist and the preview panels are checked in the browser (Task 6).
import { inEnglish } from "./german.mjs"; // importing it runs the texts in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Templates = require(fileURLToPath(new URL("templates.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const { templatesModel, catalogModel, functionRows, roomOptions, roomChoices, filterRooms, selectionLimit, previewBody, previewSummary,
  applyBody, duplicateBody, canApply, updateBody, createBody, failureNotice, deviationCounts, otherRooms, unitInfo, roleFinder, MAX_PLANS } = Templates;

const ENDPOINTS = CONTRACT.endpoints;
const HEX = "3c1f0e9d8b7a46c5a4b3c2d1e0f9a8b7";
const fn = (id, extra = {}) => ({ id, name: `Funktion ${id}`, template_id: "switch", template_name: "Licht schalten", ...extra });
const template = (extra = {}) => ({ id: HEX, name: "Standardraum", version: 3, functions: [fn("f1"), fn("f2", { template_id: "dimming", template_name: undefined, trade: 1, dpts: { switch: "1.001" } })],
  applications: 2, rooms: ["R-1", "R-2"], applied: [
    { function_id: "u1", function: "Funktion f1", room_id: "R-1", room: "Küche", overrides: [] },
    { function_id: "u2", function: "Funktion f2", room_id: "R-1", room: "Küche", overrides: ["name", "dpts"] },
    { function_id: "u3", function: "Funktion f1", room_id: "R-2", room: "Bad", overrides: ["room"] }], ...extra });
const CATALOG = {
  templates: [{ id: "switch", name: "Licht schalten", roles: [{ id: "switch", label: "Schalten" }, { id: "switch_status", label: "Schaltstatus" }], allowed_trades: [1, 4], trade: 1 },
    { id: "dimming", name: "Licht dimmen", roles: [{ id: "switch", label: "Ein/Aus" }], allowed_trades: [1], trade: 1 }],
  trades: [{ id: 1, name: "Beleuchtung" }, { id: 4, name: "Steckdosen" }],
  functions: [{ id: "u1", name: "Deckenlicht", room_id: "R-1", template_id: "switch" }, { id: "u9", name: "Ohne Raum" }],
};
const TREE = [{ id: "B-1", name: "Haus", type: "Building", spaces: [{ id: "F-1", name: "EG", type: "Floor", spaces: [
  { id: "R-1", name: "Küche", type: "Room", spaces: [] }, { id: "R-2", name: "Bad", type: "Room" }, { id: "C-1", name: "Flur", type: "Corridor" },
  { id: "S-1", name: "Treppe", type: "Stairway" }, { id: "X-1", name: "Garage", type: "Outdoor" }] }] }];

const plan = (extra = {}) => ({ action: "add", room_id: "R-1", room: "Küche", function: "Funktion f1", function_id: "u9", addresses: ["1/0/10"],
  bindings: { switch: ["O-1", "O-2"] }, ok: true, errors: [], warnings: [], ...extra });
const preview = (extra = {}) => ({ ok: true, functions: 1, removals: 0, addresses: 1, conflicts: [], preview_token: "a".repeat(64), notes: ["Hinweis eins"],
  bindings: { "R-1": { f1: { switch: ["O-1", "O-2"] } } }, suggested_bindings: {}, objects: { "O-1": { name: "Channel – Switch (Objekt 1)", device: "Aktor" }, "O-2": { name: "Taste", device: "Taster" } },
  plans: [plan()], ...extra });

test("the contract examples fit their shapes and become ready models", () => {
  assert.deepEqual(Api.validateShape(ENDPOINTS["room-templates.list"].response, ENDPOINTS["room-templates.list"].example), []);
  assert.deepEqual(Api.validateShape(ENDPOINTS["functions.catalog"].response, ENDPOINTS["functions.catalog"].example), []);
  assert.equal(templatesModel(ENDPOINTS["room-templates.list"].example).state, "ready");
  assert.equal(catalogModel(ENDPOINTS["functions.catalog"].example).state, "ready");
  assert.equal(previewSummary(ENDPOINTS["room-templates.preview"].example).state, "ready");
  assert.equal(previewSummary(ENDPOINTS["functions.duplicate.preview"].example).state, "ready");
});

// --- templatesModel ---

test("templatesModel: name, function count, applied rooms and the selected template are readable text", () => {
  const model = templatesModel([template()]);
  assert.equal(model.state, "ready");
  const [first] = model.templates;
  assert.equal(first.name, "Standardraum");
  assert.equal(first.version, 3);
  assert.equal(first.functionCount, 2);
  assert.equal(first.functionText, "2 Funktionen");
  assert.equal(first.applicationText, "in 2 Räumen angewandt");
  assert.deepEqual(first.functions[1], { id: "f2", name: "Funktion f2", templateId: "dimming", templateName: "", trade: 1, dpts: [{ role: "switch", dpt: "1.001" }] });
  assert.deepEqual(first.applied[1].overrides, ["name", "dpts"]);
  assert.equal(first.applied[1].overrideText, "Abweichung: Name, Datentypen");
});

test("templatesModel: singular texts and a template that is not applied", () => {
  const [one] = templatesModel([template({ functions: [fn("f1")], applications: 0, rooms: [], applied: [] })]).templates;
  assert.equal(one.functionText, "1 Funktion");
  assert.equal(one.applicationText, "noch auf keinen Raum angewandt");
  assert.equal(templatesModel([template({ applications: 1, rooms: ["R-1"] })]).templates[0].applicationText, "in 1 Raum angewandt");
});

test("templatesModel: an empty list is the empty state with the text of the wireframe", () => {
  const model = templatesModel([]);
  assert.equal(model.state, "empty");
  assert.equal(model.message, "Noch keine Raumvorlage");
  assert.deepEqual(model.templates, []);
});

test("templatesModel: broken or odd payloads never throw and name the problem", () => {
  for (const broken of [undefined, null, {}, "x", 4, true]) {
    const model = templatesModel(broken);
    assert.equal(model.state, "error", String(broken));
    assert.ok(model.message.length > 10);
    assert.deepEqual(model.templates, []);
  }
  assert.equal(templatesModel([null, 4, "x", { name: "ohne id" }]).state, "error");
});

test("templatesModel: missing optional fields get defaults and an unnamed template gets a name", () => {
  const [bare] = templatesModel([{ id: "t1", functions: [{ id: "f1" }, null, { name: "ohne id" }] }]).templates;
  assert.equal(bare.name, "Unbenannte Vorlage");
  assert.equal(bare.version, 1);
  assert.deepEqual(bare.rooms, []);
  assert.deepEqual(bare.applied, []);
  assert.equal(bare.applications, 0);
  assert.deepEqual(bare.functions, [{ id: "f1", name: "Unbenannte Funktion", templateId: "", templateName: "", trade: null, dpts: [] }]);
});

test("templatesModel: an unknown deviation field is shown neutrally with its text", () => {
  const [odd] = templatesModel([template({ applied: [{ function_id: "u1", function: "A", room_id: "R-1", room: "Küche", overrides: ["kaffee", "name", 7] }] })]).templates;
  assert.equal(odd.applied[0].overrideText, "Abweichung: Name, „kaffee“ (unbekannt)");
});

test("deviationCounts counts the applied functions with a deviation per room", () => {
  const [model] = templatesModel([template()]).templates;
  assert.deepEqual(deviationCounts(model), { "R-1": 1, "R-2": 1 });
  assert.deepEqual(deviationCounts(null), {});
  assert.deepEqual(deviationCounts({ applied: "x" }), {});
});

// --- catalogModel, functionRows ---

test("catalogModel reads kinds, trades and units and ignores broken entries", () => {
  const model = catalogModel(CATALOG);
  assert.equal(model.state, "ready");
  assert.deepEqual(model.kinds.map((kind) => [kind.id, kind.name]), [["switch", "Licht schalten"], ["dimming", "Licht dimmen"]]);
  assert.deepEqual(model.kinds[0].roles, [{ id: "switch", label: "Schalten" }, { id: "switch_status", label: "Schaltstatus" }]);
  assert.deepEqual(model.trades, [{ id: 1, name: "Beleuchtung" }, { id: 4, name: "Steckdosen" }]);
  assert.deepEqual(model.units[1], { id: "u9", name: "Ohne Raum", roomId: "", templateId: "" });
  assert.equal(catalogModel({ templates: [null, { name: "x" }, { id: "a" }], trades: "x", functions: 5 }).kinds.length, 1);
});

test("catalogModel: no payload is an error, no kind is an empty state, never a throw", () => {
  for (const broken of [undefined, null, [], "x", 4]) assert.equal(catalogModel(broken).state, "error", String(broken));
  const model = catalogModel({ templates: [] });
  assert.equal(model.state, "empty");
  assert.match(model.message, /Funktionsart/);
});

test("functionRows: the readable kind from the catalog, else the template name of the list, else the template id", () => {
  const [model] = templatesModel([template({ functions: [fn("a"), fn("b", { template_name: undefined, template_id: "unbekannt" }), fn("c", { template_name: "Aus Liste", template_id: "fremd" })] })]).templates;
  const rows = functionRows(model, catalogModel(CATALOG));
  assert.deepEqual(rows.map((row) => row.kind), ["Licht schalten", "unbekannt", "Aus Liste"]);
  assert.equal(functionRows(model, null)[0].kind, "Licht schalten", "the list brings the readable name itself");
  assert.equal(functionRows(model, null)[1].kind, "unbekannt");
  assert.equal(functionRows(model, null)[2].kind, "Aus Liste");
});

test("functionRows: trade and data types as far as the answer gives them", () => {
  const [model] = templatesModel([template()]).templates;
  const rows = functionRows(model, catalogModel(CATALOG));
  assert.equal(rows[0].trade, "Standard-Gewerk der Funktionsart");
  assert.equal(rows[0].dpts, "Standard-Datentypen");
  assert.equal(rows[1].trade, "Beleuchtung");
  assert.equal(rows[1].dpts, "Ein/Aus: 1.001");
  assert.equal(functionRows(model, null)[1].trade, "Gewerk 1");
  assert.equal(functionRows(model, null)[1].dpts, "switch: 1.001");
  assert.deepEqual(functionRows(null, null), []);
  assert.deepEqual(functionRows({ functions: "x" }, undefined), []);
});

// --- rooms ---

test("roomOptions lists only rooms, corridors and stairways with the path as text", () => {
  const options = roomOptions(TREE);
  assert.deepEqual(options.map((option) => option.id), ["R-1", "R-2", "C-1", "S-1"]);
  assert.deepEqual(options.map((option) => option.label), ["Haus › EG › Küche", "Haus › EG › Bad", "Haus › EG › Flur", "Haus › EG › Treppe"]);
  assert.ok(options.every((option) => !option.label.includes(" ")), "no non-breaking space indentation: the path text carries the hierarchy");
});

test("roomOptions tolerates a tree without ids, names and types", () => {
  const tree = [{ id: null, name: "Garage", type: "Building", spaces: [{ id: "R-9", name: null, type: "Room" }, { name: "ohne id", type: "Room" }, { id: "R-8", type: "Floor" }] },
    "x", null, { id: "R-3", type: "Room" }, { id: "R-4", name: "Raum ohne Typ" }];
  const options = roomOptions(tree);
  assert.deepEqual(options.map((option) => option.id), ["R-9", "R-3"]);
  assert.equal(options[0].label, "Garage › Unbenannter Raum");
  for (const broken of [undefined, null, {}, "x", 4]) assert.deepEqual(roomOptions(broken), [], String(broken));
});

test("filterRooms matches the label without case and keeps the order; an empty filter keeps all", () => {
  const options = roomOptions(TREE);
  assert.deepEqual(filterRooms(options, " KÜ ").map((option) => option.id), ["R-1"]);
  assert.deepEqual(filterRooms(options, "eg").length, 4);
  assert.deepEqual(filterRooms(options, "").length, 4);
  assert.deepEqual(filterRooms(options, undefined).length, 4);
  assert.deepEqual(filterRooms(options, "nichts"), []);
  assert.deepEqual(filterRooms(null, "x"), []);
});

test("roomChoices adds what a room already has from the template and applies the filter", () => {
  const [model] = templatesModel([template()]).templates;
  const choices = roomChoices(roomOptions(TREE), model, "");
  assert.equal(choices[0].hint, "bereits angewandt: 2 Funktionen, 1 mit Abweichung");
  assert.equal(choices[1].hint, "bereits angewandt: 1 Funktion, 1 mit Abweichung");
  assert.equal(choices[2].hint, "");
  assert.deepEqual(roomChoices(roomOptions(TREE), model, "bad").map((choice) => choice.id), ["R-2"]);
  assert.deepEqual(roomChoices(roomOptions(TREE), null, "").map((choice) => choice.hint), ["", "", "", ""]);
});

test("otherRooms leaves out the own room of a function, unitInfo reads it from the catalog", () => {
  const options = roomOptions(TREE);
  assert.deepEqual(otherRooms(options, "R-1").map((option) => option.id), ["R-2", "C-1", "S-1"]);
  assert.equal(otherRooms(options, "").length, 4);
  assert.equal(otherRooms(options, undefined).length, 4);
  assert.deepEqual(unitInfo(catalogModel(CATALOG), "u1"), { id: "u1", name: "Deckenlicht", roomId: "R-1", templateId: "switch" });
  assert.equal(unitInfo(catalogModel(CATALOG), "fehlt"), null);
  assert.equal(unitInfo(null, "u1"), null);
});

// --- limit ---

const room = (n) => `R-${n}`;
const appliedIn = (rooms, functionId) => rooms.map((id) => ({ function_id: `u-${functionId}-${id}`, function: functionId, room_id: id, room: id, template_function_id: functionId, overrides: [] }));
const one = (extra = {}) => templatesModel([template({ functions: [fn("a")], applied: [], rooms: [], applications: 0, ...extra })]).templates[0];

test("selectionLimit counts the functions still to be created: exactly the maximum is allowed, one more is over", () => {
  assert.equal(selectionLimit(30, 60, 60).over, false);
  assert.equal(selectionLimit(30, 60, 60).allowed, true);
  assert.equal(selectionLimit(31, 61, 60).over, true);
  assert.equal(selectionLimit(31, 61, 60).allowed, false);
  assert.equal(selectionLimit(61, 61).over, true, "the default maximum is 60");
  assert.equal(selectionLimit(60, 60).over, false);
  assert.equal(selectionLimit(1, 1, 60).text, "1 noch anzulegende Funktion von höchstens 60 auf einmal.");
  assert.equal(selectionLimit(3, 40, 60).text, "40 noch anzulegende Funktionen von höchstens 60 auf einmal.");
  assert.equal(selectionLimit(0, 0, 60).pending, 0);
});

test("selectionLimit: over the maximum the German text names the estimate and the limit", () => {
  const info = selectionLimit(70, 70, 60);
  assert.equal(info.text, "70 Räume, 70 noch anzulegende Funktionen: höchstens 60 Funktionen auf einmal.");
  assert.equal(selectionLimit(1, 61, 60).text, "1 Raum, 61 noch anzulegende Funktionen: höchstens 60 Funktionen auf einmal.");
});

test("selectionLimit: no room selected, nothing to create, odd numbers and a bad maximum never throw", () => {
  assert.equal(selectionLimit(0, 5, 60).allowed, false);
  assert.equal(selectionLimit(0, 5, 60).text, "Noch kein Raum gewählt.");
  assert.equal(selectionLimit(4, 0, 60).allowed, true, "nothing to create is no reason to block: the preview may still plan removals");
  assert.equal(selectionLimit(-3, NaN, undefined).pending, 0);
  assert.equal(selectionLimit("x", null, 60).allowed, false);
  assert.equal(selectionLimit(2, 2, "x").max, 60);
  assert.equal(selectionLimit(2, 2, 0).max, 60);
});

test("pendingPairs: one function applied to 60 rooms, 40 new rooms selected on top: 40, not 100", () => {
  const applied = appliedIn(Array.from({ length: 60 }, (_, n) => room(n)), "a");
  const model = one({ applied, rooms: applied.map((entry) => entry.room_id), applications: 60 });
  const selected = Array.from({ length: 100 }, (_, n) => room(n));
  assert.equal(Templates.pendingPairs(model, selected), 40);
  const info = selectionLimit(selected.length, Templates.pendingPairs(model, selected), 60);
  assert.equal(info.over, false);
  assert.equal(info.allowed, true);
});

test("pendingPairs: 70 new rooms with one function is 70 and over the limit", () => {
  const model = one();
  const selected = Array.from({ length: 70 }, (_, n) => room(n));
  assert.equal(Templates.pendingPairs(model, selected), 70);
  assert.equal(selectionLimit(70, Templates.pendingPairs(model, selected), 60).over, true);
});

test("pendingPairs: a function applied in some rooms only counts for the other rooms", () => {
  const applied = [...appliedIn(["R-1", "R-2"], "a"), ...appliedIn(["R-1"], "b")];
  const model = templatesModel([template({ functions: [fn("a"), fn("b")], applied, rooms: ["R-1", "R-2"], applications: 3 })]).templates[0];
  assert.equal(Templates.pendingPairs(model, ["R-1"]), 0, "R-1 has both");
  assert.equal(Templates.pendingPairs(model, ["R-2"]), 1, "R-2 lacks b");
  assert.equal(Templates.pendingPairs(model, ["R-3"]), 2, "R-3 has none");
  assert.equal(Templates.pendingPairs(model, ["R-1", "R-2", "R-3", "R-3"]), 3, "a room counts once");
});

test("pendingPairs: a function that was removed from the template (retired) no longer counts, an applied entry without its template function id counts as one", () => {
  const model = templatesModel([template({ functions: [fn("a"), fn("b")], applied: [...appliedIn(["R-1"], "old"), { function_id: "u", function: "x", room_id: "R-2", room: "R-2", overrides: [] }],
    rooms: ["R-1", "R-2"], applications: 2 })]).templates[0];
  assert.equal(Templates.pendingPairs(model, ["R-1"]), 2, "the retired function does not hide a missing one");
  assert.equal(Templates.pendingPairs(model, ["R-2"]), 1, "unknown entry: one of the two functions counts as present");
});

test("pendingPairs: odd input never throws", () => {
  for (const broken of [undefined, null, {}, "x", { functions: "x", applied: 5 }]) assert.equal(Templates.pendingPairs(broken, ["R-1"]), 0, String(broken));
  assert.equal(Templates.pendingPairs(one(), undefined), 0);
  assert.equal(Templates.pendingPairs(one(), [null, 4, ""]), 0);
});

test("templatesModel keeps the template function id of an applied entry", () => {
  const [model] = templatesModel([template({ applied: appliedIn(["R-1"], "f1") })]).templates;
  assert.equal(model.applied[0].templateFunctionId, "f1");
  assert.equal(templatesModel([template({ applied: [{ function_id: "u", function: "x", room_id: "R-1", room: "K", overrides: [] }] })]).templates[0].applied[0].templateFunctionId, "");
});

// --- limit hint and name limits ---

test("failureNotice adds the hint for the over-limit 422 of the server by its code and for nothing else", () => {
  const text = "Zu viele Funktionen auf einmal (höchstens 60). Räume in kleineren Gruppen anwenden.";
  const limit = { detail: { errors: [text], code: "too_many_functions" } };
  const notice = failureNotice(failed(422, limit), "x");
  assert.equal(notice.text, text);
  assert.equal(notice.hint, "Wende die Vorlage in kleineren Gruppen an (rechte Spalte, höchstens 60 Funktionen auf einmal).");
  assert.equal(failureNotice(failed(422, { detail: { errors: ["Too many functions at once (at most 60)."], code: "too_many_functions" } }), "x").hint,
    notice.hint, "the code decides, the text may be English");
  assert.equal(failureNotice(failed(422, { detail: text }), "x").hint, "", "a text alone is no limit");
  assert.equal(failureNotice(failed(422, { detail: "Es gibt nichts anzuwenden." }), "x").hint, "");
  assert.equal(failureNotice(failed(409, limit), "x").hint, "", "only a 422 is the limit");
  assert.equal(failureNotice(undefined, "x").hint, "");
});

// --- previewSummary ---

test("previewSummary: counts, notes and one entry per room x function with readable object names", () => {
  const summary = previewSummary(preview({ functions: 2, addresses: 3, conflicts: ["Bad: keine freien Objekte"] }), { roomLabels: { "R-1": "Haus › EG › Küche" } });
  assert.equal(summary.state, "ready");
  assert.equal(summary.countsText, "2 Funktionen, 3 Gruppenadressen, 1 Konflikt");
  assert.deepEqual(summary.conflicts, ["Bad: keine freien Objekte"]);
  assert.deepEqual(summary.notes, ["Hinweis eins"]);
  assert.equal(summary.rooms.length, 1);
  assert.equal(summary.rooms[0].room, "Haus › EG › Küche");
  const [entry] = summary.rooms[0].entries;
  assert.equal(entry.function, "Funktion f1");
  assert.equal(entry.actionText, "anlegen");
  assert.equal(entry.addressText, "Gruppenadresse 1/0/10");
  assert.deepEqual(entry.bindings, [{ role: "switch", label: "switch", objects: ["Aktor · Channel – Switch (Objekt 1)", "Taster · Taste"] }]);
});

test("previewSummary: singular and plural texts, removals are counted too", () => {
  assert.equal(previewSummary(preview({ functions: 1, addresses: 1, conflicts: [] })).countsText, "1 Funktion, 1 Gruppenadresse, 0 Konflikte");
  assert.equal(previewSummary(preview({ functions: 0, addresses: 0, removals: 2 })).countsText, "0 Funktionen, 0 Gruppenadressen, 0 Konflikte, 2 zum Entfernen");
});

test("previewSummary: counts missing in the answer are derived from the plans", () => {
  const raw = preview({ plans: [plan(), plan({ room_id: "R-2", room: "Bad" }), plan({ action: "remove", room_id: "R-2", room: "Bad", bindings: undefined, addresses: [] })] });
  delete raw.functions; delete raw.addresses; delete raw.removals;
  const summary = previewSummary(raw);
  assert.deepEqual(summary.counts, { functions: 2, addresses: 2, removals: 1, conflicts: 0 });
  assert.equal(summary.planCount, 3);
});

test("previewSummary: role labels come from the finder and an unknown id stays readable", () => {
  const finder = roleFinder(catalogModel(CATALOG), () => "dimming");
  const [entry] = previewSummary(preview({ plans: [plan({ bindings: { switch: ["O-1"], seltsam: ["O-9"] } })] }), { roleLabel: finder }).rooms[0].entries;
  assert.deepEqual(entry.bindings.map((binding) => [binding.label, binding.objects]), [["Ein/Aus", ["Aktor · Channel – Switch (Objekt 1)"]], ["seltsam", ["O-9"]]]);
  assert.equal(roleFinder(null, () => "dimming")("switch"), "");
  assert.equal(roleFinder(catalogModel(CATALOG), () => "")("switch"), "");
});

test("previewSummary: a removal, an unknown action and warnings and errors of a plan are neutral text", () => {
  const raw = preview({ plans: [plan({ action: "remove", bindings: undefined, addresses: [] }), plan({ action: "umbauen" }), plan({ warnings: ["bereits verknüpft"], errors: ["kaputt"] })] });
  const entries = previewSummary(raw).rooms[0].entries;
  assert.deepEqual(entries.map((entry) => entry.actionText), ["entfernen", "Aktion „umbauen“ unbekannt", "anlegen"]);
  assert.equal(entries[0].addressText, "");
  assert.deepEqual(entries[2].warnings, ["bereits verknüpft"]);
  assert.deepEqual(entries[2].errors, ["kaputt"]);
});

test("previewSummary: the deviations per room are named when there are some", () => {
  const raw = preview({ plans: [plan(), plan({ room_id: "R-2", room: "Bad" })] });
  const rooms = previewSummary(raw, { deviations: { "R-1": 2 } }).rooms;
  assert.equal(rooms[0].deviationText, "2 Abweichungen in diesem Raum bleiben bestehen");
  assert.equal(rooms[1].deviationText, "");
  assert.equal(previewSummary(raw, { deviations: { "R-1": 1 } }).rooms[0].deviationText, "1 Abweichung in diesem Raum bleibt bestehen");
});

test("previewSummary: rooms without a name fall back to the id, unknown object ids to the id text", () => {
  const summary = previewSummary(preview({ objects: {}, plans: [plan({ room: undefined, bindings: { switch: ["O-7"] } })] }));
  assert.equal(summary.rooms[0].room, "R-1");
  assert.deepEqual(summary.rooms[0].entries[0].bindings[0].objects, ["O-7"]);
});

test("previewSummary: an odd or empty answer is an error or an empty preview, never a throw", () => {
  for (const broken of [undefined, null, [], "x", 4]) {
    const summary = previewSummary(broken);
    assert.equal(summary.state, "error", String(broken));
    assert.equal(summary.canApply, false);
    assert.ok(summary.message.length > 10);
  }
  assert.equal(previewSummary(preview({ preview_token: undefined })).state, "error");
  const empty = previewSummary(preview({ plans: [], functions: 0, addresses: 0 }));
  assert.equal(empty.state, "ready");
  assert.equal(empty.canApply, false);
  assert.equal(empty.emptyText, "Es gibt nichts anzuwenden.");
  assert.equal(previewSummary(preview({ plans: "x", conflicts: 5, notes: null, objects: "x", bindings: 3 })).planCount, 0);
});

test("canApply needs a ready preview with at least one plan and a token; conflicts of other entries do not block", () => {
  assert.equal(canApply(previewSummary(preview())), true);
  assert.equal(canApply(previewSummary(preview({ ok: false, conflicts: ["Bad: keine Objekte"] }))), true);
  assert.equal(canApply(previewSummary(preview({ plans: [] }))), false);
  assert.equal(canApply(previewSummary(null)), false);
  assert.equal(canApply(null), false);
  assert.equal(canApply({}), false);
});

// --- bodies ---

test("previewBody sends each chosen room once and drops what is no id", () => {
  assert.deepEqual(previewBody(["R-1", "R-2", "R-1", "", null, 4]), { room_ids: ["R-1", "R-2"] });
  assert.deepEqual(previewBody(new Set(["R-3"])), { room_ids: ["R-3"] });
  assert.deepEqual(previewBody(undefined), { room_ids: [] });
  assert.deepEqual(Api.validateShape(ENDPOINTS["functions.duplicate.preview"].request, previewBody(["R-1"])), []);
});

test("applyBody sends exactly the previewed rooms, objects and token; nothing without a usable preview", () => {
  const summary = previewSummary(preview());
  assert.deepEqual(applyBody(HEX, ["R-1", "R-2"], summary), { template_id: HEX, room_ids: ["R-1", "R-2"], bindings: { "R-1": { f1: { switch: ["O-1", "O-2"] } } }, preview_token: "a".repeat(64) });
  assert.notEqual(applyBody(HEX, ["R-1"], summary).bindings, summary.bindings, "a copy, so a later change never alters the previewed objects");
  assert.equal(applyBody(HEX, ["R-1"], previewSummary(null)), null);
  assert.equal(applyBody(HEX, ["R-1"], previewSummary(preview({ plans: [] }))), null);
  assert.equal(applyBody("", ["R-1"], summary), null);
  assert.equal(applyBody(HEX, [], summary), null);
});

test("applyBody and the request shape of the contract agree", () => {
  const body = applyBody(HEX, ["R-1"], previewSummary(preview()));
  assert.deepEqual(Api.validateShape(ENDPOINTS["draft.room-templates.add"].request, body), []);
});

test("duplicateBody sends the function, the previewed rooms, objects and token", () => {
  const summary = previewSummary(preview({ bindings: { "R-1": { switch: ["O-4"] } } }));
  const body = duplicateBody("u1", ["R-1"], summary);
  assert.deepEqual(body, { function_id: "u1", room_ids: ["R-1"], bindings: { "R-1": { switch: ["O-4"] } }, preview_token: "a".repeat(64) });
  assert.deepEqual(Api.validateShape(ENDPOINTS["draft.function-duplicates.add"].request, body), []);
  assert.equal(duplicateBody("", ["R-1"], summary), null);
  assert.equal(duplicateBody("u1", ["R-1"], previewSummary(undefined)), null);
});

test("duplicateBody carries exactly the objects of the contract example preview", () => {
  const example = ENDPOINTS["functions.duplicate.preview"].example;
  const summary = previewSummary(example);
  assert.equal(summary.rooms[0].entries[0].bindings[0].objects[0], "Aktor · Channel – Switch (Objekt 4)");
  assert.deepEqual(duplicateBody("5e2a0c4b9d7f4b36a1c8e0f2d4b6a8c0", ["R-1"], summary).bindings, example.bindings);
});

test("createBody and updateBody keep trade and data types of the functions the user did not touch", () => {
  const [model] = templatesModel([template()]).templates;
  assert.deepEqual(createBody("  Standardraum "), { name: "Standardraum", functions: [] });
  assert.equal(createBody("   "), null);
  assert.equal(createBody(undefined), null);
  const rename = updateBody(model, { name: " Neu " });
  assert.deepEqual(rename, { name: "Neu", version: 3, functions: [{ id: "f1", template_id: "switch", name: "Funktion f1", trade: null, dpts: {} },
    { id: "f2", template_id: "dimming", name: "Funktion f2", trade: 1, dpts: { switch: "1.001" } }] });
  assert.deepEqual(Api.validateShape(ENDPOINTS["room-templates.update"].request, rename), []);
});

test("updateBody adds a function without id and removes by id", () => {
  const [model] = templatesModel([template()]).templates;
  const added = updateBody(model, { add: { template_id: "switch", name: " Steckdose " } });
  assert.equal(added.functions.length, 3);
  assert.deepEqual(added.functions[2], { template_id: "switch", name: "Steckdose" });
  assert.equal(added.name, "Standardraum");
  assert.deepEqual(updateBody(model, { removeId: "f1" }).functions.map((entry) => entry.id), ["f2"]);
  assert.equal(updateBody(model, { add: { template_id: "", name: "x" } }), null);
  assert.equal(updateBody(model, { add: { template_id: "switch", name: "  " } }), null);
  assert.equal(updateBody(model, { name: "  " }), null);
  assert.equal(updateBody(null, { name: "x" }), null);
});

// --- failures (Api.normalizeError forms) ---

const failed = (status, body) => ({ ok: false, status, data: null, error: { status, ...Api.normalizeError(status, body, "") } });

test("failureNotice: 409 is a German text and asks for a reload", () => {
  const notice = failureNotice(failed(409, { detail: "Die Raumvorlage wurde inzwischen geändert. Bitte neu laden." }), "Nicht übernommen.");
  assert.deepEqual(notice, { text: "Die Raumvorlage wurde inzwischen geändert. Bitte neu laden.", reload: true, hint: "" });
  assert.deepEqual(failureNotice(failed(409, {}), "x"), { text: "Der Projektstand hat sich geändert, bitte neu laden.", reload: true, hint: "" });
  assert.deepEqual(failureNotice({ ok: false, status: 409 }, "x"), { text: "Der Projektstand hat sich geändert. Bitte neu laden.", reload: true, hint: "" });
});

test("failureNotice: 422 as text, as field list and as preview form (the conflict lines)", () => {
  assert.deepEqual(failureNotice(failed(422, { detail: "Es gibt nichts anzuwenden." }), "x"), { text: "Es gibt nichts anzuwenden.", reload: true, hint: "" });
  assert.equal(failureNotice(failed(422, { detail: [{ loc: ["body", "name"], msg: "Feld fehlt" }] }), "x").text, "Feld name: Feld fehlt");
  const form = failureNotice(failed(422, { detail: { ok: false, conflicts: ["Bad: keine Objekte"], errors: ["Bad: keine Objekte", "Flur: kein Platz"] } }), "x");
  assert.equal(form.text, "Bad: keine Objekte; Flur: kein Platz");
  assert.equal(form.reload, true);
});

test("failureNotice: 5xx, network errors and odd results fall back to the given text and never print an object", () => {
  assert.equal(failureNotice(failed(500, "<html>"), "Nicht übernommen.").text, "Server nicht erreichbar oder Fehler (HTTP 500)");
  assert.equal(failureNotice(failed(0, null), "x").reload, false);
  for (const odd of [undefined, null, {}, "x", { status: 422, error: { message: { a: 1 } } }]) {
    const notice = failureNotice(odd, "Nicht übernommen.");
    assert.equal(typeof notice.text, "string", String(odd));
    assert.ok(!notice.text.includes("[object"), String(odd));
    assert.ok(notice.text.length > 5);
  }
  assert.equal(failureNotice(undefined, "Nicht übernommen.").text, "Nicht übernommen.");
});

// --- small helpers of the view ---

test("selectionStatus names chosen, total and visible rooms", () => {
  const { selectionStatus } = Templates;
  assert.equal(selectionStatus(3, 12, 5), "3 von 12 Räumen gewählt, 5 sichtbar");
  assert.equal(selectionStatus(1, 1, 1), "1 von 1 Raum gewählt, 1 sichtbar");
  assert.equal(selectionStatus(0, 0, 0), "Das Projekt hat noch keine Räume.");
  assert.equal(selectionStatus(0, 4, 0), "0 von 4 Räumen gewählt, keiner sichtbar");
  assert.equal(selectionStatus(undefined, "x", null), "Das Projekt hat noch keine Räume.");
});

test("commitText says what was put into the draft, with removals", () => {
  const { commitText } = Templates;
  assert.equal(commitText(previewSummary(preview({ functions: 20 }))), "20 Funktionen vorgemerkt");
  assert.equal(commitText(previewSummary(preview({ functions: 1 }))), "1 Funktion vorgemerkt");
  assert.equal(commitText(previewSummary(preview({ functions: 3, removals: 2 }))), "3 Funktionen vorgemerkt, 2 zum Entfernen vorgemerkt");
  assert.equal(commitText(previewSummary(preview({ functions: 0, removals: 2 }))), "2 Funktionen zum Entfernen vorgemerkt");
  assert.equal(commitText(previewSummary(preview({ functions: 0, removals: 1 }))), "1 Funktion zum Entfernen vorgemerkt");
  assert.equal(commitText(null), "Änderung vorgemerkt");
});

test("templateRoleFinder takes the function kind of a plan from the template function of the same name, only when it is unique", () => {
  const { templateRoleFinder } = Templates;
  const [model] = templatesModel([template({ functions: [fn("a", { name: "Licht" }), fn("b", { name: "Dimmer", template_id: "dimming" }), fn("c", { name: "Doppelt" }), fn("d", { name: "Doppelt", template_id: "dimming" })] })]).templates;
  const finder = templateRoleFinder(model, catalogModel(CATALOG));
  assert.equal(finder("switch", { function: "Licht" }), "Schalten");
  assert.equal(finder("switch", { function: "Dimmer" }), "Ein/Aus");
  assert.equal(finder("switch", { function: "Doppelt" }), "", "two template functions with this name: no guess");
  assert.equal(finder("switch", { function: "Unbekannt" }), "");
  assert.equal(finder("switch", undefined), "");
  assert.equal(templateRoleFinder(null, null)("switch", { function: "x" }), "");
});

test("roomLabels maps room ids to their path labels", () => {
  const { roomLabels } = Templates;
  assert.deepEqual(roomLabels(roomOptions(TREE)), { "R-1": "Haus › EG › Küche", "R-2": "Haus › EG › Bad", "C-1": "Haus › EG › Flur", "S-1": "Haus › EG › Treppe" });
  assert.deepEqual(roomLabels(null), {});
});

test("a plan of a duplicate preview needs the kind of the copied function: roleFinder with a fixed template id", () => {
  const finder = roleFinder(catalogModel(CATALOG), () => unitInfo(catalogModel(CATALOG), "u1").templateId);
  assert.equal(finder("switch_status", {}), "Schaltstatus");
});

test("functionRows: the objects a function brings are the role labels of its kind", () => {
  const [model] = templatesModel([template()]).templates;
  const rows = functionRows(model, catalogModel(CATALOG));
  assert.equal(rows[0].objects, "Schalten, Schaltstatus");
  assert.equal(functionRows(model, null)[0].objects, "");
  assert.equal(functionRows(model, catalogModel({ templates: [{ id: "switch", name: "x", roles: [] }], trades: [], functions: [] }))[0].objects, "");
});

test("an added function carries its Gewerk when one is chosen and none when the kind's own is meant", () => {
  const template = { id: "t1", name: "Standardraum", version: 3, functions: [] };
  const withTrade = Templates.updateBody(template, { add: { template_id: "switch", name: "Licht", trade: 20 } });
  assert.deepEqual(withTrade.functions, [{ template_id: "switch", name: "Licht", trade: 20 }]);
  const plain = Templates.updateBody(template, { add: { template_id: "switch", name: "Licht" } });
  assert.deepEqual(plain.functions, [{ template_id: "switch", name: "Licht" }]);
});

test("in English the counts, the limit and the status are the ones of the code", () => {
  inEnglish(() => {
    assert.equal(selectionLimit(1, 1, 60).text, "1 function still to create of at most 60 at once.");
    assert.equal(selectionLimit(0, 0, 60).text, "No room chosen yet.");
    assert.equal(Templates.selectionStatus(3, 12, 5), "3 of 12 rooms chosen, 5 visible");
    assert.equal(Templates.selectionStatus(1, 1, 1), "1 of 1 room chosen, 1 visible");
    assert.equal(previewSummary(preview({ functions: 1, addresses: 2, conflicts: [] })).countsText, "1 function, 2 group addresses, 0 conflicts");
    assert.equal(Templates.commitText(previewSummary(preview({ functions: 3, removals: 1 }))), "3 functions planned, 1 planned for removal");
    assert.equal(templatesModel([]).message, "No room template yet");
  });
});

