// Tests of the pure functions in web/static/logic-sim.js (simModel, sendersModel, casesModel, request bodies, texts).
// Plain `node --test`, no DOM: the view itself is checked in the browser against the demo server.
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Sim = require(fileURLToPath(new URL("logic-sim.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const E = CONTRACT.endpoints;
const { simModel, sendersModel, casesModel, runBody, caseBody, saveState, newCaseId, failureText, busTestModel, presets, shownValue, QUERY_MAX, sendersQuery } = Sim;

test("a simulation becomes ordered steps, the reactions and a summary", () => {
  const model = simModel(E["logic-sim.run"].example);
  assert.equal(model.state, "ready");
  assert.deepEqual(model.steps.map((step) => [step.t, step.tText]), [[0, "Schritt 1"], [1, "Schritt 2"]]);
  assert.equal(model.steps[0].text, "Taster, Switch A sendet „Ein“ auf 1/1/1");
  assert.deepEqual(model.reactions.map((reaction) => [reaction.label, reaction.value, reaction.ga]), [["Aktor, Channel", "Ein", "1/1/1"]]);
  assert.equal(model.summary, "1 Reaktion");
  assert.equal(simModel({ steps: E["logic-sim.run"].example.steps, reactions: [{ object_id: "a", value: "Ein" }, { object_id: "b", value: "Ein" }] }).summary, "2 Reaktionen");
});

test("nobody reacting is a ready state that says so, never an error", () => {
  const model = simModel({ steps: [{ t: 0, text: "x sendet", ga: "1/1/1" }, { t: 1, text: "Niemand empfängt den Wert.", ga: "1/1/1" }], reactions: [] });
  assert.deepEqual([model.state, model.summary], ["ready", "Keine Reaktion: niemand empfängt den Wert."]);
  assert.equal(model.reactions.length, 0);
});

test("an empty or broken answer is a state with a text and never throws", () => {
  assert.equal(simModel({ steps: [], reactions: [] }).state, "empty");
  assert.match(simModel({ steps: [], reactions: [] }).message, /Keine Schritte/);
  for (const odd of [undefined, null, {}, [], "x", { steps: "x" }, { reactions: [] }]) {
    const model = simModel(odd);
    assert.equal(model.state, "error", JSON.stringify(odd));
    assert.match(model.message, /nicht gelesen werden/);
  }
});

test("missing optional fields and odd entries are neutral", () => {
  const model = simModel({ steps: [{ t: 0, text: "Start", ga: "1/1/1" }, { t: "x" }, 5, { text: 7 }, { t: 2 }], reactions: [{ object_id: "a" }, null, { value: "x" }, { object_id: "b", value: 3 }] });
  assert.deepEqual(model.steps.map((step) => step.text), ["Start", "Schritt ohne Text", "Schritt ohne Text", "Schritt ohne Text"]);
  assert.deepEqual(model.reactions.map((reaction) => [reaction.objectId, reaction.label, reaction.value]), [["a", "Objekt a", "unbekannt"], ["b", "Objekt b", "unbekannt"]]);
  assert.ok(!/undefined|null|\[object/.test([...model.steps, ...model.reactions].flatMap((entry) => Object.values(entry)).filter((value) => typeof value === "string").join(" ")));
});

test("the senders become choices with room and address and a hint when the list is cut", () => {
  const model = sendersModel(E["logic-sim.senders"].example);
  assert.deepEqual([model.state, model.items.length, model.hint], ["ready", 1, ""]);
  assert.deepEqual(model.items[0], { id: "d956304dff2b56398d1da7d0929d43d1/O-1", label: "Taster, Switch A", hint: "EG › Küche · sendet auf 1/1/1" });
  assert.equal(sendersModel({ items: model.items.map((item) => ({ ...item, id: item.id })), total: 120 }).hint, "Es werden 1 von 120 angezeigt. Die Suche eingrenzen.");
  assert.equal(sendersModel({ items: [], total: 0 }).state, "empty");
  assert.match(sendersModel({ items: [], total: 0 }).message, /Kein sendendes Objekt gefunden/);
  assert.equal(sendersModel({ items: [{ id: "x" }, 5, {}], total: "many" }).items.length, 1);
  for (const odd of [undefined, null, {}, "x", { items: "x" }]) assert.equal(sendersModel(odd).state, "error", JSON.stringify(odd));
});

test("the cases show their result as text and count passed and deviating ones", () => {
  const list = [{ ...E["logic-sim.cases.list"].example[0] }, { id: "b".repeat(32), name: "Szene Kochen", stimulus: { sender_object_id: "s", value: "Ein" }, expect: [{ object_id: "o", value: "Ein" }, { object_id: "p", value: "Aus" }],
    result: { status: "deviation", detail: "Küche: Objekt keiner Wippe zugeordnet" } }, { id: "c".repeat(32), name: "Neu", result: { status: "later", detail: "" } }];
  const model = casesModel(list);
  assert.equal(model.state, "ready");
  assert.deepEqual(model.cases.map((item) => [item.name, item.status, item.statusText]), [["Küche an", "passed", "Bestanden"], ["Szene Kochen", "deviation", "Abweichung"], ["Neu", "unknown", "Ergebnis: later"]]);
  assert.equal(model.cases[1].detail, "Küche: Objekt keiner Wippe zugeordnet");
  assert.equal(model.cases[1].expectText, "2 Erwartungen");
  assert.equal(model.cases[0].expectText, "1 Erwartung");
  assert.equal(model.cases[0].stimulusText, "„Ein“ von Taster, Switch A");
  assert.deepEqual(model.cases[0].expectLines, ["Aktor, Channel: „Ein“"]);
  assert.equal(model.cases[1].stimulusText, "„Ein“ von s");
  assert.deepEqual(model.cases[1].expectLines, ["o: „Ein“", "p: „Aus“"]);
  assert.equal(model.summary, "1 bestanden, 1 mit Abweichung, 1 ohne bekanntes Ergebnis");
  assert.equal(casesModel([]).state, "empty");
  assert.match(casesModel([]).message, /Noch keine Testfälle/);
  for (const odd of [undefined, null, {}, "x"]) assert.equal(casesModel(odd).state, "error", JSON.stringify(odd));
  assert.deepEqual(casesModel([5, null, { id: 3 }]).cases.map((item) => item.name), ["Testfall ohne Namen"]);
});

test("the request bodies carry exactly what the contract asks for", () => {
  assert.deepEqual(runBody("d/O-1", " Ein "), { sender_object_id: "d/O-1", value: "Ein" });
  assert.deepEqual(runBody(undefined, 5), { sender_object_id: "", value: "" });
  const body = caseBody("  Küche  an ", { sender_object_id: "s", value: "Ein" }, [{ objectId: "o", value: "Ein" }, { objectId: "p", value: "Aus", label: "ignored" }, { value: "x" }]);
  assert.deepEqual(body, { name: "Küche an", stimulus: { sender_object_id: "s", value: "Ein" }, expect: [{ object_id: "o", value: "Ein" }, { object_id: "p", value: "Aus" }] });
  assert.deepEqual(Api.validateShape(E["logic-sim.cases.put"].request, body), []);
  assert.deepEqual(caseBody(null, null, null).expect, []);
});

test("saving needs a name of 1 to 80 characters and at least one reaction", () => {
  const reaction = [{ objectId: "o", value: "Ein" }];
  assert.deepEqual(saveState("Küche an", reaction), { allowed: true, reason: "" });
  assert.match(saveState("  ", reaction).reason, /Namen/);
  assert.match(saveState("x".repeat(81), reaction).reason, /80 Zeichen/);
  assert.match(saveState("Küche an", []).reason, /Reaktion/);
  assert.equal(saveState(undefined, undefined).allowed, false);
});

test("a new case id is 32 lowercase hex characters from the random source", () => {
  const bytes = Uint8Array.from({ length: 16 }, (_, index) => index * 17 + 1);
  assert.match(newCaseId((array) => { array.set(bytes); return array; }), /^[0-9a-f]{32}$/);
  assert.equal(newCaseId((array) => { array.fill(255); return array; }), "f".repeat(32));
  assert.match(newCaseId(), /^[0-9a-f]{32}$/);
});

test("the failure text is the server text or a German fallback", () => {
  assert.equal(failureText({ ok: false, status: 422, error: { message: "Objekt nicht gefunden." } }), "Objekt nicht gefunden.");
  assert.equal(failureText({ ok: false, status: 409 }), "Der Projektstand hat sich geändert. Bitte neu laden.");
  for (const odd of [undefined, null, {}, { error: {} }]) assert.match(failureText(odd), /fehlgeschlagen/);
});

test("the bus test switch stays off without a gateway in the released network and says why", () => {
  for (const gate of [undefined, null, {}, "x", { allowed: false }, { allowed: "yes" }, { allowed: false, reason: "  " }]) {
    const bus = busTestModel(gate);
    assert.deepEqual([bus.label, bus.disabled, bus.checked, bus.note], ["Am Bus testen", true, false, "Kein Gateway im freigegebenen Netz."], JSON.stringify(gate));
  }
  assert.equal(busTestModel({ allowed: false, reason: "Der Bus ist nicht verbunden." }).note, "Der Bus ist nicht verbunden.");
  assert.deepEqual(presets(), [{ value: "Ein", label: "Ein" }, { value: "Aus", label: "Aus" }]);
});

test("on and off are shown in the language of the interface and sent as the canonical words of the server", () => {
  inEnglish(() => {
    assert.deepEqual(presets().map((preset) => preset.label), ["On", "Off"]);
    assert.deepEqual(runBody("d/O-1", " on "), { sender_object_id: "d/O-1", value: "Ein" });
    assert.deepEqual(runBody("d/O-1", "Off"), { sender_object_id: "d/O-1", value: "Aus" });
    assert.deepEqual(runBody("d/O-1", "Ein"), { sender_object_id: "d/O-1", value: "Ein" });
    assert.deepEqual(runBody("d/O-1", "42 %"), { sender_object_id: "d/O-1", value: "42 %" });
    const body = caseBody("Licht", { sender_object_id: "s", value: "On" }, [{ objectId: "o", value: "Off" }]);
    assert.deepEqual([body.stimulus.value, body.expect[0].value], ["Ein", "Aus"]);
    assert.equal(shownValue("Ein"), "On");
    assert.equal(shownValue("21 °C"), "21 °C");
  });
  assert.equal(shownValue("Ein"), "Ein");
});

test("the bus test switch opens only for an open gate and then names the one telegram", () => {
  const bus = busTestModel({ allowed: true, gateway: "10.10.4.2", reason: "" });
  assert.deepEqual([bus.label, bus.disabled, bus.checked], ["Am Bus testen", false, false]);
  assert.match(bus.note, /genau ein Telegramm/);
  assert.match(bus.note, /10\.10\.4\.2/);
  assert.ok(!/undefined|null|\[object/.test(bus.note));
  assert.equal(busTestModel({ allowed: true }).disabled, false); // the gateway name is only decoration in the note
});

test("a case without names falls back to the ids and an odd expectation is skipped", () => {
  const item = casesModel([{ id: "x", name: "N", stimulus: { sender_object_id: "s/O-1", value: "Ein" }, expect: [{ object_id: "o/O-2", value: "Aus", label: "  " }, 5, {}, { object_id: "p", label: "Aktor" }],
    stimulus_label: " " }]).cases[0];
  assert.equal(item.stimulusText, "„Ein“ von s/O-1");
  assert.deepEqual(item.expectLines, ["o/O-2: „Aus“", "Aktor: „unbekannt“"]);
  assert.equal(item.expectText, "4 Erwartungen");
});

test("a reaction of a function links to its focus view, one without a function does not", () => {
  const model = simModel({ steps: [{ t: 0, text: "x", ga: "1/0/10" }], reactions: [
    { object_id: "a", value: "Ein", ga: "1/0/10", function_id: "abc" }, { object_id: "b", value: "Ein", ga: "1/1/1", function_id: null },
    { object_id: "c", value: "Ein", function_id: "a b/c" }] });
  assert.deepEqual(model.reactions.map((reaction) => reaction.focusHref), ["#focus/abc", null, "#focus/a%20b%2Fc"]);
});

test("the sender query carries the words and the room only when they are set", () => {
  assert.deepEqual(sendersQuery("  wippe   küche ", ""), { q: "wippe küche" });
  assert.deepEqual(sendersQuery("", "R-1"), { space: "R-1" });
  assert.deepEqual(sendersQuery("taste", "R-1"), { q: "taste", space: "R-1" });
  assert.deepEqual(sendersQuery(null, null), {});
});

test("in English the steps, the counts, the summary and the messages are the ones of the code", () => {
  inEnglish(() => {
    const model = simModel(E["logic-sim.run"].example);
    assert.deepEqual(model.steps.map((step) => step.tText), ["Step 1", "Step 2"]);
    assert.equal(model.summary, "1 reaction");
    assert.equal(simModel({ steps: [{ t: 0, text: "x", ga: "1/1/1" }], reactions: [] }).summary, "No reaction: nobody receives the value.");
    const list = [{ id: "b".repeat(32), name: "Szene", stimulus: { sender_object_id: "s", value: "Ein" }, expect: [{ object_id: "o", value: "Ein" }, { object_id: "p", value: "Aus" }], result: { status: "deviation", detail: "" } },
      { id: "c".repeat(32), name: "Neu", result: { status: "later", detail: "" } }];
    const cases = casesModel(list);
    assert.deepEqual([cases.cases[0].statusText, cases.cases[0].expectText, cases.cases[0].stimulusText], ["Deviation", "2 expectations", "“On” from s"]);
    assert.deepEqual(cases.cases[0].expectLines, ["o: “On”", "p: “Off”"]);
    assert.equal(cases.summary, "1 with deviation, 1 without known result");
    assert.equal(saveState("  ", []).reason, "Please enter a name.");
    assert.equal(busTestModel(undefined).label, "Test on the bus");
    assert.equal(busTestModel(null).note, "No gateway in the approved network.");
    assert.equal(failureText({ ok: false, status: 409 }), "The project status has changed. Please reload.");
  });
});

