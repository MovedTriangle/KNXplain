// Tests of the pure functions in web/static/parameters.js (parametersModel, hitView, statusText, groupTree, hasGroup,
// searchUrlParams, deviceChoices, failureText, ...). Plain `node --test`, no DOM: the view itself is checked in the browser.
import { GERMAN, inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Parameters = require(fileURLToPath(new URL("parameters.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const { parametersModel, hitView, statusText, levelCount, truncationText, groupTree, hasGroup, searchUrlParams, deviceChoices,
  failureText, sourceText, editPlan, discardPlan, sameRoomDevices, objectsView } = Parameters;

const ENTRY = CONTRACT.endpoints["parameters.search"];
const DEVICE = "e853ca55d7c359e0963e1b093bc4ecef";
const hit = (extra = {}) => ({ id: "P1", path: ["Kanal A", "Ausgang"], label: "Einschaltverzögerung", std: "5", value: "30", changed: true,
  source: "gerät", visible: true, ...extra });
const answer = (extra = {}) => ({ hits: [hit()], hidden: 0, total: 1, truncated: false, levels: 1, notes: [],
  groups: [{ path: ["Kanal A", "Ausgang"], path_ids: ["CH-A", "PB-OUT"], count: 3, changed: 1 }], ...extra });

test("the contract example fits its shape and becomes a ready model", () => {
  assert.deepEqual(Api.validateShape(ENTRY.response, ENTRY.example), []);
  const model = parametersModel(ENTRY.example);
  assert.equal(model.state, "ready");
  assert.equal(model.hits.length, 1);
  assert.equal(model.hits[0].pathText, "Channel selection › Light channel 1");
  assert.equal(model.hiddenText, "12 weitere Parameter ausgeblendet, weil sie von der aktuellen Auswahl nicht gebraucht werden.");
});

test("an empty answer is the empty state with a German text, not an error", () => {
  const model = parametersModel(answer({ hits: [], total: 0, levels: 0, groups: [] }));
  assert.equal(model.state, "empty");
  assert.equal(model.message, "Keine Parameter gefunden.");
  assert.deepEqual(model.hits, []);
  assert.equal(model.status, "Keine Treffer");
});

test("an empty answer with hidden parameters says that the relevance filter holds them back", () => {
  const model = parametersModel(answer({ hits: [], total: 0, levels: 0, hidden: 4 }));
  assert.equal(model.state, "empty");
  assert.match(model.message, /ausgeblendet/);
  assert.equal(model.hiddenText, "4 weitere Parameter ausgeblendet, weil sie von der aktuellen Auswahl nicht gebraucht werden.");
});

test("a single hidden parameter uses the singular", () => {
  assert.equal(parametersModel(answer({ hidden: 1 })).hiddenText, "1 weiterer Parameter ausgeblendet, weil er von der aktuellen Auswahl nicht gebraucht wird.");
});

for (const [name, payload] of [["null", null], ["undefined", undefined], ["text", "kaputt"], ["number", 7], ["array", []], ["empty object", {}],
  ["hits is no list", { hits: "x" }], ["hits is an object", { hits: {} }]]) {
  test(`a broken answer (${name}) is an error model with a German text and never throws`, () => {
    const model = parametersModel(payload);
    assert.equal(model.state, "error");
    assert.equal(model.message, "Die Parameter konnten nicht gelesen werden.");
    assert.deepEqual(model.hits, []);
    assert.deepEqual(model.groups, []);
  });
}

test("missing optional fields fall back to defaults", () => {
  const model = parametersModel({ hits: [{ id: "P9" }] });
  assert.equal(model.state, "ready");
  const [only] = model.hits;
  assert.deepEqual([only.id, only.label, only.pathText, only.changed, only.visible, only.source], ["P9", "Unbenannter Parameter", "Allgemein", false, true, "unknown"]);
  assert.deepEqual([model.hidden, model.total, model.truncated, model.notes, model.groups], [0, 1, false, [], []]);
  assert.equal("changedTotal" in model, false);
});

test("odd entries inside the lists are skipped, odd numbers become defaults", () => {
  const model = parametersModel({ hits: [null, 5, "x", hit()], hidden: -3, total: "viele", levels: NaN, truncated: "ja", notes: ["Hinweis", 5, "", null],
    groups: [null, { path: [], path_ids: [], count: 2 }, { path: ["A", 5, ""], path_ids: ["a", 5, ""], count: "x", changed: -1 },
      { path: ["B"], path_ids: ["b"], count: 4, changed: 2 }, { path: ["Ohne Kennung"], count: 1 }] });
  assert.equal(model.hits.length, 1);
  assert.deepEqual([model.hidden, model.total, model.levels, model.truncated, model.notes], [0, 1, 1, false, ["Hinweis"]]);
  assert.deepEqual(model.groups, [{ path: ["A"], ids: ["a"], count: 0, changed: 0 }, { path: ["B"], ids: ["b"], count: 4, changed: 2 }]);
});

test("a group whose texts do not fit its ids shows the ids", () => {
  assert.deepEqual(parametersModel(answer({ groups: [{ path: ["A"], path_ids: ["a", "b"], count: 1, changed: 0 }] })).groups,
    [{ path: ["a", "b"], ids: ["a", "b"], count: 1, changed: 0 }]);
});

test("an unknown source value gets a neutral text, the known ones their wording", () => {
  assert.equal(hitView(hit({ source: "projekt" })).sourceText, "Herkunft unbekannt");
  assert.equal(hitView(hit({ source: 42 })).sourceText, "Herkunft unbekannt");
  assert.equal(sourceText("gerät"), "Gerät gelesen");
  assert.equal(sourceText("standard"), "Standard laut Hersteller");
  assert.equal(sourceText("entwurf"), "Entwurf");
  assert.equal(sourceText("abgeleitet"), "Aus gelesenen Werten abgeleitet");
  assert.equal(sourceText("ohne_wirkung"), "Standard laut Hersteller, ohne Wirkung auf das Gerät");
  assert.equal(sourceText("inaktiv"), "Im Gerät inaktiv");
  assert.equal(sourceText("toString"), "Herkunft unbekannt");
});

test("a hit shows path, label, standard, value, source and a text marker for a changed value", () => {
  const view = hitView(hit());
  assert.deepEqual([view.pathText, view.label, view.stdText, view.valueText, view.sourceText, view.changedText, view.hiddenText],
    ["Kanal A › Ausgang", "Einschaltverzögerung", "Standard: 5", "Wert: 30", "Gerät gelesen", "geändert", ""]);
  const same = hitView(hit({ changed: false, source: "standard", value: "5" }));
  assert.deepEqual([same.changedText, same.sourceText], ["", "Standard laut Hersteller"]);
});

test("a missing standard or value is said in words", () => {
  const view = hitView(hit({ std: "", value: "" }));
  assert.equal(view.stdText, "Standard: keiner angegeben");
  assert.equal(view.valueText, "Wert: leer");
});

test("a parameter the manufacturer does not show is marked in words", () => {
  assert.equal(hitView(hit({ visible: false })).hiddenText, "Für die aktuelle Auswahl nicht relevant");
});

test("hitView never throws on odd input", () => {
  for (const odd of [null, undefined, 3, "x", [], {}, { path: "x", label: 5, std: 7, value: {}, changed: "ja", source: null }]) {
    const view = hitView(odd);
    assert.equal(typeof view.label, "string");
    assert.ok(view.label.length > 0);
    assert.ok(Array.isArray(view.path));
  }
});

test("the status text counts hits and levels with the right plural", () => {
  assert.equal(statusText(3, 3, 0, false), "3 Treffer in 3 Ebenen");
  assert.equal(statusText(1, 1, 0, false), "1 Treffer in 1 Ebene");
  assert.equal(statusText(0, 0, 0, false), "Keine Treffer");
  assert.equal(statusText(2, 1, 5, false), "2 Treffer in 1 Ebene · 5 ausgeblendet");
  assert.equal(statusText(300, 2, 0, true), "300 Treffer in 2 Ebenen · Liste gekürzt");
  assert.equal(statusText(2, 1, 0, false, "Kanal A"), "2 Treffer in 1 Ebene in „Kanal A“");
  assert.equal(statusText("x", undefined, null, "y"), "Keine Treffer");
});

test("levelCount counts the distinct path depths", () => {
  assert.equal(levelCount([{ path: ["A"] }, { path: ["A", "B"] }, { path: ["C", "D"] }]), 2);
  assert.equal(levelCount([]), 0);
  assert.equal(levelCount(null), 0);
});

test("the truncation note names the shown and the total number", () => {
  assert.equal(truncationText(200, 513), "Es werden 200 von 513 angezeigt. Suche eingrenzen.");
  assert.equal(truncationText(200, 200), "");
  assert.equal(truncationText("x", "y"), "");
  assert.equal(parametersModel(answer({ truncated: true, total: 513, hits: Array.from({ length: 200 }, (_, i) => hit({ id: `P${i}` })) })).truncatedText,
    "Es werden 200 von 513 angezeigt. Suche eingrenzen.");
});

const GROUPS = [{ path: ["Kanal A", "Ausgang"], path_ids: ["CH-A", "PB-OUT"], count: 3, changed: 1 },
  { path: ["Kanal A", "Zeiten"], path_ids: ["CH-A", "PB-TIME"], count: 2, changed: 0 }, { path: ["Verhalten"], path_ids: ["PB-BEH"], count: 1, changed: 1 }];

test("the group tree has the device as root, the first level with summed counts and the second level below", () => {
  const tree = groupTree(GROUPS, "Aktor Küche");
  assert.deepEqual([tree.label, tree.path, tree.count, tree.changed], ["Aktor Küche", [], 6, 2]);
  assert.deepEqual(tree.children.map((c) => [c.label, c.count, c.changed, c.path]), [["Kanal A", 5, 1, ["CH-A"]], ["Verhalten", 1, 1, ["PB-BEH"]]]);
  assert.deepEqual(tree.children[0].children.map((c) => [c.label, c.count, c.changed, c.path]),
    [["Ausgang", 3, 1, ["CH-A", "PB-OUT"]], ["Zeiten", 2, 0, ["CH-A", "PB-TIME"]]]);
  assert.deepEqual(tree.children[1].children, []);
});

test("the tree, the labels and the copy targets also read the groups of the model, as the view passes them", () => {
  const groups = parametersModel(answer({ groups: GROUPS })).groups;
  assert.deepEqual(groupTree(groups, "Aktor").children.map((c) => c.path), [["CH-A"], ["PB-BEH"]]);
  assert.deepEqual(Parameters.groupLabels(groups, ["CH-A", "PB-OUT"]), ["Kanal A", "Ausgang"]);
  assert.deepEqual(Parameters.channelTargets(groups, ["CH-A", "PB-OUT"]).map((t) => t.path), [["CH-A", "PB-TIME"]]);
});

test("two groups with the same text and different ids stay two nodes", () => {
  const twins = [{ path: ["Zeiten"], path_ids: ["PB-1"], count: 1, changed: 0 }, { path: ["Zeiten"], path_ids: ["PB-2"], count: 2, changed: 0 }];
  assert.deepEqual(groupTree(twins, "Aktor").children.map((c) => [c.label, c.path, c.count]), [["Zeiten", ["PB-1"], 1], ["Zeiten", ["PB-2"], 2]]);
});

test("the request sends the ids of the chosen node, the texts are only shown", () => {
  const twins = [{ path: ["Zeiten"], path_ids: ["PB-1"], count: 1, changed: 0 }, { path: ["Zeiten"], path_ids: ["PB-2"], count: 2, changed: 0 }];
  const second = groupTree(twins, "Aktor").children[1];
  assert.deepEqual(searchUrlParams({ deviceId: DEVICE, group: second.path }).group, ["PB-2"]);
  assert.deepEqual(Parameters.groupLabels(GROUPS, ["CH-A", "PB-TIME"]), ["Kanal A", "Zeiten"]);
  assert.deepEqual(Parameters.groupLabels(GROUPS, ["CH-A"]), ["Kanal A"]);
  assert.deepEqual(Parameters.groupLabels(GROUPS, ["unbekannt"]), ["unbekannt"]);
  assert.deepEqual(Parameters.groupLabels(null, []), []);
});

test("a tree node has a badge text and a label for assistive technology", () => {
  const node = groupTree(GROUPS, "Aktor").children[0];
  assert.equal(node.badge, "1 geändert");
  assert.equal(node.ariaLabel, "Kanal A, 5 Parameter, 1 geändert");
  const quiet = groupTree(GROUPS, "Aktor").children[0].children[1];
  assert.equal(quiet.badge, "");
  assert.equal(quiet.ariaLabel, "Zeiten, 2 Parameter");
  assert.equal(groupTree([{ path: ["X"], path_ids: ["x"], count: 1, changed: 0 }], "").children[0].ariaLabel, "X, 1 Parameter");
});

test("the tree of nothing is the root alone, a missing device name becomes Gerät", () => {
  for (const odd of [[], null, undefined, "x", [null, 3]]) {
    const tree = groupTree(odd, "  ");
    assert.deepEqual([tree.label, tree.count, tree.children], ["Gerät", 0, []]);
  }
});

test("hasGroup finds a path in the tree, the root path always exists", () => {
  const tree = groupTree(GROUPS, "Aktor");
  assert.equal(hasGroup(tree, []), true);
  assert.equal(hasGroup(tree, ["CH-A"]), true);
  assert.equal(hasGroup(tree, ["CH-A", "PB-TIME"]), true);
  assert.equal(hasGroup(tree, ["CH-B"]), false);
  assert.equal(hasGroup(tree, ["CH-A", "PB-TIME", "Tief"]), false);
  assert.equal(hasGroup(tree, ["Kanal A"]), false);  // a text is no key
  assert.equal(hasGroup(null, ["CH-A"]), false);
});

test("the request parameters leave out a blank q and always name both filters", () => {
  assert.deepEqual(searchUrlParams({ deviceId: DEVICE, q: "", onlyChanged: false, onlyRelevant: true }), { address: DEVICE, changed: "false", relevant: "true" });
  assert.deepEqual(searchUrlParams({ deviceId: DEVICE, q: "  \t ", onlyChanged: true, onlyRelevant: false }), { address: DEVICE, changed: "true", relevant: "false" });
  assert.deepEqual(searchUrlParams({ deviceId: DEVICE, q: "  Verzögerung  Kanal ", onlyChanged: false, onlyRelevant: true }),
    { address: DEVICE, q: "Verzögerung Kanal", changed: "false", relevant: "true" });
  assert.deepEqual(searchUrlParams({}), { address: "", changed: "false", relevant: "true" });
  assert.deepEqual(searchUrlParams(null), { address: "", changed: "false", relevant: "true" });
});

test("a chosen group is sent as a list of path parts, no group sends nothing", () => {
  const base = { deviceId: DEVICE, q: "", onlyChanged: false, onlyRelevant: true };
  assert.deepEqual(searchUrlParams({ ...base, group: ["Kanal A", "Ausgang"] }), { address: DEVICE, group: ["Kanal A", "Ausgang"], changed: "false", relevant: "true" });
  assert.deepEqual(searchUrlParams({ ...base, group: [] }), { address: DEVICE, changed: "false", relevant: "true" });
  for (const odd of [undefined, null, "Kanal A", 5, {}, [null, "", "  ", 3]]) assert.ok(!("group" in searchUrlParams({ ...base, group: odd })), String(odd));
  assert.deepEqual(searchUrlParams({ ...base, group: [" Kanal A ", "", "B"] }).group, ["Kanal A", "B"]);
});

test("the request parameters are the ones the contract names", () => {
  const params = searchUrlParams({ deviceId: DEVICE, q: "x", onlyChanged: true, onlyRelevant: false, group: ["A"] });
  assert.deepEqual(Object.keys(params).sort(), ["address", "changed", "group", "q", "relevant"]);
  assert.deepEqual(Object.keys(ENTRY.params), ["address"]);
  assert.ok(ENTRY.path.includes("{address}"));
});

const DEVICES = [
  { id: "b".repeat(32), address: "1.1.2", name: "Taster Bad", hardware: "Taster 4-fach", location: ["EG", "Bad"] },
  { id: "a".repeat(32), address: "1.1.1", name: "Aktor Küche", hardware: "Schaltaktor", location: ["EG", "Küche"] },
  { id: "c".repeat(32), name: null, hardware: "Dimmaktor", location: [] },
  { id: "d".repeat(32), name: "Fußbodenheizung", hardware: null },
  { name: "ohne Kennung" }, null, 5,
];

test("the device choices are sorted by name and show name with the room path", () => {
  const choices = deviceChoices(DEVICES, "");
  assert.deepEqual(choices.map((c) => c.label), ["Aktor Küche", "Dimmaktor", "Fußbodenheizung", "Taster Bad"]);
  assert.equal(choices[0].hint, "EG › Küche · Schaltaktor");
  assert.equal(choices[0].id, "a".repeat(32));
  assert.equal(choices[0].href, `#parameters/${"a".repeat(32)}`);
  assert.equal(choices[1].hint, "");
});

test("the device filter ignores case and umlauts and needs every word", () => {
  assert.deepEqual(deviceChoices(DEVICES, "KUCHE").map((c) => c.label), ["Aktor Küche"]);
  assert.deepEqual(deviceChoices(DEVICES, "fussboden").map((c) => c.label), ["Fußbodenheizung"]);
  assert.deepEqual(deviceChoices(DEVICES, "eg bad").map((c) => c.label), ["Taster Bad"]);
  assert.deepEqual(deviceChoices(DEVICES, "taster küche"), []);
  assert.deepEqual(deviceChoices(DEVICES, "4-fach").map((c) => c.label), ["Taster Bad"]);
});

test("the device filter does not search the individual address and never treats the text as a pattern", () => {
  assert.deepEqual(deviceChoices(DEVICES, "1.1.1"), []);
  assert.deepEqual(deviceChoices(DEVICES, ".*"), []);
  assert.deepEqual(deviceChoices(DEVICES, "("), []);
});

test("device choices of odd input are an empty list", () => {
  for (const odd of [null, undefined, "x", 3, {}]) assert.deepEqual(deviceChoices(odd, "a"), []);
  assert.equal(deviceChoices(DEVICES, null).length, 4);
});

test("409 and 422 through Api.normalizeError give readable German text without raw JSON", () => {
  const busy = Api.normalizeError(409, { detail: "Ein Geräteauftrag läuft. Bitte anschließend neu laden." });
  assert.equal(failureText({ ok: false, status: 409, error: busy }), "Ein Geräteauftrag läuft. Bitte anschließend neu laden.");
  const missing = Api.normalizeError(422, { detail: "Für dieses Gerät ist keine auswertbare Applikation hinterlegt." });
  assert.equal(failureText({ ok: false, status: 422, error: missing }), "Für dieses Gerät ist keine auswertbare Applikation hinterlegt.");
  const list = Api.normalizeError(422, { detail: [{ loc: ["query", "relevant"], msg: "Input should be a valid boolean" }] });
  const text = failureText({ ok: false, status: 422, error: list });
  assert.ok(text.length > 0 && !text.includes("[object") && !text.includes("{"), text);
  const gone = Api.normalizeError(404, { detail: "Gerät nicht gefunden." });
  assert.equal(failureText({ ok: false, status: 404, error: gone }), "Gerät nicht gefunden.");
});

test("a 409 without a text and odd failures still give a readable message", () => {
  assert.match(failureText({ ok: false, status: 409, error: { message: "" } }), /neu laden/);
  assert.equal(failureText({ ok: false, status: 500, error: {} }), "Die Parameter konnten nicht geladen werden.");
  for (const odd of [null, undefined, "x", {}, { error: null }, { error: { message: 5 } }]) assert.equal(failureText(odd), "Die Parameter konnten nicht geladen werden.");
});

// --- intents, channel copy and the configuration draft (Task 7b) ----------------------------------------------------

const { intentView, proposalView, channelTargets, mergeDraft, intentsUrlParams, intentRequest, copyRequest, draftRequest,
  draftFailureText } = Parameters;
const INTENTS = CONTRACT.endpoints["parameters.intents"];
const PROPOSAL = CONTRACT.endpoints["parameters.intent"];
const COPY = CONTRACT.endpoints["parameters.copy"];
const LIGHT = ["Channel selection", "Light channel 1"];
const change = (extra = {}) => ({ id: "P1", label: "Funktion", path: ["Wippe 1"], from: "Schalten", to: "Dimmen", ...extra });
const proposal = (extra = {}) => ({ values: { P1: "1" }, changes: [change()], removed: [], kept: [], skipped: [], notes: [], ...extra });

test("the intents of the contract example become a radio group with the manufacturer texts and the current value checked", () => {
  assert.deepEqual(Api.validateShape(INTENTS.response, INTENTS.example), []);
  const view = intentView(INTENTS.example);
  assert.equal(view.state, "ready");
  assert.equal(view.legend, "Was soll dieser Kanal tun?");
  assert.deepEqual(view.options.map((o) => [o.label, o.checked]), [["not active", false], ["active", true]]);
  assert.equal(view.parameterId, "M-0083_A-006E-43-AEDC_P-138_R-256");
  assert.equal(view.hint, "Auswahl des Herstellerparameters „Light channel 1“");
});

test("a channel without intents says so, a broken answer is an error state, odd options are left out", () => {
  const none = intentView({ parameter: null, current: null, options: [], notes: [] });
  assert.equal(none.state, "empty");
  assert.equal(none.message, "Für diesen Kanal bietet die Produktdatei keine Absicht an.");
  for (const broken of [null, undefined, "x", [], { options: "nope" }]) assert.equal(intentView(broken).state, "error", String(broken));
  const odd = intentView({ options: [{ parameter_id: "P", value: "1", label: "Ein" }, { value: 2 }, null, { parameter_id: "Q", value: "3", label: "fremd" }] });
  assert.deepEqual(odd.options.map((o) => o.label), ["Ein"]);
  assert.equal(odd.hint, "");
  assert.equal(intentView({ options: [{ parameter_id: "P", value: "1", label: "  " }] }).options[0].label, "1");
});

test("the proposal counts its changes from the list, never from a constant", () => {
  assert.deepEqual(Api.validateShape(PROPOSAL.response, PROPOSAL.example), []);
  assert.equal(proposalView(PROPOSAL.example).countText, "1 Parameter");
  const twelve = proposalView(proposal({ changes: Array.from({ length: 12 }, (_, i) => change({ id: `P${i}` })) }));
  assert.equal(twelve.count, 12);
  assert.equal(twelve.heading, "Vorschlag: 12 Parameter");
  assert.equal(twelve.changes[0].text, "Funktion: Schalten → Dimmen");
});

test("a default taken over reads as such, kept changes are marked, removed and skipped entries carry their reason", () => {
  const view = proposalView(proposal({ changes: [change({ from: "5", to: "5", label: "Dimmzeit" })],
    kept: [{ id: "K", label: "Dimmschritt", value: "Aus" }], removed: [{ id: "R", label: "Einschaltverzögerung" }],
    skipped: [{ id: "S", label: "Lamelle", reason: "Lamelle: erwartet wird eine ganze Zahl von 1 bis 10." }] }));
  assert.equal(view.changes[0].text, "Dimmzeit: 5 (Standard laut Hersteller übernommen)");
  assert.equal(view.keptNote, "Eigene Änderungen bleiben erhalten und werden markiert.");
  assert.deepEqual(view.kept, [{ text: "Dimmschritt: Aus", mark: "eigene Änderung, bleibt erhalten" }]);
  assert.deepEqual(view.removed.map((r) => r.text), ["Einschaltverzögerung: wird aus dem Entwurf entfernt, weil der Parameter dann ausgeblendet ist."]);
  assert.deepEqual(view.skipped.map((s) => s.text), ["Lamelle: Lamelle: erwartet wird eine ganze Zahl von 1 bis 10."]);
  assert.deepEqual(view.removedIds, ["R"]);
});

test("an empty proposal cannot be taken over and says why", () => {
  const view = proposalView({ values: {}, changes: [], removed: [], kept: [], skipped: [], notes: ["Der Kanal ist bereits so eingestellt."] });
  assert.equal(view.state, "empty");
  assert.equal(view.canTake, false);
  assert.equal(view.message, "Der Vorschlag ändert keinen Parameter.");
  assert.deepEqual(view.notes, ["Der Kanal ist bereits so eingestellt."]);
  assert.equal(proposalView(proposal()).canTake, true);
});

test("odd or broken proposals never throw: missing fields default, unknown values read neutral", () => {
  for (const broken of [null, undefined, 5, "x", [], { changes: "nope" }]) {
    const view = proposalView(broken);
    assert.equal(view.state, "error");
    assert.equal(view.canTake, false);
    assert.equal(view.message, "Der Vorschlag konnte nicht gelesen werden.");
  }
  const sparse = proposalView({ changes: [{ id: "P", label: "X", from: 3, to: null }, null, "x"], values: { P: "1", Q: 2 } });
  assert.equal(sparse.count, 1);
  assert.equal(sparse.changes[0].text, "X: unbekannt → unbekannt");
  assert.deepEqual(sparse.values, { P: "1" });
  assert.deepEqual([sparse.kept, sparse.removed, sparse.skipped, sparse.notes], [[], [], [], []]);
  assert.equal(proposalView({ changes: [{ id: "P", from: "", to: "a" }], values: { P: "a" } }).changes[0].text, "Unbenannter Parameter: leer → a");
});

test("the copy example of the contract lists the skipped delay with its reason", () => {
  assert.deepEqual(Api.validateShape(COPY.response, COPY.example), []);
  const view = proposalView(COPY.example);
  assert.equal(view.state, "empty");
  assert.match(view.skipped[0].text, /^Follow-up time Day: Verzögerung/);
});

test("the copy targets are the other tree groups at the same depth below the same parent", () => {
  const g = (path, ids) => ({ path, path_ids: ids, count: 1, changed: 0 });
  const groups = [g(["Channel A"], ["CA"]), g(["Channel B", "Switching"], ["CB", "SB"]), g(["Channel C", "Staircase"], ["CC", "SC"]),
    g(["Channel A", "Switching"], ["CA", "SA"]), g(["General"], ["GEN"])];
  const targets = channelTargets(groups, ["CA"]);
  assert.deepEqual(targets.map((t) => [t.label, t.path, t.pathText]), [["Channel B", ["CB"], "Channel B"], ["Channel C", ["CC"], "Channel C"], ["General", ["GEN"], "General"]]);
  assert.deepEqual(channelTargets(groups, ["CB", "SB"]).map((t) => t.pathText), []);
  const twins = [g(["K", "A"], ["k", "a"]), g(["K", "B"], ["k", "b"]), g(["L", "C"], ["l", "c"])];
  assert.deepEqual(channelTargets(twins, ["k", "a"]).map((t) => [t.path, t.pathText]), [[["k", "b"], "K › B"]]);
  assert.deepEqual(channelTargets(null, ["k"]), []);
  assert.deepEqual(channelTargets(twins, []), []);
  assert.deepEqual(channelTargets([{ path: "x" }, null, { path: [] }, { path: ["K"] }], ["k"]), []);
});

test("the new draft is the saved draft without the removed values, then the proposal", () => {
  const merged = mergeDraft({ A: "1", B: "2", C: 3 }, proposal({ values: { B: "5", D: "4" }, removed: [{ id: "A", label: "x" }] }));
  assert.deepEqual(merged, { B: "5", D: "4" });
  assert.deepEqual(mergeDraft(null, null), {});
  assert.deepEqual(mergeDraft({ A: "1" }, { values: "x", removed: "y" }), { A: "1" });
});

test("the request bodies fit the contract", () => {
  const intent = intentRequest(LIGHT, { parameter_id: "P", value: "0", label: "x" });
  assert.deepEqual(intent, { channel: LIGHT, parameter_id: "P", value: "0" });
  assert.deepEqual(Api.validateShape(PROPOSAL.request, intent), []);
  const copy = copyRequest(LIGHT, [["General setting"], [], "x"], "ja");
  assert.deepEqual(copy, { source: LIGHT, targets: [["General setting"]], include_delays: false });
  assert.deepEqual(Api.validateShape(COPY.request, copy), []);
  assert.equal(copyRequest(LIGHT, [["A"]], true).include_delays, true);
  const draft = draftRequest("abc", { P: "1" }, { SEL: "2" });
  assert.deepEqual(draft, { fingerprint: "abc", parameters: { P: "1" }, download_options: { SEL: "2" } });
  assert.deepEqual(Api.validateShape(CONTRACT.endpoints["configuration.put"].request, draft), []);
  assert.deepEqual(draftRequest(null, null), { fingerprint: "", parameters: {}, download_options: {} });
  assert.deepEqual(intentsUrlParams(DEVICE, LIGHT), { address: DEVICE, channel: LIGHT });
  assert.deepEqual(intentRequest(null, null), { channel: [], parameter_id: "", value: "" });
});

// --- fix round 1: download options, pending drafts, the basis of a proposal, stale inputs ---------------------------

const { takePlan, afterInputChange } = Parameters;
const FINGERPRINT = "f".repeat(64);
const fresh = (extra = {}) => ({ fingerprint: FINGERPRINT, proposals: { A: "1" }, download_options: { SEL: "2" }, pending_address_proposal: null, ...extra });
const based = (extra = {}) => proposal({ fingerprint: FINGERPRINT, draft: { parameters: { A: "1" }, download_options: { SEL: "2" } }, ...extra });

test("taking a proposal keeps the saved download options and uses the proposal's fingerprint", () => {
  const plan = takePlan(fresh(), based());
  assert.equal(plan.ok, true);
  assert.deepEqual(plan.body, { fingerprint: FINGERPRINT, parameters: { A: "1", P1: "1" }, download_options: { SEL: "2" } });
  assert.deepEqual(Api.validateShape(CONTRACT.endpoints["configuration.put"].request, plan.body), []);
});

test("a retained draft after an address change or for review is never saved over", () => {
  const plan = takePlan(fresh({ pending_address_proposal: { parameters: { B: "3" }, review_required: true }, proposals: {} }), based());
  assert.equal(plan.ok, false);
  assert.match(plan.message, /zurückgehaltener Konfigurationsentwurf/);
});

test("a changed fingerprint or a changed draft between computing and taking asks to compute again", () => {
  const changed = "Die Daten haben sich geändert. Bitte den Vorschlag neu berechnen.";
  for (const [current, label] of [[fresh({ fingerprint: "0".repeat(64) }), "fingerprint"], [fresh({ proposals: { A: "9" } }), "draft value"],
    [fresh({ proposals: { A: "1", B: "2" } }), "draft key"], [fresh({ download_options: {} }), "options"]]) {
    const plan = takePlan(current, based());
    assert.deepEqual([plan.ok, plan.message, plan.clear], [false, changed, true], label);
  }
  for (const odd of [based({ fingerprint: undefined }), based({ draft: null }), null]) assert.equal(takePlan(fresh(), odd).ok, false);
  assert.equal(takePlan(null, based()).ok, false);
});

test("a removed entry reads with its reason and a proposal that only resets can be taken", () => {
  const view = proposalView(proposal({ values: {}, changes: [], removed: [{ id: "R", label: "Schaltbefehl", reason: "wird auf den Gerätewert zurückgesetzt." }] }));
  assert.deepEqual(view.removed.map((r) => r.text), ["Schaltbefehl: wird auf den Gerätewert zurückgesetzt."]);
  assert.equal(view.canTake, true);
});

test("any change of the inputs clears a computed proposal", () => {
  assert.deepEqual(afterInputChange(proposalView(proposal())), { clear: true, status: "Auswahl geändert. Bitte den Vorschlag neu berechnen." });
  assert.deepEqual(afterInputChange(null), { clear: false, status: "" });
  assert.equal(afterInputChange(proposalView(null)).clear, true);
});

test("a refused draft save reads German with the reason, 409 and 422 included", () => {
  const stale = Api.normalizeError(422, { detail: "Projekt, Produktdatei oder gespeicherte Auslesung wurde geändert. Bitte die Geräteseite neu laden und erneut prüfen." });
  assert.equal(draftFailureText({ ok: false, status: 422, error: stale }),
    "Nicht im Entwurf gespeichert: Projekt, Produktdatei oder gespeicherte Auslesung wurde geändert. Bitte die Geräteseite neu laden und erneut prüfen.");
  const busy = Api.normalizeError(409, { detail: "Zuerst den laufenden oder ungeklärten Geräteauftrag abschließen." });
  assert.equal(draftFailureText({ ok: false, status: 409, error: busy }), "Nicht im Entwurf gespeichert: Zuerst den laufenden oder ungeklärten Geräteauftrag abschließen.");
  const list = Api.normalizeError(422, { detail: [{ loc: ["body", "parameters"], msg: "Input should be a valid dictionary" }] });
  assert.ok(!draftFailureText({ ok: false, status: 422, error: list }).includes("[object"));
  assert.match(draftFailureText({ ok: false, status: 409, error: { message: "" } }), /neu laden/);
  assert.equal(draftFailureText(null), "Nicht im Entwurf gespeichert: Die Parameter konnten nicht geladen werden.");
});

// --- editing a value in a hit (board 2) ---

test("a hit with an enum offers a select, a number a number field and a read only row nothing", () => {
  const enumHit = hitView({ id: "P", label: "Betriebsart", edit: { kind: "enum", raw: "1", options: [{ value: "0", text: "Aus" }, { value: "1", text: "Ein" }, 5, { text: "x" }] } });
  assert.deepEqual(enumHit.edit, { control: "select", kind: "enum", raw: "1", options: [{ value: "0", text: "Aus" }, { value: "1", text: "Ein" }], min: "", max: "", hint: "" });
  const number = hitView({ id: "P", edit: { kind: "integer", raw: "5", min: "0", max: "250" } });
  assert.deepEqual([number.edit.control, number.edit.raw, number.edit.hint], ["number", "5", "von 0 bis 250"]);
  assert.equal(hitView({ id: "P", edit: { kind: "duration", raw: "2" } }).edit.control, "number");
  assert.equal(hitView({ id: "P", edit: { kind: "text", raw: "Küche" } }).edit.control, "text");
  for (const odd of [null, undefined, {}, "x", 5, [], { kind: "unsupported", raw: "1" }, { kind: "integer" }, { kind: "enum", raw: "1", options: [] }, { kind: "enum", raw: "1" }]) {
    assert.equal(hitView({ id: "P", edit: odd }).edit, null, JSON.stringify(odd));
  }
  assert.equal(hitView(null).edit, null);
});

test("a value is saved into the draft: the saved draft plus the new value, with the options passed on", () => {
  const current = { fingerprint: "f1", proposals: { A: "1" }, download_options: { O: "x" }, pending_address_proposal: null };
  const plan = editPlan(current, { id: "B", edit: { raw: "5" } }, " 7 ");
  assert.deepEqual(plan, { ok: true, body: { fingerprint: "f1", parameters: { A: "1", B: "7" }, download_options: { O: "x" } } });
});

test("a value equal to the one shown is not saved again, an empty value is refused", () => {
  const current = { fingerprint: "f1", proposals: {}, download_options: {}, pending_address_proposal: null };
  assert.deepEqual(editPlan(current, { id: "B", edit: { raw: "5" } }, "5"), { ok: true, same: true });
  const empty = editPlan(current, { id: "B", edit: { raw: "5" } }, "  ");
  assert.deepEqual([empty.ok, empty.message], [false, "Bitte einen Wert eingeben."]);
  assert.equal(editPlan(current, { id: "B", edit: { raw: "5", kind: "text" } }, "  ").ok, true); // an empty text may be intended
});

test("the view of a text hit may be saved empty", () => {
  const current = { fingerprint: "f1", proposals: { T: "Flur" }, download_options: {}, pending_address_proposal: null };
  const view = hitView({ id: "T", source: "entwurf", edit: { kind: "text", raw: "Flur" } });
  assert.deepEqual(editPlan(current, view, ""), { ok: true, body: { fingerprint: "f1", parameters: { T: "" }, download_options: {} } });
  const number = hitView({ id: "N", edit: { kind: "integer", raw: "5" } });
  assert.equal(editPlan(current, number, "").ok, false);
});

test("a local hit is marked as not programmed", () => {
  const entry = { id: "T", local: true, edit: { kind: "text", raw: "" } };
  const label = "Local: saved only in the project";
  const local = hitView(entry);
  assert.equal(local.local, true);
  assert.equal(local.localText, GERMAN.catalog[label]);
  assert.equal(inEnglish(() => hitView(entry).localText), label);
  const device = hitView({ id: "N", edit: { kind: "integer", raw: "5" } });
  assert.deepEqual([device.local, device.localText], [false, ""]);
});

test("a draft change of one hit can be discarded and the rest of the draft stays", () => {
  const current = { fingerprint: "f1", proposals: { T: "Flur", A: "1" }, download_options: { O: "x" }, pending_address_proposal: null };
  const view = hitView({ id: "T", source: "entwurf", edit: { kind: "text", raw: "Flur" } });
  assert.equal(view.discardable, true);
  assert.deepEqual(discardPlan(current, view), { ok: true, body: { fingerprint: "f1", parameters: { A: "1" }, download_options: { O: "x" } } });
  assert.deepEqual(discardPlan({ ...current, proposals: { A: "1" } }, view), { ok: true, same: true });
  assert.equal(hitView({ id: "N", source: "gerät" }).discardable, false);
  assert.equal(discardPlan({ ...current, pending_address_proposal: { a: 1 } }, view).ok, false);
  assert.deepEqual([discardPlan(null, view).ok, discardPlan(null, view).clear], [false, true]);
  assert.equal(discardPlan(current, null).ok, false);
});

test("a retained draft is never saved over and a broken state asks to compute again", () => {
  const pending = editPlan({ fingerprint: "f", proposals: {}, download_options: {}, pending_address_proposal: { a: 1 } }, { id: "B", edit: { raw: "5" } }, "6");
  assert.equal(pending.ok, false);
  assert.match(pending.message, /zurückgehaltener Konfigurationsentwurf|zurückgehaltener Entwurf/);
  for (const odd of [null, undefined, "x", {}]) {
    const plan = editPlan(odd, { id: "B", edit: { raw: "5" } }, "6");
    assert.deepEqual([plan.ok, plan.clear], [false, true], JSON.stringify(odd));
  }
  assert.equal(editPlan({ fingerprint: "f", proposals: {} }, null, "6").ok, false);
  assert.equal(editPlan({ fingerprint: "f", proposals: {} }, { id: "B" }, "6").ok, false);
});

test("the other devices of the same room are listed by name with their link, the device itself is not", () => {
  const devices = [{ id: "a", name: "Taster 4-fach", location: ["Haus", "EG", "Küche"] }, { id: "b", name: "Schaltaktor 8-fach", location: ["Haus", "EG", "Küche"] },
    { id: "c", name: "Raumtemperaturregler", location: ["Haus", "EG", "Küche"] }, { id: "d", name: "Dimmaktor", location: ["Haus", "EG", "Bad"] }, { id: "e", name: "Ohne Raum" }, 5, null];
  const found = sameRoomDevices(devices, "a");
  assert.equal(found.room, "Küche");
  assert.deepEqual(found.items, [{ id: "c", label: "Raumtemperaturregler", href: "#parameters/c" }, { id: "b", label: "Schaltaktor 8-fach", href: "#parameters/b" }]);
  assert.deepEqual(sameRoomDevices(devices, "e"), { room: "", items: [] });
  assert.deepEqual(sameRoomDevices(devices, "unknown"), { room: "", items: [] });
  for (const odd of [undefined, null, "x", {}, []]) assert.deepEqual(sameRoomDevices(odd, "a"), { room: "", items: [] }, JSON.stringify(odd));
  assert.equal(sameRoomDevices([{ id: "x/y z", name: "N", location: ["R"] }, { id: "q", name: "M", location: ["R"] }], "q").items[0].href, "#parameters/x%2Fy%20z");
});

// --- the objects of a channel ("Objekte (automatisch)") ---

test("the objects of a channel become lines with their addresses or the reason they have none", () => {
  const view = objectsView({ objects: [{ number: 2, label: "Dimmen relativ", function: "Dimmen", present: true, addresses: [{ address: "1/2/21", name: "Dimmen Küche" }, { address: "1/2/22", name: "" }] },
    { number: 1, label: "Schalten", function: "Ein/Aus", present: true, addresses: [] }, { number: 3, label: "Status", function: "", present: false, addresses: [] }], notes: ["Hinweis"] });
  assert.equal(view.state, "ready");
  assert.deepEqual(view.items.map((item) => [item.number, item.label, item.addressText]), [[1, "Schalten", "noch nicht verknüpft"], [2, "Dimmen relativ", "1/2/21, 1/2/22"], [3, "Status", "im Projekt noch nicht angelegt"]]);
  assert.equal(view.items[1].title, "Dimmen relativ (Objekt 2)");
  assert.equal(view.heading, "Objekte (automatisch)");
  assert.deepEqual(view.notes, ["Hinweis"]);
  assert.equal(view.countText, "3 Objekte");
});

test("a channel without objects is an empty state with a text and an odd answer an error state", () => {
  const empty = objectsView({ objects: [], notes: [] });
  assert.deepEqual([empty.state, empty.message], ["empty", "Für diesen Kanal zeigt die Produktdatei keine Objekte."]);
  assert.equal(objectsView({ objects: [{ number: 1, label: "x", present: true, addresses: [] }] }).countText, "1 Objekt");
  for (const odd of [undefined, null, {}, [], "x", { objects: "x" }]) {
    const view = objectsView(odd);
    assert.equal(view.state, "error", JSON.stringify(odd));
    assert.match(view.message, /Die Objekte konnten nicht gelesen werden/);
  }
});

test("odd entries of the object list are skipped or neutral, never printed as undefined", () => {
  const view = objectsView({ objects: [5, null, {}, { number: "x" }, { number: 4 }, { number: 5, label: "  ", present: true, addresses: [{ address: 7 }, null, { address: "1/1/1" }] }] });
  assert.deepEqual(view.items.map((item) => [item.number, item.label, item.addressText]), [[4, "Objekt 4", "im Projekt noch nicht angelegt"], [5, "Objekt 5", "1/1/1"]]);
  assert.ok(!/undefined|null|\[object/.test(JSON.stringify(view.items.map((item) => [item.label, item.addressText, item.title]))));
});

test("the help of a parameter lists the hints of the product and the passages with a link to their page", () => {
  const { helpView } = Parameters;
  const view = helpView({ text: "Nachlaufzeit Tag", info_texts: ["Gilt nur im Automatikbetrieb."], manuals: 1,
    passages: [{ manual_id: "ab".repeat(32), manual: "SCN.pdf", page: 23, text: "… Nachlaufzeit Tag bestimmt …" }] });
  assert.equal(view.title, "Hilfe: Nachlaufzeit Tag");
  assert.deepEqual(view.infoTexts, ["Gilt nur im Automatikbetrieb."]);
  assert.deepEqual(view.passages.map((p) => [p.label, p.href, p.text]),
    [["SCN.pdf, Seite 23", `/api/project/manuals/${"ab".repeat(32)}/file#page=23`, "… Nachlaufzeit Tag bestimmt …"]]);
  assert.match(view.matchNote, /Textstellen/);
  const none = helpView({ text: "X", info_texts: [], passages: [], manuals: 0 });
  assert.equal(none.emptyText, "Keine Hinweise in den Produktdaten. Ein Handbuch (PDF) des Herstellers lässt sich unter Projekt → Produktdaten hinzufügen.");
  assert.match(helpView({ text: "X", info_texts: [], passages: [], manuals: 2 }).emptyText, /kommt in den 2 Handbüchern dieses Produkts nicht vor/);
  for (const odd of [undefined, null, {}, 5, "x"]) assert.doesNotThrow(() => helpView(odd));
});

test("a changed editable hit can go back to the default of the manufacturer", () => {
  const { defaultPlan } = Parameters;
  const current = { fingerprint: "f1", proposals: { A: "1" }, download_options: { O: "x" }, pending_address_proposal: null };
  const changed = hitView({ id: "N", changed: true, default_raw: "5", edit: { kind: "integer", raw: "30" } });
  assert.equal(changed.resettable, true);
  assert.deepEqual(defaultPlan(current, changed), { ok: true, body: { fingerprint: "f1", parameters: { A: "1", N: "5" }, download_options: { O: "x" } } });
  assert.equal(hitView({ id: "N", changed: false, default_raw: "5", edit: { kind: "integer", raw: "5" } }).resettable, false);
  assert.equal(hitView({ id: "N", changed: true, edit: { kind: "integer", raw: "30" } }).resettable, false);  // no default known
  assert.equal(hitView({ id: "N", changed: true, default_raw: "5" }).resettable, false);  // not editable
  assert.equal(defaultPlan(current, { ...changed, defaultRaw: "" }).ok, false);
  for (const odd of [undefined, null, {}, 5, "x"]) assert.doesNotThrow(() => defaultPlan(odd, odd));
});

test("in English the status, the sources, the groups, the proposal and the help are the texts of the code", () => {
  inEnglish(() => {
    assert.equal(statusText(2, 1, 5, true, "Channel A"), "2 hits in 1 level in “Channel A” · 5 hidden · List shortened");
    assert.equal(truncationText(100, 250), "Showing 100 of 250. Narrow the search.");
    assert.deepEqual(["gerät", "abgeleitet", "entwurf", "bogus"].map(sourceText), ["Read from the device", "Derived from read values", "Draft", "Source unknown"]);
    const view = hitView(hit({ path: [], std: "", value: " ", visible: false }));
    assert.deepEqual([view.pathText, view.stdText, view.valueText, view.changedText, view.hiddenText],
      ["General", "Default: none given", "Value: empty", "changed", "Not relevant for the current selection"]);
    assert.equal(groupTree([], "").ariaLabel, "Device, 0 parameters");
    assert.equal(failureText({ ok: false, status: 409, error: {} }), "The project status has changed. Please reload.");
    assert.equal(proposalView(proposal()).heading, "Proposal: 1 parameter");
    assert.equal(proposalView(proposal({ changes: [change({ from: "5", to: "5" })] })).changes[0].text, "Funktion: 5 (manufacturer default applied)");
    assert.equal(Parameters.helpView({ text: "X", info_texts: [], passages: [], manuals: 1 }).emptyText,
      "The parameter text does not appear in the manual of this product, and the product data contain no hints about it.");
    assert.equal(objectsView({ objects: [{ number: 2, present: false }, { number: 1, present: true, addresses: [] }] }).countText, "2 objects");
    assert.deepEqual(objectsView({ objects: [{ number: 2, present: false }] }).items.map((item) => [item.title, item.addressText]), [["Object 2 (object 2)", "not yet created in the project"]]);
    assert.equal(Parameters.draftFailureText({ ok: false, error: { message: "No." } }), "Not saved in the draft: No.");
  });
});



