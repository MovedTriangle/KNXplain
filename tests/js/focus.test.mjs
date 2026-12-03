// Tests of the pure functions in web/static/focus.js (focusModel, depthOptions, hiddenText, connectorLayout, candidateOptions, ...).
// Plain `node --test`, no DOM: the lists, the SVG lines and the add panel are checked in the browser (Task 5).
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Focus = require(fileURLToPath(new URL("focus.js", STATIC)));
const Matrix = require(fileURLToPath(new URL("matrix.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const { focusModel, depthOptions, hiddenText, connectorLayout, candidateOptions, addPanelModel, connectionPair, routeId } = Focus;

const EXAMPLE = CONTRACT.endpoints["focus.get"].example;
const node = (id, extra = {}) => ({ id, name: `Gerät ${id}`, sub: `Objekt ${id}`, address: "1/0/10", role: "Schalten", kind: "sensor", also: [], ...extra });
const payload = (extra = {}) => ({
  center: { id: "f1", name: "Deckenlicht", sub: "Licht schalten · EG › Küche", kind: "function", addresses: [{ address: "1/0/10", label: "Schalten" }] },
  senders: [node("s1"), node("s2")], receivers: [node("r1", { kind: "actuator" })], hidden: 47, depth: 1,
  candidates: { senders: [], receivers: [], partner_of_senders: "r1", partner_of_receivers: "s1" }, candidates_total: { senders: 0, receivers: 0 }, ...extra,
});

test("the example of the contract fits its own shape and becomes a ready model", () => {
  assert.deepEqual(Api.validateShape(CONTRACT.endpoints["focus.get"].response, EXAMPLE), []);
  const model = focusModel(EXAMPLE);
  assert.equal(model.state, "ready");
  assert.equal(model.center.name, "Küche-Tischlicht");
  assert.equal(model.senders.length, 1);
  assert.equal(model.receivers.length, 1);
  assert.equal(model.depth, 2);
});

// --- focusModel: the normal answer ---

test("focusModel: center, neighbours, counter and summary are readable text", () => {
  const model = focusModel(payload());
  assert.equal(model.state, "ready");
  assert.equal(model.center.title, "Deckenlicht");
  assert.equal(model.center.sub, "Licht schalten · EG › Küche");
  assert.equal(model.center.kindLabel, "Funktion");
  assert.deepEqual(model.center.addresses, [{ address: "1/0/10", label: "Schalten", direction: "", isStatus: false, text: "1/0/10 · Schalten" }]);
  assert.deepEqual(model.senders.map((entry) => entry.id), ["s1", "s2"]);
  assert.equal(model.hiddenText, "47 weitere Verbindungen im Projekt sind ausgeblendet");
  assert.equal(model.summary, "2 Sender, 1 Empfänger");
});

test("focusModel: a neighbour names the device, the object, the address, the role and the kind", () => {
  const [sender] = focusModel(payload()).senders;
  assert.equal(sender.title, "Gerät s1, Objekt s1");
  assert.equal(sender.addressText, "Adresse 1/0/10");
  assert.equal(sender.role, "Schalten");
  assert.equal(sender.kind, "sensor");
  assert.equal(sender.kindLabel, "Sensor");
  assert.equal(focusModel(payload()).receivers[0].kindLabel, "Aktor");
});

test("focusModel: the neighbours of a neighbour (also) become text lines", () => {
  const model = focusModel(payload({ senders: [node("s1", { also: [
    { address: "1/1/1", name: "Küche-Licht", function_id: "f2", function_name: "Zweites Licht", others: 1 },
    { address: "1/1/2", name: "", function_id: "", function_name: "", others: 3 }] })] }));
  assert.deepEqual(model.senders[0].also.map((entry) => entry.text), [
    "1/1/1 „Küche-Licht“ · Funktion „Zweites Licht“ · 1 weiteres Objekt", "1/1/2 · 3 weitere Objekte"]);
  assert.equal(model.senders[0].also[0].functionId, "f2");
});

test("focusModel: the names of the neighbours of a neighbour are text, the rest is 'und N weitere'", () => {
  const model = focusModel(payload({ senders: [node("s1", { also: [
    { address: "1/1/1", name: "Küche-Licht", function_id: "", function_name: "", others: 3,
      neighbours: [{ id: "o1", name: "Aktor", sub: "Kanal 1 (Objekt 1)" }, { id: "o2", name: "Aktor", sub: "" }, null, { id: "" }, "x"] },
    { address: "1/1/2", name: "", others: 0, neighbours: [{ id: "o3", name: null, sub: null }] },
    { address: "1/1/3", name: "", others: 1, neighbours: [{ id: "o4", name: "Eins" }] }] })] }));
  const [first, second, third] = model.senders[0].also;
  assert.deepEqual(first.neighbours.map((entry) => entry.title), ["Aktor, Kanal 1 (Objekt 1)", "Aktor"]);
  assert.equal(first.moreText, "und 3 weitere Objekte");
  assert.equal(first.text, "1/1/1 „Küche-Licht“");
  assert.deepEqual(second.neighbours.map((entry) => entry.title), ["Unbenanntes Objekt"]);
  assert.equal(second.moreText, "");
  assert.equal(third.moreText, "und 1 weiteres Objekt");
});

test("focusModel: an answer without the neighbours list (older server) keeps the count in the line", () => {
  const model = focusModel(payload({ senders: [node("s1", { also: [{ address: "1/1/1", others: 2 }, { address: "1/1/2", others: 2, neighbours: "x" }] })] }));
  for (const entry of model.senders[0].also) {
    assert.deepEqual(entry.neighbours, []);
    assert.equal(entry.moreText, "");
    assert.match(entry.text, /2 weitere Objekte$/);
  }
});

test("focusModel: the depth is 1 or 2, anything else counts as 1", () => {
  assert.equal(focusModel(payload({ depth: 2 })).depth, 2);
  for (const odd of [3, 0, "2", null, undefined, 1.5, {}]) assert.equal(focusModel(payload({ depth: odd })).depth, 1, String(odd));
});

// --- focusModel: empty, odd and unknown answers never throw ---

test("focusModel: an answer that is no object is an error state with a text", () => {
  for (const odd of [undefined, null, "x", 5, [], true]) {
    const model = focusModel(odd);
    assert.equal(model.state, "error", String(odd));
    assert.ok(model.message.length > 0);
    assert.deepEqual([model.senders, model.receivers], [[], []]);
  }
});

test("focusModel: an empty object (no center) is an empty state with a text", () => {
  for (const odd of [{}, { center: null }, { center: {} }, { center: { id: "" } }, { center: "x" }]) {
    const model = focusModel(odd);
    assert.equal(model.state, "empty", JSON.stringify(odd));
    assert.match(model.message, /keine Angaben/);
  }
});

test("focusModel: a function without neighbours is ready with texts for both empty columns", () => {
  const model = focusModel(payload({ senders: [], receivers: [] }));
  assert.equal(model.state, "ready");
  assert.equal(model.summary, "0 Sender, 0 Empfänger");
  assert.match(model.senderEmptyText, /Sender/);
  assert.match(model.receiverEmptyText, /Empfänger/);
});

test("focusModel: missing optional fields get defaults and never print undefined", () => {
  const model = focusModel({ center: { id: "f1" }, senders: [{ id: "s1" }], receivers: [{ id: "r1", name: null, sub: 3 }] });
  assert.equal(model.state, "ready");
  assert.equal(model.center.title, "Unbenannte Funktion");
  assert.equal(model.hidden, 0);
  assert.equal(model.depth, 1);
  assert.equal(model.senders[0].title, "Unbenanntes Objekt");
  assert.equal(model.senders[0].addressText, "ohne Adresse");
  assert.deepEqual(model.senders[0].also, []);
  assert.equal(model.candidates.partnerOfSenders, "");
  assert.deepEqual(model.candidateTotals, { senders: 0, receivers: 0 });
  assert.doesNotMatch(JSON.stringify(model), /undefined|\[object Object\]/);
});

test("focusModel: an unknown kind is neutral and says so in the text", () => {
  const model = focusModel(payload({ senders: [node("s1", { kind: "router" })], receivers: [node("r1", { kind: "" }), node("r2", { kind: 7 })],
    center: { id: "f1", name: "X", kind: "scene" } }));
  assert.equal(model.senders[0].kind, "unknown");
  assert.match(model.senders[0].kindLabel, /router/);
  assert.match(model.senders[0].kindLabel, /unbekannt/);
  assert.equal(model.receivers[0].kindLabel, "Gerät");
  assert.equal(model.receivers[1].kind, "unknown");
  assert.match(model.center.kindLabel, /scene/);
  assert.match(model.center.kindLabel, /unbekannt/);
});

test("focusModel: odd list entries are dropped and the rest stays usable", () => {
  const model = focusModel(payload({ senders: [null, 5, "x", {}, { id: "" }, node("s1", { also: [null, { address: "" }, "x", { address: "1/1/1" }] })],
    receivers: "nope", candidates: "nope", candidates_total: 7, hidden: "many" }));
  assert.deepEqual(model.senders.map((entry) => entry.id), ["s1"]);
  assert.deepEqual(model.senders[0].also.map((entry) => entry.address), ["1/1/1"]);
  assert.deepEqual(model.receivers, []);
  assert.equal(model.hidden, 0);
});

test("focusModel does not change its input", () => {
  const input = payload();
  const copy = JSON.parse(JSON.stringify(input));
  focusModel(input);
  assert.deepEqual(input, copy);
});

// --- hiddenText, depthOptions, routeId ---

test("hiddenText: counter text in the singular, the plural and for nothing", () => {
  assert.equal(hiddenText(47), "47 weitere Verbindungen im Projekt sind ausgeblendet");
  assert.equal(hiddenText(1), "1 weitere Verbindung im Projekt ist ausgeblendet");
  assert.equal(hiddenText(0), "Keine weiteren Verbindungen im Projekt");
  for (const odd of [-3, NaN, "5", null, undefined, 2.5]) assert.equal(hiddenText(odd), "Keine weiteren Verbindungen im Projekt", String(odd));
});

test("depthOptions: one radio group of 1 Ebene and 2 Ebenen with the current one checked", () => {
  assert.deepEqual(depthOptions(2), [{ value: 1, label: "1 Ebene", checked: false }, { value: 2, label: "2 Ebenen", checked: true }]);
  for (const odd of [1, 0, 3, "2", null, undefined]) assert.deepEqual(depthOptions(odd).map((o) => o.checked), [true, false], String(odd));
});

test("routeId: the argument of #focus/<id>, empty for nothing usable", () => {
  assert.equal(routeId("abc123"), "abc123");
  assert.equal(routeId("  abc123 "), "abc123");
  for (const odd of ["", "   ", undefined, null, 5, {}]) assert.equal(routeId(odd), "", String(odd));
});

// --- connectorLayout ---

const BOX = { width: 800, height: 300, center: { left: 300, top: 100, width: 200, height: 100 },
  left: [{ right: 250, top: 10, height: 40 }, { right: 250, top: 70, height: 60 }], right: [{ left: 550, top: 120, height: 40 }] };

test("connectorLayout: one line per neighbour from its edge to the center card", () => {
  const layout = connectorLayout(BOX);
  assert.equal(layout.width, 800);
  assert.equal(layout.height, 300);
  assert.equal(layout.lines.length, 3);
  const [first, second, third] = layout.lines;
  assert.deepEqual([first.side, first.x1, first.y1, first.x2, first.y2], ["left", 250, 30, 300, 150]);
  assert.deepEqual([second.side, second.x1, second.y1, second.x2, second.y2], ["left", 250, 100, 300, 150]);
  assert.deepEqual([third.side, third.x1, third.y1, third.x2, third.y2], ["right", 500, 150, 550, 140]);
});

test("connectorLayout: every line is a smooth path between its two points", () => {
  const [first] = connectorLayout(BOX).lines;
  assert.equal(first.d, "M 250 30 C 275 30, 275 150, 300 150");
});

test("connectorLayout: no neighbours, no lines; odd numbers count as 0 and nothing throws", () => {
  assert.deepEqual(connectorLayout({ ...BOX, left: [], right: [] }).lines, []);
  for (const odd of [undefined, null, 5, "x", [], {}, { left: "x", right: 3, center: null }]) {
    const layout = connectorLayout(odd);
    assert.deepEqual(layout.lines, [], String(odd));
    assert.equal(layout.width, 0);
  }
  const rough = connectorLayout({ ...BOX, left: [{ right: NaN, top: "x", height: undefined }, null], width: -5 });
  assert.equal(rough.lines.length, 1 + BOX.right.length);
  assert.doesNotMatch(JSON.stringify(rough), /NaN|null|undefined/);
  assert.equal(rough.width, 0);
});

// --- candidates and the add panel ---

const CANDIDATES = [{ id: "c1", name: "Taster", sub: "Wippe 2 (Objekt 8)", tag: "1.001", room: "EG › Küche" }, { id: "c2", name: "Taster", sub: "", tag: "" }];

test("candidateOptions: one option per candidate with name, object, datapoint type and room as text", () => {
  const { options, note, empty } = candidateOptions(CANDIDATES, 2);
  assert.deepEqual(options, [{ id: "c1", label: "Taster, Wippe 2 (Objekt 8) · DPT 1.001 · EG › Küche" }, { id: "c2", label: "Taster" }]);
  assert.equal(note, "");
  assert.equal(empty, false);
});

test("candidateOptions: the note says when the list is cut and when it is empty", () => {
  assert.equal(candidateOptions(CANDIDATES, 120).note, "Es werden 2 von 120 angezeigt. Mit dem Filter eingrenzen oder in der Matrix verknüpfen.");
  const none = candidateOptions([], 0);
  assert.equal(none.empty, true);
  assert.equal(none.note, "Keine passenden freien Objekte vorhanden.");
});

test("candidateOptions: with a filter the empty text names the filter and the status counts the matches", () => {
  assert.equal(candidateOptions([], 0, true).note, "Kein freies Objekt passt zum Filter.");
  assert.equal(candidateOptions(CANDIDATES, 2, true).status, "2 Objekte passen zum Filter");
  assert.equal(candidateOptions(CANDIDATES.slice(0, 1), 1, true).status, "1 Objekt passt zum Filter");
  assert.equal(candidateOptions(CANDIDATES, 120, false).status, "120 freie Objekte zur Auswahl");
  assert.equal(candidateOptions([], 0, true).status, "");
});

test("filterQuery: trimmed, cut at 80 characters, undefined when blank or no text", () => {
  assert.equal(Focus.filterQuery("  Küche "), "Küche");
  assert.equal(Focus.filterQuery("a".repeat(100)).length, Focus.FILTER_MAX);
  assert.equal(Focus.FILTER_MAX, 80);
  for (const odd of ["", "   ", undefined, null, 5, {}]) assert.equal(Focus.filterQuery(odd), undefined, String(odd));
  assert.ok(Focus.FILTER_DELAY_MS >= 100 && Focus.FILTER_DELAY_MS <= 500);
});

test("candidateOptions: odd input gives an empty list", () => {
  for (const odd of [undefined, null, "x", 5, {}, [null, 3, {}, { id: "" }]]) assert.deepEqual(candidateOptions(odd, "x").options, [], String(odd));
});

test("addPanelModel: title, partner and options of the sender side and the receiver side", () => {
  const model = focusModel(payload({ candidates: { senders: CANDIDATES, receivers: [], partner_of_senders: "r1", partner_of_receivers: "s1" },
    candidates_total: { senders: 2, receivers: 0 } }));
  const sender = addPanelModel(model, "sender");
  assert.equal(sender.title, "Sender hinzufügen");
  assert.equal(sender.partner, "r1");
  assert.equal(sender.options.length, 2);
  assert.equal(sender.unavailable, "");
  const receiver = addPanelModel(model, "receiver");
  assert.equal(receiver.title, "Empfänger hinzufügen");
  assert.equal(receiver.partner, "s1");
  assert.equal(receiver.options.length, 0);
});

test("addPanelModel: without a partner on the other side nothing can be linked and the text says why", () => {
  const model = focusModel(payload({ senders: [], receivers: [], candidates: { senders: CANDIDATES, receivers: CANDIDATES, partner_of_senders: null, partner_of_receivers: null } }));
  assert.match(addPanelModel(model, "sender").unavailable, /mindestens einen Empfänger/);
  assert.match(addPanelModel(model, "receiver").unavailable, /mindestens einen Sender/);
  assert.equal(addPanelModel(null, "sender").unavailable.length > 0, true);
  assert.equal(addPanelModel(model, "other").title, "Sender hinzufügen");
});

test("addPanelModel: with receivers listed but no partner the text names the real reason, not a missing receiver", () => {
  const model = focusModel(payload({ candidates: { senders: [], receivers: [], partner_of_senders: null, partner_of_receivers: null } }));
  const sender = addPanelModel(model, "sender").unavailable;
  assert.match(sender, /Kein Empfänger dieser Funktion hat die Funktionsadresse als erste Adresse\. Verknüpfe über die Matrix\./);
  assert.doesNotMatch(sender, /mindestens/);
  assert.match(addPanelModel(model, "receiver").unavailable, /Kein Sender dieser Funktion hat die Funktionsadresse als erste Adresse/);
});

test("addPanelModel: a function with several roles says that the other roles are linked in the matrix", () => {
  const one = focusModel(payload());
  const many = focusModel(payload({ center: { ...payload().center, addresses: [{ address: "1/0/10", label: "Schalten" }, { address: "1/0/11", label: "Schaltstatus" }] } }));
  assert.equal(addPanelModel(one, "sender").roleNote, "");
  assert.equal(addPanelModel(many, "sender").roleNote, "Weitere Rollen dieser Funktion über die Matrix verknüpfen.");
  assert.equal(addPanelModel(many, "receiver").roleNote, "Weitere Rollen dieser Funktion über die Matrix verknüpfen.");
  assert.equal(addPanelModel(null, "sender").roleNote, "");
});

test("addPanelModel: the filter changes the empty text and the status", () => {
  const model = focusModel(payload());
  assert.equal(addPanelModel(model, "sender", "").note, "Keine passenden freien Objekte vorhanden.");
  assert.equal(addPanelModel(model, "sender", "zzz").note, "Kein freies Objekt passt zum Filter.");
});

const TWO_ROLES = { addresses: [{ address: "1/0/10", label: "Schalten", direction: "command" }, { address: "1/0/11", label: "Schaltstatus", direction: "status" }] };
const twoRoles = () => focusModel(payload({ center: { ...payload().center, ...TWO_ROLES } }));

test("focusModel: the direction of an address of the function is read, a status address is marked", () => {
  const [command, status] = twoRoles().center.addresses;
  assert.deepEqual([command.direction, command.isStatus], ["command", false]);
  assert.deepEqual([status.direction, status.isStatus], ["status", true]);
  const odd = focusModel(payload({ center: { ...payload().center, addresses: [{ address: "1/0/12", direction: 5 }, { address: "1/0/13", direction: "weird" }] } }));
  assert.deepEqual(odd.center.addresses.map((entry) => [entry.direction, entry.isStatus]), [["", false], ["weird", false]]);
});

test("addressFact: the preview names the role of the address it joins", () => {
  assert.deepEqual(Focus.addressFact(twoRoles(), "1/0/10"), { text: "1/0/10 (Schalten)", warning: "" });
});

test("addressFact: the feedback address gets a visible warning", () => {
  assert.deepEqual(Focus.addressFact(twoRoles(), "1/0/11"), { text: "1/0/11 (Schaltstatus)", warning: "Diese Adresse ist die Rückmeldeadresse der Funktion." });
});

test("addressFact: an address of no role, no address and an odd model never throw", () => {
  assert.deepEqual(Focus.addressFact(twoRoles(), "9/9/9"), { text: "9/9/9", warning: "" });
  assert.deepEqual(Focus.addressFact(twoRoles(), ""), { text: "wird vergeben", warning: "" });
  for (const odd of [null, undefined, {}, 5, { center: null }, { center: { addresses: "x" } }]) {
    assert.deepEqual(Focus.addressFact(odd, "1/0/10"), { text: "1/0/10", warning: "" }, String(odd));
  }
  assert.equal(Focus.addressFact(twoRoles(), undefined).text, "wird vergeben");
});

test("needsCandidateRefresh: the candidates belong to another filter than the typed one", () => {
  const { needsCandidateRefresh } = Focus;
  assert.equal(needsCandidateRefresh("", ""), false);
  assert.equal(needsCandidateRefresh("a", "a"), false);
  assert.equal(needsCandidateRefresh("a", "  a  "), false); // blank or padded text is the same query
  assert.equal(needsCandidateRefresh("a", "b"), true);
  assert.equal(needsCandidateRefresh("a", ""), true);
  assert.equal(needsCandidateRefresh("", "b"), true);
  assert.equal(needsCandidateRefresh("", "   "), false);
  assert.equal(needsCandidateRefresh(undefined, undefined), false);
  assert.equal(needsCandidateRefresh("x".repeat(80), "x".repeat(120)), false); // the query is cut at 80
});

test("connectionPair: the new sender is the row, the new receiver the column; the matrix helpers take it as it is", () => {
  const sender = connectionPair("sender", "c1", "r1");
  assert.deepEqual(sender, { rowId: "c1", colId: "r1" });
  assert.deepEqual(connectionPair("receiver", "c2", "s1"), { rowId: "s1", colId: "c2" });
  assert.deepEqual(Matrix.previewBody(sender), { entries: [{ kind: "connection", request: { sender: "c1", receiver: "r1" } }] });
  const body = Matrix.commitBody(sender, { kind: "ready", token: "tok", reservations: [{ id: "x" }] }, ["x", "y"]);
  assert.deepEqual(body, { entries: Matrix.previewBody(sender).entries, preview_token: "tok", confirmed_reservations: ["x"] });
  for (const odd of [["sender", "", "r1"], ["sender", "c1", ""], ["sender", null, "r1"], ["sender", "c1", undefined], ["other", "c1", "r1"]]) {
    assert.equal(connectionPair(...odd), null, String(odd));
  }
});

// --- duplicate panel (Task 6): the rooms to choose from and what is known about the function ---

const Templates = require(fileURLToPath(new URL("templates.js", STATIC)));
const DUP_TREE = [{ id: "B-1", name: "Haus", type: "Building", spaces: [{ id: "R-1", name: "Küche", type: "Room" }, { id: "R-2", name: "Bad", type: "Room" },
  { id: "F-1", name: "EG", type: "Floor" }, { id: "G-1", name: "Garage", type: "Outdoor" }] }];
const DUP_CATALOG = Templates.catalogModel({ templates: [{ id: "switch", name: "Licht schalten", roles: [{ id: "switch", label: "Schalten" }] }], trades: [],
  functions: [{ id: "u1", name: "Deckenlicht", room_id: "R-1", template_id: "switch" }, { id: "u2", name: "Ohne Raum" }] });

test("duplicateSetup offers every room but the own room of the function and names the kind and the name", () => {
  const setup = Focus.duplicateSetup(DUP_TREE, DUP_CATALOG, "u1");
  assert.deepEqual(setup.options.map((option) => option.id), ["R-2"]);
  assert.deepEqual([setup.known, setup.ownRoomId, setup.templateId, setup.name], [true, "R-1", "switch", "Deckenlicht"]);
  assert.deepEqual(Focus.duplicateSetup(DUP_TREE, DUP_CATALOG, "u2").options.map((option) => option.id), ["R-1", "R-2"], "a function without a room: every room");
});

test("duplicateSetup without a catalog or with an unknown function keeps every room and says the function is unknown", () => {
  for (const catalog of [null, undefined, Templates.catalogModel(null), DUP_CATALOG]) {
    const setup = Focus.duplicateSetup(DUP_TREE, catalog, "fehlt");
    assert.deepEqual(setup.options.map((option) => option.id), ["R-1", "R-2"]);
    assert.deepEqual([setup.known, setup.ownRoomId, setup.templateId, setup.name], [false, "", "", ""]);
  }
});

test("duplicateSetup never throws on odd input", () => {
  for (const tree of [undefined, null, {}, "x", 4, [null, 4]]) {
    const setup = Focus.duplicateSetup(tree, DUP_CATALOG, "u1");
    assert.deepEqual(setup.options, []);
    assert.equal(setup.known, true);
  }
  assert.deepEqual(Focus.duplicateSetup(DUP_TREE, { units: "x" }, undefined).options.length, 2);
});

test("the center names its room and trade, with neutral texts when the server sends none", () => {
  const model = focusModel({ ...payload(), center: { id: "f1", name: "Deckenlicht", room: "Haus › EG › Küche", trade: "Beleuchtung", addresses: [] } });
  assert.deepEqual([model.center.roomText, model.center.tradeText], ["Haus › EG › Küche", "Beleuchtung"]);
  const plain = focusModel({ ...payload(), center: { id: "f1", name: "X", room: "", trade: 5 } });
  assert.deepEqual([plain.center.roomText, plain.center.tradeText], ["Bereichsübergreifend", "unbekannt"]);
});

// --- library: drag a channel onto the senders or the receivers (spec Stufe 4) ---

const LIBRARY = { candidates: {
  senders: [{ id: "t/O-1", name: "Taster Flur", sub: "Taste 1", tag: "1.001", room: "EG › Flur" }, { id: "m/O-3", name: "Melder", sub: "Schalten", tag: "1.001" }],
  receivers: [{ id: "a/O-4", name: "Aktor", sub: "Kanal B", tag: "1.001" }, { id: "m/O-3", name: "Melder", sub: "Schalten", tag: "1.001" }],
  partnerOfSenders: "a/O-2", partnerOfReceivers: "t/O-9" }, candidateTotals: { senders: 2, receivers: 2 } };

test("the library groups the channels of both sides by device and says which side takes each", () => {
  const library = Focus.libraryModel(LIBRARY);
  assert.deepEqual(library.groups.map((group) => group.device), ["Aktor", "Melder", "Taster Flur"]);
  const melder = library.groups[1].channels[0];
  assert.deepEqual([melder.sender, melder.receiver], [true, true]);  // sends and receives: both sides take it
  assert.deepEqual([library.groups[0].channels[0].sender, library.groups[0].channels[0].receiver], [false, true]);
  assert.equal(library.note, "");
  assert.match(Focus.libraryModel({ ...LIBRARY, candidateTotals: { senders: 9, receivers: 2 } }).note, /Suche eingrenzen/);
  assert.equal(Focus.libraryModel(null).empty, true);
});

test("a drop asks for the connection only where the side takes the channel and a partner exists", () => {
  assert.deepEqual(Focus.dropPair(LIBRARY, "sender", "t/O-1"), { rowId: "t/O-1", colId: "a/O-2" });
  assert.deepEqual(Focus.dropPair(LIBRARY, "receiver", "a/O-4"), { rowId: "t/O-9", colId: "a/O-4" });
  assert.equal(Focus.dropPair(LIBRARY, "receiver", "t/O-1"), null);  // a button is no receiver here
  assert.equal(Focus.dropPair({ ...LIBRARY, candidates: { ...LIBRARY.candidates, partnerOfSenders: "" } }, "sender", "t/O-1"), null);  // nothing to link with
  for (const odd of [null, {}, 5]) assert.equal(Focus.dropPair(odd, "sender", "t/O-1"), null);
});

test("in English the counters, the summary, the kinds and the add panel texts are the ones of the code", () => {
  inEnglish(() => {
    const model = focusModel(payload());
    assert.equal(model.hiddenText, "47 more connections in the project are hidden");
    assert.equal(hiddenText(1), "1 more connection in the project is hidden");
    assert.equal(hiddenText(0), "No more connections in the project");
    assert.equal(model.summary, "2 senders, 1 receiver");
    assert.deepEqual([model.senders[0].kindLabel, model.receivers[0].kindLabel, model.senders[0].addressText], ["Sensor", "Actuator", "Address 1/0/10"]);
    assert.deepEqual(depthOptions(1).map((option) => option.label), ["1 level", "2 levels"]);
    assert.equal(candidateOptions([{ id: "a", name: "Aktor" }], 1, false).status, "1 free object to choose from");
    assert.equal(addPanelModel(null, "sender").unavailable, "The function is not loaded yet.");
    assert.equal(addPanelModel(model, "sender").title, "Add sender");
  });
});


