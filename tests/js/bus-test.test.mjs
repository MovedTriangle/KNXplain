// Tests of the pure functions in web/static/bus-test.js (gatewayModel, formState, sendBody, sendModel, sendAction, failureText).
// Plain `node --test`, no DOM: the dialog itself is checked in the browser against the demo server (no bus there, nothing is sent).
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const BusTest = require(fileURLToPath(new URL("bus-test.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const ENTRY = CONTRACT.endpoints["bus-test.send"];
const { inGuard, gatewayModel, gateFromAnswer, formState, sendBody, sendModel, sendAction, failureText, dptState, RELEASED_DPTS, noGatewayText, valueChoices } = BusTest;
const NO_GATEWAY_TEXT = noGatewayText();

const OPEN = gatewayModel({ gateway: "10.10.4.2", available: true, connected: false }); // the send connects on demand
const FORM = { gateway: "10.10.4.2", address: "1/1/3", value: "Ein", confirm: "1/1/3", dpt: "1.001" };
const LIST = [{ address: "1/1/3", name: "Licht", dpt: "1.001" }, { address: "1/1/4", name: "Alarm", dpt: "1.005" }, { address: "1/1/5", name: "Ohne Typ", dpt: null },
  { address: "1/1/6", name: "Haupttyp", dpt: "1" }, { address: "1/1/7", name: "Boolesch", dpt: "1.002" }, { address: "1/1/8", name: "Aktivieren", dpt: "1.003" }];

test("the contract entry fits its own examples and the body the dialog builds", () => {
  assert.deepEqual(Api.validateShape(ENTRY.request, ENTRY.example_request), []);
  assert.deepEqual(Api.validateShape(ENTRY.response, ENTRY.example), []);
  assert.deepEqual(Api.validateShape(ENTRY.request, sendBody(FORM)), []);
  assert.equal(ENTRY.path, "/api/bus-test/send");
});

test("the guard is exactly 10.10.0.0/16", () => {
  for (const inside of ["10.10.0.0", "10.10.255.255", "10.10.4.2"]) assert.equal(inGuard(inside), true, inside);
  for (const outside of ["10.9.255.255", "10.11.0.0", "192.168.1.10", "10.10.4", "10.10.4.2.1", " 10.10.4.2", "10.10.4.256", "10.10.04.2", "::1", "10.10.4.x", "", null, undefined, 5, {}]) {
    assert.equal(inGuard(outside), false, String(outside));
  }
});

test("a gateway in the released network unlocks the test before a connection stands", () => {
  assert.deepEqual(OPEN, { allowed: true, gateway: "10.10.4.2", reason: "" });
});

test("no gateway, a gateway outside or an odd answer keeps it locked with the text of the plan", () => {
  assert.equal(NO_GATEWAY_TEXT, "Kein Gateway im freigegebenen Netz.");
  for (const payload of [{ gateway: null, connected: false }, { gateway: "192.168.1.10", connected: true }, { gateway: "10.11.0.0", connected: true }, {}, { connected: true }]) {
    const model = gatewayModel(payload);
    assert.deepEqual([model.allowed, model.reason], [false, NO_GATEWAY_TEXT], JSON.stringify(payload));
  }
});

test("a released gateway the server may not use and an unreadable answer stay locked with a text", () => {
  const offline = gatewayModel({ gateway: "10.10.4.2", available: false, connected: false });
  assert.deepEqual([offline.allowed, offline.gateway, offline.reason], [false, "10.10.4.2", "Der Bus ist für diesen Server nicht freigegeben."]);
  for (const odd of [undefined, null, [], "x", 3, { gateway: 5, available: "yes" }, { gateway: "10.10.4.2", available: "maybe" }]) {
    const model = gatewayModel(odd);
    assert.equal(model.allowed, false, String(odd));
    assert.match(model.reason, /\S/);
    assert.ok(!/undefined|null|\[object/.test(model.reason));
  }
});

test("the gate of an answer of the server: the status payload when it worked, the failure text when it did not", () => {
  assert.deepEqual(gateFromAnswer({ ok: true, status: 200, data: { gateway: "10.10.4.2", available: true, connected: false } }), OPEN);
  const failed = gateFromAnswer({ ok: false, status: 0, error: { message: "Server nicht erreichbar." } });
  assert.deepEqual([failed.allowed, failed.reason], [false, "Server nicht erreichbar."]);
  for (const odd of [undefined, null, {}, { ok: true }, { ok: true, data: 5 }, { ok: false }]) {
    const gate = gateFromAnswer(odd);
    assert.equal(gate.allowed, false, String(odd));
    assert.match(gate.reason, /\S/);
  }
});

test("the form is ready only when gateway, address, value and the retyped address are right", () => {
  assert.deepEqual(formState(FORM, OPEN), { allowed: true, reason: "" });
  assert.match(formState({ ...FORM, gateway: "10.10.9.9" }, OPEN).reason, /verbundene Gateway 10\.10\.4\.2/);
  assert.match(formState({ ...FORM, gateway: " " }, OPEN).reason, /Gateway/);
  assert.match(formState({ ...FORM, address: "1/1" }, OPEN).reason, /Gruppenadresse/);
  assert.match(formState({ ...FORM, address: "32/0/0", confirm: "32/0/0" }, OPEN).reason, /Gruppenadresse/);
  assert.match(formState({ ...FORM, value: "" }, OPEN).reason, /Wert/);
  assert.match(formState({ ...FORM, value: "abc" }, OPEN).reason, /Wert/);
  assert.match(formState({ ...FORM, confirm: "" }, OPEN).reason, /noch einmal/);
  assert.match(formState({ ...FORM, confirm: "1/1/4" }, OPEN).reason, /stimmt nicht/);
});

test("only DPT 1.001, 1.002 and 1.003 are released; every other type keeps the form closed", () => {
  assert.deepEqual(RELEASED_DPTS, ["1.001", "1.002", "1.003"]);
  for (const dpt of ["1.001", "1.002", "1.003"]) assert.equal(formState({ ...FORM, dpt }, OPEN).allowed, true, dpt);
  for (const dpt of ["1.005", "1.008", "1.009", "1.010", "1.011", "1.999", "1", "", "DPST-1-1", "5.001", undefined, null, 1.001]) {
    const state = formState({ ...FORM, dpt }, OPEN);
    assert.equal(state.allowed, false, String(dpt));
    assert.match(state.reason, /Datenpunkttyp/);
  }
});

test("the dialog shows the datapoint type of the chosen address and says when it is not released", () => {
  assert.deepEqual(dptState(LIST, "1/1/3"), { dpt: "1.001", released: true, text: "Datenpunkttyp: 1.001 (Schalten)" });
  assert.equal(dptState(LIST, "1/1/7").text, "Datenpunkttyp: 1.002 (Boolesch)");
  assert.equal(dptState(LIST, "1/1/8").text, "Datenpunkttyp: 1.003 (Aktivieren)");
  assert.equal(dptState(LIST, " 1/1/3 ").released, true);
  for (const [address, dpt] of [["1/1/4", "1.005"], ["1/1/6", "1"]]) {
    const state = dptState(LIST, address);
    assert.deepEqual([state.dpt, state.released], [dpt, false]);
    assert.match(state.text, new RegExp(`Datenpunkttyp: ${dpt.replace(".", "\\.")}\\. Nicht freigegeben`));
    assert.match(state.text, /1\.001 \(Schalten\), 1\.002 \(Boolesch\) und 1\.003 \(Aktivieren\)/);
  }
  assert.match(dptState(LIST, "1/1/5").text, /keiner zugewiesen/);
  assert.match(dptState(LIST, "9/9/9").text, /gehört nicht zum Projekt/);
  assert.match(dptState(LIST, "").text, /Gruppenadresse/);
});

test("an unreadable address list never releases anything and never prints undefined", () => {
  for (const odd of [undefined, null, {}, "x", 3, [null, 5, {}], [{ address: "1/1/3", dpt: 5 }]]) {
    const state = dptState(odd, "1/1/3");
    assert.deepEqual([state.dpt, state.released], ["", false], JSON.stringify(odd));
    assert.ok(state.text && !/undefined|null|\[object/.test(state.text));
  }
});

test("a locked gate wins over everything and a broken form never throws", () => {
  const locked = gatewayModel({ gateway: "192.168.1.10", connected: true });
  assert.deepEqual(formState(FORM, locked), { allowed: false, reason: NO_GATEWAY_TEXT });
  for (const odd of [undefined, null, {}, "x", { address: 5 }]) assert.equal(formState(odd, OPEN).allowed, false);
  assert.equal(formState(FORM, undefined).allowed, false);
});

test("the request body is the four trimmed texts the server expects and nothing else", () => {
  assert.deepEqual(sendBody({ gateway: " 10.10.4.2 ", address: " 1/1/3", value: "Aus ", confirm: "1/1/3 " }),
    { gateway: "10.10.4.2", group_address: "1/1/3", value: "Aus", confirmed_address: "1/1/3" });
  assert.deepEqual(sendBody(undefined), { gateway: "", group_address: "", value: "", confirmed_address: "" });
  assert.deepEqual(Object.keys(sendBody(FORM)).sort(), ["confirmed_address", "gateway", "group_address", "value"]);
});

test("the answer of the server becomes a confirmation text", () => {
  assert.deepEqual(sendModel({ sent: true, ga: "1/1/3", value: "Ein", dpt: "1.001" }), { state: "sent", message: "Gesendet: „Ein“ an 1/1/3 (DPT 1.001). Die Antwort erscheint im Monitor." });
  assert.equal(sendModel({ sent: true, ga: "1/1/3", value: "Ein" }).message, "Gesendet: „Ein“ an 1/1/3. Die Antwort erscheint im Monitor.");
});

test("the success text names Ein/Aus only for a released type", () => {
  const unexpected = sendModel({ sent: true, ga: "1/1/4", value: "Ein", dpt: "1.005" });
  assert.equal(unexpected.state, "sent");
  assert.ok(!/Ein|Aus/.test(unexpected.message));
  assert.match(unexpected.message, /1\.005.*nicht zu den freigegebenen/);
});

test("an empty answer, a missing optional field and an unknown value give a neutral state with text", () => {
  for (const odd of [undefined, null, {}, [], "x", { sent: "maybe" }, { sent: false }]) {
    const model = sendModel(odd);
    assert.equal(model.state, "error", String(odd));
    assert.match(model.message, /nicht bestätigt/);
  }
  assert.deepEqual(sendModel({ sent: true }), { state: "sent", message: "Gesendet. Die Antwort erscheint im Monitor." });
  const odd = sendModel({ sent: true, ga: "1/1/3", value: "Dimmen 50 %", extra: { a: 1 } });
  assert.equal(odd.state, "sent");
  assert.ok(odd.message.includes("Dimmen 50 %") && !/undefined|null|\[object/.test(odd.message));
});

test("the send action of a telegram is open for a released gateway and shows the reason otherwise", () => {
  const row = { destination: "1/0/10" };
  assert.deepEqual(sendAction(OPEN, row), { disabled: false, address: "1/0/10", note: "Sendet genau ein Telegramm an das Gateway 10.10.4.2. Die Adresse muss im Dialog noch einmal getippt werden." });
  const locked = sendAction(gatewayModel({ gateway: null, connected: false }), row);
  assert.deepEqual([locked.disabled, locked.note], [true, NO_GATEWAY_TEXT]);
  assert.equal(sendAction(OPEN, null).address, "");
  assert.equal(sendAction(undefined, undefined).disabled, true);
});

test("the failure text is the server text or a German fallback", () => {
  assert.equal(failureText({ ok: false, status: 409, error: { message: "Der Bus wird gerade benutzt." } }), "Der Bus wird gerade benutzt.");
  for (const odd of [undefined, null, {}, { error: {} }, { error: { message: "  " } }]) assert.match(failureText(odd), /fehlgeschlagen/);
});

test("the values On and Off are shown as Ein and Aus in German and sent as the words of the server in any language", () => {
  assert.deepEqual(valueChoices(), [{ value: "Ein", label: "Ein" }, { value: "Aus", label: "Aus" }]);
  assert.deepEqual(inEnglish(() => valueChoices()), [{ value: "Ein", label: "On" }, { value: "Aus", label: "Off" }]);
  assert.equal(sendBody({ ...FORM, value: "Aus" }).value, "Aus");
});

test("in English the texts before the bus access keep every condition", () => inEnglish(() => {
  assert.equal(noGatewayText(), "No gateway in the approved network.");
  assert.equal(gatewayModel({ gateway: "10.10.4.2", available: false }).reason, "The bus is not approved for this server.");
  assert.equal(sendAction(OPEN, { destination: "1/0/10" }).note, "Sends exactly one telegram to the gateway 10.10.4.2. The address must be typed again in the dialog.");
  assert.equal(sendAction(undefined, undefined).note, "No gateway in the approved network.");
  assert.equal(dptState(LIST, "1/1/4").text, "Datapoint type: 1.005. Not released. Only 1.001 (switching), 1.002 (boolean) and 1.003 (activate) are released.");
  assert.equal(dptState(LIST, "1/1/3").text, "Datapoint type: 1.001 (Switching)");
  assert.equal(dptState(LIST, "9/9/9").text, "The group address does not belong to the project.");
  assert.equal(formState({ ...FORM, dpt: "1.005" }, OPEN).reason,
    "The datapoint type of the address is not released. Only 1.001 (switching), 1.002 (boolean) and 1.003 (activate) are released.");
  assert.equal(formState({ ...FORM, gateway: "10.10.9.9" }, OPEN).reason, "The gateway must be the connected gateway 10.10.4.2.");
  assert.equal(formState({ ...FORM, confirm: "1/1/4" }, OPEN).reason, "The repeated address does not match the group address.");
  assert.equal(formState({ ...FORM, confirm: "" }, OPEN).reason, "Please type the group address again to confirm.");
  assert.equal(formState({ ...FORM, value: "On" }, OPEN).reason, "Please choose the value On or Off."); // the label is no value
  assert.equal(sendModel({ sent: false }).message, "The server did not confirm the send. Please check the monitor.");
  assert.equal(sendModel({ sent: true, ga: "1/1/4", value: "Ein", dpt: "1.005" }).message,
    "Sent. The datapoint type 1.005 is not one of the released types. Please check the monitor.");
  assert.equal(sendModel({ sent: true, ga: "1/1/3", value: "Ein", dpt: "1.001" }).message, "Sent: “On” to 1/1/3 (DPT 1.001). The answer appears in the monitor.");
  assert.equal(sendModel({ sent: true, ga: "1/1/3", value: "Dimmen 50 %" }).message, "Sent: “Dimmen 50 %” to 1/1/3. The answer appears in the monitor.");
}));
