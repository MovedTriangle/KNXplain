// Tests of the pure part of the building view (web/static/building.js). Plain `node --test`, no DOM.
// The texts are English in the code; these tests run in German with the real catalog (as /i18n.js serves it), one test in English.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { inEnglish } from "./german.mjs";

const require = createRequire(import.meta.url);
const B = require(fileURLToPath(new URL("../../src/knxplain/web/static/building.js", import.meta.url)));

const TYPES = { labels: { Building: "Gebäude", Floor: "Etage", Room: "Raum", DistributionBoard: "Schaltschrank" }, top_level: ["Building"], children: { Building: ["Floor"], Floor: ["Room", "DistributionBoard"], Room: [], DistributionBoard: [] } };
const PROJECT = { tree: [
  { id: "B-1", name: "Haus", type: "Building", devices: [], spaces: [
    { id: "F-1", name: "EG", type: "Floor", devices: [], spaces: [
      { id: "R-1", name: "Küche", type: "Room", devices: ["d1", "d2"], spaces: [] },
      { id: "R-2", name: "Bad", type: "Room", devices: [], spaces: [] },
      { id: "S-1", name: "Verteiler", type: "DistributionBoard", devices: ["d3"], spaces: [] }] }] },
  { id: null, name: "Garage", type: "Building", devices: [], spaces: [] }] };

test("in English the texts are the ones of the code", () => {
  inEnglish(() => {
    const model = B.treeRows(PROJECT, TYPES);
    assert.equal(model.state, "ready");
    assert.equal(B.createProblem(" ", "Room"), "Please enter a name.");
    assert.equal(B.failureText({ status: 409 }), "The project is read-only or a job is running.");
  });
});

test("the types give labels and what may lie below what", () => {
  const types = B.typesModel(TYPES);
  assert.deepEqual(types.top, ["Building"]);
  assert.deepEqual(types.children.Floor, ["Room", "DistributionBoard"]);
  assert.deepEqual(B.typesModel(null), { labels: {}, top: [], children: {} });
});

test("the tree becomes flat rows with depth, path, devices and the types that may be added below", () => {
  const model = B.treeRows(PROJECT, TYPES);
  assert.equal(model.state, "ready");
  assert.deepEqual(model.rows.map((row) => [row.name, row.depth, row.typeLabel]), [["Haus", 0, "Gebäude"], ["EG", 1, "Etage"], ["Küche", 2, "Raum"], ["Bad", 2, "Raum"], ["Verteiler", 2, "Schaltschrank"], ["Garage", 0, "Gebäude"]]);
  const floor = model.rows[1];
  assert.equal(floor.pathText, "Haus › EG");
  assert.deepEqual(floor.childTypes.map((choice) => choice.label), ["Raum", "Schaltschrank"]);
  assert.equal(model.rows[2].deviceIds.length, 2);
  assert.equal(model.rows[5].editable, false);
  assert.deepEqual(model.topTypes, [{ type: "Building", label: "Gebäude" }]);
});

test("an odd tree gives a neutral state and never throws", () => {
  for (const odd of [null, {}, { tree: "x" }, 4]) assert.equal(B.treeRows(odd, TYPES).state, "error");
  assert.equal(B.treeRows({ tree: [] }, TYPES).state, "empty");
  assert.equal(B.treeRows({ tree: [null, 5, { type: "Room" }] }, null).rows.length, 1);
});

test("the checks before add and rename", () => {
  assert.match(B.createProblem(" ", "Room"), /Namen/);
  assert.match(B.createProblem("Büro", ""), /Art/);
  assert.equal(B.createProblem("Büro", "Room"), "");
  assert.deepEqual(B.createBody("F-1", "  Büro  1 ", "Room"), { parent_id: "F-1", name: "Büro 1", type: "Room" });
  assert.equal(B.createBody(null, "Haus", "Building").parent_id, null);
  assert.match(B.renameProblem("x".repeat(121), "a"), /120/);
  assert.match(B.renameProblem(" Küche ", "Küche"), /nichts zu ändern/);
  assert.equal(B.renameProblem("Kochen", "Küche"), "");
  assert.deepEqual(B.renameBody(" A  B "), { name: "A B" });
});

test("only an empty space with a kennung can be removed", () => {
  const rows = B.treeRows(PROJECT, TYPES).rows;
  assert.match(B.removeBlocker(rows[0]), /1 Unterelement/);
  assert.match(B.removeBlocker(rows[2]), /2 Geräte/);
  assert.equal(B.removeBlocker(rows[3]), "");
  assert.match(B.removeBlocker(rows[5]), /Kennung/);
  assert.match(B.removeBlocker(null), /Kennung/);
});

test("the failure text uses the server text", () => {
  assert.equal(B.failureText({ error: { message: "Text" } }), "Text");
  assert.match(B.failureText({ status: 409 }), /schreibgeschützt/);
  assert.match(B.failureText(null), /fehlgeschlagen/);
});

test("a room moves only where its type fits, never below itself or where it already lies", () => {
  const second = { tree: [{ ...PROJECT.tree[0], spaces: [...PROJECT.tree[0].spaces, { id: "F-2", name: "OG", type: "Floor", devices: [], spaces: [] }] }] };
  const rows = B.treeRows(second, TYPES).rows;
  const byName = (name) => rows.find((row) => row.name === name);
  assert.deepEqual(B.moveTargets(rows, byName("Küche")), [{ id: "F-2", label: "Haus › OG" }]);  // not EG: it lies there already
  assert.deepEqual(B.moveTargets(rows, byName("EG")), []);  // a floor only lies in a building, and it already lies in Haus
  assert.deepEqual(B.moveTargets(rows, byName("Haus")), []);  // a building lies at the top level only
  assert.deepEqual(B.moveBody("F-2"), { parent_id: "F-2" });
  for (const odd of [null, {}, 5]) assert.deepEqual(B.moveTargets(rows, odd), []);
  assert.deepEqual(B.moveTargets(null, byName("Küche")), []);
});

test("drag and drop follows the same rule as the select", () => {
  const second = { tree: [{ ...PROJECT.tree[0], spaces: [...PROJECT.tree[0].spaces, { id: "F-2", name: "OG", type: "Floor", devices: [], spaces: [] }] }] };
  const rows = B.treeRows(second, TYPES).rows;
  assert.equal(B.canDrop(rows, "R-1", "F-2"), true);
  assert.equal(B.canDrop(rows, "R-1", "F-1"), false);  // already there
  assert.equal(B.canDrop(rows, "R-1", "R-2"), false);  // a room never lies in a room
  assert.equal(B.canDrop(rows, "F-1", "R-1"), false);  // never below itself
  assert.equal(B.canDrop(rows, "unknown", "F-2"), false);
  assert.equal(B.canDrop(null, "R-1", "F-2"), false);
});

test("a drop inside an open space lands in the nearest space that takes it", () => {
  const second = { tree: [{ ...PROJECT.tree[0], spaces: [...PROJECT.tree[0].spaces,
    { id: "F-2", name: "OG", type: "Floor", devices: [], spaces: [{ id: "R-3", name: "Büro", type: "Room", devices: [], spaces: [] }] }] }] };
  const rows = B.treeRows(second, TYPES).rows;
  assert.equal(B.dropTargetFor(rows, "R-1", "R-3"), "F-2");  // Küche on Büro: into the floor of Büro
  assert.equal(B.dropTargetFor(rows, "R-1", "F-2"), "F-2");
  assert.equal(B.dropTargetFor(rows, "R-1", "R-2"), null);  // Bad lies in EG, where Küche already is
  assert.equal(B.dropTargetFor(rows, "S-1", "R-3"), "F-2");  // in these types a distribution board lies in a floor, not in a room
  assert.equal(B.dropTargetFor(rows, "F-1", "R-1"), null);  // never below itself
  assert.deepEqual(B.areaOf(rows, "F-2"), ["F-2", "R-3"]);
  for (const odd of [null, {}, 5]) assert.equal(B.dropTargetFor(odd, "R-1", "R-3"), null);
});
