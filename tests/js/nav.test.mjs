// Tests of the pure navigation model in web/static/nav.js (NAV_GROUPS, groupOf, navModel, the advanced view). Plain `node --test`, no DOM.
import "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Nav = require(fileURLToPath(new URL("nav.js", STATIC)));
const Palette = require(fileURLToPath(new URL("palette.js", STATIC)));
const { NAV_GROUPS, groupOf, navModel } = Nav;

const withAdvanced = (on, check) => {
  Nav.setAdvanced(on);
  try { check(); } finally { Nav.setAdvanced(false); }
};

test("there are four categories ordered by task, the matrix is part of Räume", () => {
  assert.deepEqual(NAV_GROUPS.map((group) => [group.label, group.views.map((view) => view.name)]), [
    ["Räume", ["rooms", "devices", "building", "templates", "matrix"]],
    ["Aufträge", ["jobs"]],
    ["Bus", ["discovery", "address", "monitor", "test"]],
    ["Projekt", ["project", "products", "trades", "docs"]],
  ]);
});

test("the matrix is shown only in the advanced view", () => {
  assert.equal(Nav.isVisible("matrix"), false);
  assert.deepEqual(navModel("rooms").sub.items.map((item) => item.name), ["rooms", "devices", "building", "templates"]);
  withAdvanced(true, () => {
    assert.equal(Nav.isVisible("matrix"), true);
    assert.deepEqual(navModel("rooms").sub.items.map((item) => item.name), ["rooms", "devices", "building", "templates", "matrix"]);
  });
  assert.equal(Nav.isVisible("rooms"), true);
  for (const odd of ["unknown", undefined, null]) assert.equal(Nav.isVisible(odd), false, String(odd));
});

test("the hidden matrix still belongs to Räume, without an entry of its own", () => {
  const model = navModel("matrix");
  assert.deepEqual(model.groups.map((group) => group.current), [true, false, false, false]);
  assert.ok(model.sub.items.every((item) => item.current === false && item.name !== "matrix"));
});

test("the guided setup is a subroute of Projekt", () => {
  assert.equal(groupOf("setup").id, "project");
  assert.ok(!NAV_GROUPS.some((group) => group.views.some((view) => view.name === "setup")));
  assert.deepEqual(navModel("setup").groups.map((group) => group.current), [false, false, false, true]);
});

test("subroutes belong to Räume", () => {
  assert.deepEqual(Nav.SUBROUTES, ["functions", "focus", "parameters", "setup"]);
  for (const name of Nav.SUBROUTES.filter((route) => route !== "setup")) {
    assert.equal(groupOf(name).id, "rooms", name);
    assert.ok(!NAV_GROUPS.some((group) => group.views.some((view) => view.name === name)), name);
    const model = navModel(name);
    assert.deepEqual(model.groups.map((group) => group.current), [true, false, false, false]);
    assert.ok(model.sub.items.every((item) => item.current === false), name);
  }
});

test("every view of the palette is in exactly one category and nothing else is", () => {
  const inNav = NAV_GROUPS.flatMap((group) => group.views.map((view) => [view.name, view.label])).sort();
  assert.deepEqual(inNav, [...Palette.views()].sort());
  assert.equal(new Set(inNav.map(([name]) => name)).size, inNav.length);
});

test("groupOf finds the category of a view and knows nothing about others", () => {
  assert.equal(groupOf("monitor").id, "bus");
  assert.equal(groupOf("jobs").id, "jobs");
  assert.equal(groupOf("address").id, "bus");
  assert.equal(groupOf("building").id, "rooms");
  assert.equal(groupOf("transfer"), null);
  for (const odd of ["unknown", "", undefined, null, 5, "constructor", "__proto__"]) assert.equal(groupOf(odd), null, String(odd));
});

test("the model marks the active category and lists the views of it below", () => {
  const model = navModel("docs");
  assert.deepEqual(model.groups.map((group) => [group.label, group.current, group.href]), [["Räume", false, "#rooms"], ["Aufträge", false, "#jobs"], ["Bus", false, "#discovery"], ["Projekt", true, "#project"]]);
  assert.equal(model.sub.label, "Projekt");
  assert.deepEqual(model.sub.items.map((item) => [item.label, item.href, item.current]), [["Einstellungen", "#project", false], ["Produktdaten", "#products", false], ["Gewerke", "#trades", false], ["Doku", "#docs", true]]);
});

test("an unknown view has no active category and no sub navigation but still the four categories", () => {
  for (const odd of ["unknown", undefined, null, 5]) {
    const model = navModel(odd);
    assert.equal(model.groups.length, 4);
    assert.ok(model.groups.every((group) => group.current === false), String(odd));
    assert.equal(model.sub, null);
  }
});

test("a new model is built on every call", () => {
  const first = navModel("rooms");
  first.groups[0].label = "x";
  first.sub.items.pop();
  assert.equal(navModel("rooms").groups[0].label, "Räume");
  assert.equal(navModel("rooms").sub.items.length, 4);
});
