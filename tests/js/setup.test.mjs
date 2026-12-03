// Tests of the pure part of the guided setup (web/static/setup.js). Plain `node --test`, no DOM.
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Setup = require(fileURLToPath(new URL("setup.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const E = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8")).endpoints;
const { steps, stepModel, offerModel, startModes, startBody, canStart } = Setup;
const ODD = [undefined, null, {}, [], 5, "x"];

test("in English the steps, the offer and the warning of the start modes say the same as the German", () => {
  inEnglish(() => {
    const first = stepModel({ state: "running", step: "search" });
    assert.equal(first.label, "Setup · Step 3 of 8: Bus search");
    assert.equal(first.text, "Search the line for devices. The search only reads.");
    assert.equal(offerModel({ state: "new" }).title, "Should KNXplain guide you through the setup?");
    const [adopt, fresh, relink] = startModes({ group_addresses: 190, links: 236, functions: 1 });
    assert.equal(adopt.title, "Adopt the existing configuration");
    assert.equal(fresh.confirmText, "190 group addresses, 236 links and 1 function will be deleted from the project. KNXplain makes a backup first. "
      + "The devices do not change until you program their jobs.");
    assert.equal(relink.links, "empty, new addresses by scheme");
    assert.match(startModes({ group_addresses: 1, links: 1, functions: 2 })[1].confirmText, /^1 group address, 1 link and 2 functions will be deleted/);
  });
});

test("the steps are the eight of the server, each with a view and a text", () => {
  assert.deepEqual(steps().map((step) => step.id), ["gateway", "products", "search", "adopt", "start_mode", "building", "assign", "functions"]);
  for (const step of steps()) assert.ok(step.href.startsWith("#") && step.text && step.title, step.id);
  assert.equal(steps().find((step) => step.id === "products").href, "#products");
});

test("a running setup shows its step with back and next", () => {
  const step = stepModel({ state: "running", step: "search" });
  assert.deepEqual([step.index, step.total, step.href, step.back, step.next, step.last], [3, 8, "#discovery", "products", "adopt", false]);
  assert.equal(step.label, "Einrichtung · Schritt 3 von 8: Bus-Suche");
  assert.deepEqual([stepModel({ state: "running", step: "functions" }).last, stepModel({ state: "running", step: "gateway" }).back], [true, null]);
  assert.equal(stepModel({ state: "running", step: "unknown" }).index, 1);
});

test("declined and done offer nothing and show no step", () => {
  for (const state of ["declined", "done"]) {
    assert.equal(offerModel({ state }), null, state);
    assert.equal(stepModel({ state }), null, state);
  }
  assert.ok(offerModel({ state: "new" }).title);
});

test("the start modes say what they delete", () => {
  const modes = startModes({ group_addresses: 190, links: 236, functions: 1, devices: 23 });
  assert.deepEqual(modes.map((mode) => [mode.value, mode.drops]), [["adopt", false], ["fresh", true], ["relink", true]]);
  assert.equal(modes[0].confirmText, "");
  assert.match(modes[2].confirmText, /^190 Gruppenadressen, 236 Verknüpfungen und 1 Funktion werden aus dem Projekt gelöscht\. Vorher legt KNXplain ein Backup an/);
});

test("a mode that deletes needs the confirmation, the body carries it", () => {
  assert.equal(canStart("adopt", false), true);
  assert.equal(canStart("relink", false), false);
  assert.equal(canStart("relink", true), true);
  assert.equal(canStart("coffee", true), false);
  const body = startBody("fresh", "d".repeat(64), true);
  assert.deepEqual(body, { mode: "fresh", digest: "d".repeat(64), confirmed: true });
  assert.deepEqual(Api.validateShape(E["project.setup.start-mode"].request, body), []);
  assert.equal(startBody("coffee", null, "yes").mode, "adopt");
});

test("odd answers never throw", () => {
  for (const odd of ODD) {
    for (const call of [() => stepModel(odd), () => offerModel(odd), () => startModes(odd), () => startBody(odd, odd, odd), () => canStart(odd, odd)]) {
      assert.doesNotThrow(call, JSON.stringify(odd));
    }
  }
});
