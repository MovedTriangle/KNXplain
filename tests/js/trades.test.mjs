// Tests of the pure part of the Gewerke view (web/static/trades.js). Plain `node --test`, no DOM.
// The texts are English in the code; these tests run in German with the real catalog (as /i18n.js serves it), one test in English.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { inEnglish } from "./german.mjs";

const require = createRequire(import.meta.url);
const T = require(fileURLToPath(new URL("../../src/knxplain/web/static/trades.js", import.meta.url)));

const PAYLOAD = [
  { id: "b", name: "Beschattung", main_group: 2, fingerprint: "f2", entries: [{ id: "e3", name: "Auf/Ab", dpt: "1.008" }] },
  { id: "a", name: "Beleuchtung", main_group: 1, fingerprint: "f1", entries: [{ id: "e1", name: "Schalten", dpt: "1.001" }, { id: "e2", name: "Dimmwert", dpt: "5.001" }] },
];

test("in English the texts are the ones of the code", () => {
  inEnglish(() => {
    const model = T.groupsModel(PAYLOAD);
    assert.equal(model.state, "ready");
    assert.ok(model.summary.includes("2 trades"));
    assert.equal(T.problem("", PAYLOAD, null), "Please enter a name for the trade.");
  });
});

test("the groups are sorted by number and counted", () => {
  const model = T.groupsModel(PAYLOAD);
  assert.equal(model.state, "ready");
  assert.deepEqual(model.groups.map((group) => group.mainGroup), [1, 2]);
  assert.equal(model.summary, "2 Gewerke und 3 Einträge");
  assert.equal(T.groupsModel([PAYLOAD[0]]).summary, "1 Gewerk und 1 Eintrag");
});

test("an odd answer gives a neutral state with a text and never throws", () => {
  for (const odd of [null, {}, "x", 4]) assert.equal(T.groupsModel(odd).state, "error");
  assert.equal(T.groupsModel([]).state, "empty");
  assert.equal(T.groupsModel([null, { id: "x" }, { id: "y", main_group: "1" }]).groups.length, 0);
  assert.equal(T.groupsModel([{ id: "z", main_group: 3, entries: [null, { name: " " }, { name: "A", dpt: "1.001" }] }]).groups[0].entries.length, 1);
});

test("the next free number is the smallest unused one", () => {
  const { groups } = T.groupsModel(PAYLOAD);
  assert.equal(T.nextNumber(groups), "0");
  assert.equal(T.nextNumber([{ mainGroup: 0 }, { mainGroup: 1 }, { mainGroup: 3 }]), "2");
  assert.equal(T.nextNumber(Array.from({ length: 32 }, (_, mainGroup) => ({ mainGroup }))), "");
  assert.deepEqual(T.emptyForm(groups), { name: "", mainGroup: "0", entries: [] });
});

test("the checks name what is missing, in order", () => {
  const { groups } = T.groupsModel(PAYLOAD);
  const form = T.formOf(groups[0]);
  assert.equal(T.problem(form, groups, groups[0]), "");
  assert.match(T.problem({ ...form, name: " " }, groups, groups[0]), /Namen/);
  assert.match(T.problem({ ...form, mainGroup: "32" }, groups, groups[0]), /0 bis 31/);
  assert.match(T.problem({ ...form, mainGroup: "" }, groups, groups[0]), /0 bis 31/);
  assert.match(T.problem({ ...form, mainGroup: "2" }, groups, groups[0]), /gehört schon zu „Beschattung"/);
  assert.equal(T.problem({ ...form, mainGroup: "2" }, groups, groups[1]), "");
  assert.match(T.problem({ ...form, entries: [{ id: "", name: "", dpt: "1.001" }] }, groups, groups[0]), /Eintrag 1: Bitte einen Namen/);
  assert.match(T.problem({ ...form, entries: [{ id: "", name: "Neu", dpt: "1" }] }, groups, groups[0]), /Eintrag 1 \(„Neu"\).*1\.001/);
});

test("the request keeps ids of known entries and leaves new ones without id", () => {
  const { groups } = T.groupsModel(PAYLOAD);
  const form = T.formOf(groups[0]);
  form.entries.push({ id: "", name: "  Neuer  Eintrag ", dpt: "1.002" });
  const body = T.updateBody({ ...form, mainGroup: "1" }, groups[0]);
  assert.deepEqual(body.entries, [{ id: "e1", name: "Schalten", dpt: "1.001" }, { id: "e2", name: "Dimmwert", dpt: "5.001" }, { name: "Neuer Eintrag", dpt: "1.002" }]);
  assert.equal(body.expected, "f1");
  assert.equal(body.main_group, 1);
  assert.deepEqual(T.deleteBody(groups[0]), { expected: "f1" });
});

test("changed is false for the untouched form and true after any edit", () => {
  const { groups } = T.groupsModel(PAYLOAD);
  const form = T.formOf(groups[0]);
  assert.equal(T.changed(form, groups[0]), false);
  assert.equal(T.changed({ ...form, name: "Licht" }, groups[0]), true);
  assert.equal(T.changed({ ...form, entries: form.entries.slice(1) }, groups[0]), true);
  assert.equal(T.changed({ ...form, name: " Beleuchtung " }, groups[0]), false);
});

test("the removal text says that only the definition goes", () => {
  const { groups } = T.groupsModel(PAYLOAD);
  assert.match(T.removalText(groups[0]), /bleiben erhalten/);
});

test("the data point choices read number and German name, an odd answer gives none", () => {
  assert.deepEqual(T.dptChoices({ entries: [{ id: "1.001", name: "DPT_Switch", label_de: "Schalten" }, { id: "9.001", name: "DPT_Value_Temp" }, { name: "x" }] }),
    [{ id: "1.001", label: "1.001 · Schalten" }, { id: "9.001", label: "9.001 · DPT_Value_Temp" }]);
  assert.deepEqual(T.dptChoices(null), []);
});

test("in English the data point choices show the name of the standard, not the German label", () => {
  inEnglish(() => {
    assert.deepEqual(T.dptChoices({ entries: [{ id: "1.001", name: "DPT_Switch", label_de: "Schalten" }, { id: "1.002", label_de: "Boolesch" }] }),
      [{ id: "1.001", label: "1.001 · DPT_Switch" }, { id: "1.002", label: "1.002 · Boolesch" }]);
  });
});

test("the failure text uses the server text, 409 asks for a reload", () => {
  assert.equal(T.failureText({ error: { message: "Text" } }), "Text");
  assert.match(T.failureText({ status: 409 }), /neu laden/);
  assert.match(T.failureText(null), /fehlgeschlagen/);
});
