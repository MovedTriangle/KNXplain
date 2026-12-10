// Tests of the pure functions in web/static/address.js (statusText, acceptanceItems, canExecute, previewBody, executeBody, jobActions,
// stateOf). Plain `node --test`, no DOM: the view itself is checked in the browser against the demo server.
// The texts are English in the code; these tests run in German with the real catalog (as /i18n.js serves it), one test in English.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { inEnglish } from "./german.mjs";

const require = createRequire(import.meta.url);
const Address = require(fileURLToPath(new URL("../../src/knxplain/web/static/address.js", import.meta.url)));

const REVIEW = { review_token: "t", approval_digest: "d", acceptance_required: ["router_state_unreadable", "tunnel_slots_unknown"] };

test("in English the texts are the ones of the code", () => {
  inEnglish(() => {
    assert.match(Address.statusText("verified"), /Address changed and confirmed on device/);
    assert.match(Address.statusText("written_pending_restart"), /coupler restart/);
    const items = Address.acceptanceItems(REVIEW);
    assert.ok(items.some((item) => item.label.includes("Router state not readable")));
    assert.ok(items.some((item) => item.label.includes("Free tunnel slots unknown")));
  });
});

test("execution needs the confirmation and every required acceptance", () => {
  const all = ["router_state_unreadable", "tunnel_slots_unknown"];
  assert.equal(Address.canExecute(REVIEW, false, all), false);
  assert.equal(Address.canExecute(REVIEW, true, ["router_state_unreadable"]), false);
  assert.equal(Address.canExecute(REVIEW, true, ["router_state_unreadable", "tunnel_slots_contradicted"]), false);
  assert.equal(Address.canExecute(REVIEW, true, all), true);
  assert.equal(Address.canExecute({ review_token: "t", approval_digest: "d" }, true, []), true);
  assert.equal(Address.canExecute({ review_token: "", approval_digest: "d" }, true, []), false);
  assert.equal(Address.canExecute(null, true, all), false);
  assert.equal(Address.canExecute(REVIEW, "yes", all), false);
});

test("a device preview sends only target and mode, a coupler preview adds strategy and path", () => {
  const form = { target: " 1.1.50 ", mode: "simulation", coupler: false, tunnelStrategy: "move", path: "serial" };
  assert.deepEqual(Object.keys(Address.previewBody(form)).sort(), ["mode", "target_address"]);
  assert.deepEqual(Address.previewBody(form), { target_address: "1.1.50", mode: "simulation" });
  assert.deepEqual(Address.previewBody({ ...form, target: "1.1.0", coupler: true }),
    { target_address: "1.1.0", mode: "simulation", tunnel_strategy: "move", path: "serial" });
  assert.deepEqual(Address.previewBody({ target: "1.1.0", coupler: true }),
    { target_address: "1.1.0", mode: "simulation", tunnel_strategy: "keep", path: "auto" });
  assert.deepEqual(Address.previewBody({ target: "1.1.0", mode: "nonsense" }), { target_address: "1.1.0", mode: "simulation" });
});

test("the execute body repeats only acceptances the review asked for", () => {
  assert.deepEqual(Address.executeBody(REVIEW, ["tunnel_slots_unknown", "something_else", "router_state_unreadable"]),
    { review_token: "t", approval_digest: "d", confirmed: true, accept: ["router_state_unreadable", "tunnel_slots_unknown"] });
  assert.deepEqual(Address.executeBody({ review_token: "t", approval_digest: "d" }, ["x"]).accept, []);
});

test("acceptance items carry a label, the name and an id for <label for>", () => {
  const items = Address.acceptanceItems({ acceptance_required: ["tunnel_slots_contradicted", "brand_new"] });
  assert.deepEqual(items, [
    { name: "tunnel_slots_contradicted", label: "Tunnel-Slots widersprüchlich gemeldet (tunnel_slots_contradicted)", id: "address-accept-tunnel_slots_contradicted" },
    { name: "brand_new", label: "brand_new", id: "address-accept-brand_new" },
  ]);
  assert.deepEqual(Address.acceptanceItems({}), []);
  assert.match(Address.acceptanceItems(REVIEW)[0].label, /^Weiterleitungszustand nicht lesbar, trotzdem fortfahren/);
});

test("rollback only after a forwarding regression, recovery for every open job", () => {
  assert.deepEqual(Address.jobActions({ status: "forwarding_regression" }), { recover: true, rollback: true });
  assert.deepEqual(Address.jobActions({ status: "written_pending_restart" }), { recover: true, rollback: false });
  assert.deepEqual(Address.jobActions({ status: "delivery_unknown" }), { recover: true, rollback: false });
  assert.deepEqual(Address.jobActions(null), { recover: false, rollback: false });
});

test("every server status has a German text, unknown values stay visible", () => {
  for (const status of ["verified", "already_at_target", "delivery_unknown", "confirmed_at_original_address", "written_pending_restart",
    "forwarding_regression", "rolled_back"]) {
    assert.ok(!Address.statusText(status).startsWith("Status"), status);
  }
  assert.match(Address.statusText("written_pending_restart"), /Neustart/);
  assert.equal(Address.statusText("odd_state"), "Status: odd_state");
  assert.equal(Address.statusText(42), "Status unbekannt");
});

test("the state of the page follows error, running job, finished job and review", () => {
  assert.equal(Address.stateOf({}), "form");
  assert.equal(Address.stateOf({ review: REVIEW }), "review");
  assert.equal(Address.stateOf({ review: REVIEW, running: true }), "running");
  assert.equal(Address.stateOf({ job: { status: "verified" } }), "done");
  assert.equal(Address.stateOf({ error: "x", review: REVIEW }), "error");
  assert.equal(Address.stateOf(null), "form");
});

test("a lost connection never reads as a failed job", () => {
  assert.match(Address.connectionLost(), /nach Neuladen prüfen/);
  assert.doesNotMatch(Address.connectionLost(), /fehlgeschlagen/);
  assert.equal(Address.failureText({ ok: false, status: 0, error: { message: "Keine Verbindung zum Server." } }), Address.connectionLost());
  assert.equal(Address.failureText({ ok: false, status: 409, error: { message: "Adressauftrag nicht abgeschlossen: x" } }), "Adressauftrag nicht abgeschlossen: x");
  assert.equal(Address.failureText({ ok: false, status: 500 }), "Es ist ein Fehler aufgetreten.");
  assert.equal(Address.failureText(undefined), Address.connectionLost());
});

test("only an ordinary device without a known serial number offers the serial read", () => {
  assert.equal(Address.needsSerialRead({ identity_only: false, serial_known: false }), true);
  assert.equal(Address.needsSerialRead({ identity_only: false, serial_known: true }), false);
  assert.equal(Address.needsSerialRead({ identity_only: true, serial_known: false }), false);
  assert.equal(Address.needsSerialRead({ identity_only: false }), false);
  assert.equal(Address.needsSerialRead(null), false);
});

test("a fresh device list renames the options but keeps the choice", () => {
  const labels = Address.deviceLabels([{ id: "a", address: "1.1.250", name: "BWM" }, { id: "b", address: null, name: "Koppler", identity_only: true }]);
  assert.deepEqual(labels, { a: "1.1.250 · BWM", b: "ohne Adresse · Koppler (Koppler)" });
});
