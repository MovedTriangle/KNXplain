// Tests of the pure part of the project settings view (web/static/project-settings.js). Plain `node --test`, no DOM.
// The texts are English in the code; these tests run in German with the real catalog (as /i18n.js serves it), one test in English.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { inEnglish } from "./german.mjs";

const require = createRequire(import.meta.url);
const S = require(fileURLToPath(new URL("../../src/knxplain/web/static/project-settings.js", import.meta.url)));

test("in English the texts are the ones of the code", () => {
  inEnglish(() => {
    const original = S.detailsModel(DETAILS).form;
    assert.deepEqual(S.changes({ ...original, name: "Neu", host: "" }, original), ["Project name", "Bus connection"]);
    assert.equal(S.problem(original, original), "There is nothing to change.");
    assert.equal(S.savedText({ messages: ["A", "B"] }), "Saved: A; B.");
    assert.deepEqual(S.sections().map(([, title]) => title), ["Project", "Address", "Bus connection", "View", "Product data and manuals", "Setup"]);
    assert.deepEqual(S.addressFields().map(([, label]) => label), ["Street and number", "Postal code", "City", "Country"]);
  });
});

test("in German the labels of the page come from the catalog", () => {
  assert.deepEqual(S.sections().map(([, title]) => title), ["Projekt", "Anschrift", "Verbindung zum Bus", "Ansicht", "Produktdaten und Handbücher", "Einrichtung"]);
  assert.deepEqual(S.addressFields().map(([, label]) => label), ["Straße und Hausnummer", "Postleitzahl", "Ort", "Land"]);
});

test("a changed gateway is told apart from the language of the labels", () => {
  const original = S.detailsModel(DETAILS).form;
  assert.equal(S.gatewayChanged({ ...original, host: "" }, original), true);
  assert.equal(S.gatewayChanged({ ...original, host: " 10.10.1.62 " }, original), false);
  assert.equal(S.gatewayChanged({ ...original, name: "Neu" }, original), false);
});

const DETAILS = { name: "Haus Müller", address: { street: "Hauptstr. 1", postal_code: "50667", city: "Köln", country: "" }, communication: { type: "ip", host: "10.10.1.62" }, gateway_fixed_by_environment: false, connected: true };

test("the answer becomes a form with the gateway host and the flags", () => {
  const model = S.detailsModel(DETAILS);
  assert.equal(model.state, "ready");
  assert.deepEqual(model.form, { name: "Haus Müller", address: { street: "Hauptstr. 1", postal_code: "50667", city: "Köln", country: "" }, host: "10.10.1.62", advanced: false });
  assert.equal(model.connected, true);
  assert.equal(model.fixed, false);
  assert.equal(S.detailsModel({ ...DETAILS, advanced_view: true }).form.advanced, true);
});

test("the advanced view is sent, counted as a change and alone enough to save", () => {
  const original = S.detailsModel(DETAILS).form;
  assert.equal(S.requestBody(original).advanced_view, false);
  assert.equal(S.requestBody({ ...original, advanced: true }).advanced_view, true);
  assert.deepEqual(S.changes({ ...original, advanced: true }, original), ["Erweiterte Ansicht"]);
  assert.equal(S.problem({ ...original, advanced: true }, original), "");
});

test("the language is no project setting: it is neither read nor sent", () => {
  const model = S.detailsModel({ ...DETAILS, language: "en-US", languages: [{ id: "en-US", label: "English" }] });
  assert.equal("language" in model.form, false);
  assert.equal("languages" in model, false);
  assert.equal("language" in S.requestBody(model.form), false);
});

test("the sections of the jump navigation have an id and a heading each, in page order", () => {
  assert.deepEqual(S.sections().map(([id]) => id), ["ps-sec-project", "ps-sec-address", "ps-sec-bus", "ps-sec-view", "ps-sec-products", "ps-sec-setup"]);
  assert.ok(S.sections().every(([, title]) => typeof title === "string" && title.length > 0));
});

test("no communication gives an empty host, a fixed gateway is flagged, odd answers give an error state", () => {
  assert.equal(S.detailsModel({ ...DETAILS, communication: null }).form.host, "");
  assert.equal(S.detailsModel({ ...DETAILS, gateway_fixed_by_environment: true }).fixed, true);
  for (const odd of [null, {}, 4, { name: 3 }]) assert.equal(S.detailsModel(odd).state, "error");
  assert.deepEqual(S.detailsModel({ name: "x" }).form.address, { street: "", postal_code: "", city: "", country: "" });
});

test("the request cleans the text and sends null for an empty gateway", () => {
  const body = S.requestBody({ name: "  Haus   Müller ", address: { street: " Hauptstr.  1 " }, host: "  " });
  assert.equal(body.name, "Haus Müller");
  assert.equal(body.address.street, "Hauptstr. 1");
  assert.equal(body.communication, null);
  assert.deepEqual(S.requestBody({ name: "a", address: {}, host: " 10.10.1.62 " }).communication, { type: "ip", host: "10.10.1.62" });
});

test("the changes name what differs and ignore blanks", () => {
  const original = S.detailsModel(DETAILS).form;
  assert.deepEqual(S.changes(original, original), []);
  assert.deepEqual(S.changes({ ...original, name: "Haus  Müller " }, original), []);
  assert.deepEqual(S.changes({ ...original, name: "Neu", host: "" }, original), ["Projektname", "Verbindung zum Bus"]);
  assert.deepEqual(S.changes({ ...original, host: "10.10.1.63", address: { ...original.address, city: "Bonn" } }, original), ["Anschrift", "Gateway"]);
});

test("the problem says why the form cannot be saved", () => {
  const original = S.detailsModel(DETAILS).form;
  assert.match(S.problem({ ...original, name: " " }, original), /leer/);
  assert.match(S.problem({ ...original, name: "x".repeat(121) }, original), /120/);
  assert.match(S.problem({ ...original, host: "10.10 .1.1" }, original), /Leerzeichen/);
  assert.match(S.problem(original, original), /nichts zu ändern/);
  assert.equal(S.problem({ ...original, name: "Neu" }, original), "");
});

test("the texts after a call", () => {
  assert.equal(S.failureText({ error: { message: "Text" } }), "Text");
  assert.match(S.failureText({ status: 409 }), /schreibgeschützt/);
  assert.match(S.failureText(null), /fehlgeschlagen/);
  assert.equal(S.savedText({ messages: ["A", "B"] }), "Gespeichert: A; B.");
  assert.equal(S.savedText(null), "Gespeichert.");
});
