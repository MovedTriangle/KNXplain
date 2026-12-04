// Pure part of the product files page (#products): blocks per device type, the file rows and the bodies of the calls.
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const P = require(fileURLToPath(new URL("../../src/knxplain/web/static/product-files.js", import.meta.url)));

const knxprod = (used_by, deletable = used_by === 0) => ({ kind: "knxprod", name: "mdt.knxprod", href: "/api/project/product-data/mdt.knxprod/file", deletable, used_by });
const pdf = { kind: "pdf", id: "a".repeat(64), name: "Handbuch.pdf", href: "/api/project/manuals/x/file", pages: 3 };
const block = (devices, files) => ({ application_id: "M-0083_A-1", label: "Schaltaktor", manufacturer: "MDT", order_number: "AKS-0816", devices, files });
const answer = (products, unassigned = [], editable = true) => ({ ok: true, data: { products, unassigned: { files: unassigned }, editable } });

test("the title of a block names the product, the meta line manufacturer, order number and devices", () => {
  assert.deepEqual(P.blockTitle(block(12, [])), { title: "Schaltaktor", meta: "MDT · AKS-0816 · 12 Geräte" });
  assert.deepEqual(P.blockTitle({ ...block(1, []), manufacturer: "", order_number: "" }), { title: "Schaltaktor", meta: "1 Gerät" });
});

test("a file row knows its type and its action", () => {
  const model = P.overviewModel(answer([block(2, [knxprod(2), pdf])], [knxprod(0)]));
  assert.equal(model.state, "ready");
  const [used, manual] = model.blocks[0].files;
  assert.deepEqual([used.typeText, used.action, used.lockText], [".knxprod", "locked", "Wird von 2 Geräten gebraucht"]);
  assert.equal(used.usedCount, 2);
  assert.deepEqual([manual.typeText, manual.action], ["PDF", "delete"]);
  assert.equal(model.unassigned[0].action, "delete");
  assert.equal(P.overviewModel(answer([block(1, [knxprod(1)])])).blocks[0].files[0].lockText, "Wird von 1 Gerät gebraucht");
});

test("a read-only project offers no action", () => {
  const model = P.overviewModel(answer([block(1, [knxprod(0), pdf])], [], false));
  assert.deepEqual(model.blocks[0].files.map((file) => file.action), ["none", "none"]);
  assert.equal(model.editable, false);
});

test("a block without product data says so", () => {
  const model = P.overviewModel(answer([{ ...block(1, []), application_id: "", missing: true }]));
  assert.equal(model.blocks[0].missing, true);
  assert.equal(P.missingText(), "Keine Produktdaten, die Bus-Suche kann es nicht übernehmen.");
});

test("no files at all is the empty state, an odd answer the error state", () => {
  assert.equal(P.overviewModel(answer([])).state, "empty");
  for (const odd of [null, {}, { ok: true, data: null }, { ok: true, data: { products: "x" } }]) assert.equal(P.overviewModel(odd).state, "error");
  assert.equal(P.overviewModel({ ok: false, error: { message: "Kaputt." } }).message, "Kaputt.");
});

test("the kind of a chosen file comes from its ending", () => {
  assert.equal(P.fileKind("A.KNXPROD"), "knxprod");
  assert.equal(P.fileKind("handbuch.Pdf"), "pdf");
  assert.equal(P.fileKind("x.docx"), null);
  assert.equal(P.fileKind(null), null);
});

test("adding a product to a manual keeps the products it already helps", () => {
  assert.deepEqual(P.assignmentBody(["b", "a"], "a"), { application_ids: ["a", "b"] });
  assert.deepEqual(P.assignmentBody(null, "c"), { application_ids: ["c"] });
});

test("the upload body carries name and content, the result text follows the server", () => {
  assert.deepEqual(P.uploadBody({ name: " mdt.knxprod ", base64: "UEs=" }), { filename: "mdt.knxprod", content_base64: "UEs=" });
  assert.equal(P.uploadText({ ok: true, data: { message: "mdt.knxprod hinzugefügt." } }), "mdt.knxprod hinzugefügt.");
  assert.equal(P.uploadText({ ok: false, error: { message: "a.knxprod enthält keine Applikation." } }), "a.knxprod enthält keine Applikation.");
  assert.equal(P.uploadText(null), "Die Datei konnte nicht hinzugefügt werden.");
});

test("in English the meta line, the lock text and the failure texts are the texts of the code, with singular and plural", () => {
  inEnglish(() => {
    assert.equal(P.blockTitle(block(12, [])).meta, "MDT · AKS-0816 · 12 devices");
    assert.equal(P.blockTitle({ ...block(1, []), manufacturer: "", order_number: "" }).meta, "1 device");
    const locked = (n) => P.overviewModel(answer([block(n, [knxprod(n)])])).blocks[0].files[0].lockText;
    assert.deepEqual([locked(1), locked(2)], ["Needed by 1 device", "Needed by 2 devices"]);
    assert.equal(P.missingText(), "No product data. The bus search cannot take it over.");
    assert.deepEqual([P.failureText(null), P.uploadText(null)], ["The product data could not be read.", "The file could not be added."]);
  });
});
