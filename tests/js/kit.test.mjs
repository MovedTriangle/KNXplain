// Tests of the pure functions in web/static/kit.js. Plain `node --test`, no DOM: el, icon, toast and the change bar
// itself are checked in the browser (Task 1 browser check).
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { inEnglish } from "./german.mjs";

const require = createRequire(import.meta.url);
const Kit = require(fileURLToPath(new URL("../../src/knxplain/web/static/kit.js", import.meta.url)));

test("in English the change bar speaks the texts of the code", () => {
  inEnglish(() => {
    assert.equal(Kit.changeBarModel(1).text, "1 change not yet transferred to the bus");
    assert.equal(Kit.changeBarModel(0).text, "No open changes");
    assert.equal(Kit.undoNotice({ ok: true }).message, "The last change was undone.");
  });
});

const CHANGE_BAR_CASES = [
  ["no open change: text without count, all buttons disabled", 0, { text: "Keine offenen Änderungen", buttonsDisabled: true }],
  ["one open change uses the singular", 1, { text: "1 Änderung noch nicht auf den Bus übertragen", buttonsDisabled: false }],
  ["three open changes use the plural", 3, { text: "3 Änderungen noch nicht auf den Bus übertragen", buttonsDisabled: false }],
];

for (const [name, count, model] of CHANGE_BAR_CASES) {
  test(name, () => {
    assert.deepEqual(Kit.changeBarModel(count), model);
  });
}

test("a broken count never throws and counts as no change", () => {
  for (const broken of [-2, Number.NaN, Infinity, "3", null, undefined, {}]) {
    assert.deepEqual(Kit.changeBarModel(broken), { text: "Keine offenen Änderungen", buttonsDisabled: true }, String(broken));
  }
});

test("a fractional count is rounded down", () => {
  assert.equal(Kit.changeBarModel(2.9).text, "2 Änderungen noch nicht auf den Bus übertragen");
});

test("the view says loading while the count is unknown and keeps the buttons disabled", () => {
  assert.deepEqual(Kit.changeBarView({}), { text: "Änderungen werden geladen …", buttonsDisabled: true });
  assert.deepEqual(Kit.changeBarView(undefined), { text: "Änderungen werden geladen …", buttonsDisabled: true });
});

test("the view shows a load error as text and disables the buttons", () => {
  const view = Kit.changeBarView({ count: null, error: "Verbindung zum Server unterbrochen" });
  assert.deepEqual(view, { text: "Änderungen nicht verfügbar: Verbindung zum Server unterbrochen", buttonsDisabled: true });
});

test("a running removal keeps the buttons enabled: a disabled button would drop the keyboard focus", () => {
  assert.deepEqual(Kit.changeBarView({ count: 3, busy: true }), { text: "3 Änderungen noch nicht auf den Bus übertragen", buttonsDisabled: false });
});

test("toastText keeps a real message and never prints object or undefined text", () => {
  assert.equal(Kit.toastText("Gespeichert."), "Gespeichert.");
  for (const broken of [undefined, null, {}, { message: "x" }, ["a"], 42, true, "", "   "]) {
    assert.equal(Kit.toastText(broken), "Es ist ein Fehler aufgetreten.", String(broken));
  }
});

test("undoNotice: success is ok, a 409 is a plain notice with the server text, anything else is an error", () => {
  assert.deepEqual(Kit.undoNotice({ ok: true, status: 204 }), { kind: "ok", message: "Die letzte Änderung wurde rückgängig gemacht." });
  const conflict = Kit.undoNotice({ ok: false, status: 409, error: { message: "Spätere Änderungen hängen davon ab." } });
  assert.deepEqual(conflict, { kind: "info", message: "Nicht rückgängig gemacht. Spätere Änderungen hängen davon ab." });
  assert.deepEqual(Kit.undoNotice({ ok: false, status: 500, error: { message: "Server nicht erreichbar" } }), { kind: "error", message: "Server nicht erreichbar" });
});

test("undoNotice never throws on a result without error text", () => {
  assert.equal(Kit.undoNotice({ ok: false, status: 409 }).kind, "info");
  assert.equal(Kit.undoNotice({ ok: false, status: 500 }).message, "Es ist ein Fehler aufgetreten.");
  assert.equal(Kit.undoNotice(undefined).kind, "error");
});

test("newestPlanId takes the id of the last plan and tolerates broken lists", () => {
  assert.equal(Kit.newestPlanId([{ id: "a" }, { id: "b" }]), "b");
  for (const broken of [[], null, undefined, {}, [{}], [{ id: 3 }], [{ id: "" }]]) assert.equal(Kit.newestPlanId(broken), null, JSON.stringify(broken));
});

test("the view with a count follows the model", () => {
  assert.deepEqual(Kit.changeBarView({ count: 3 }), Kit.changeBarModel(3));
  assert.deepEqual(Kit.changeBarView({ count: 0 }), Kit.changeBarModel(0));
});

test("the bar button is labelled as the way to the job list", () => {
  assert.equal(Kit.jobsLabel(), "Zu den Aufträgen");
  assert.equal(inEnglish(() => Kit.jobsLabel()), "To the jobs");
});

// --- gate of the way to the bus by the age of the reading ---

const CLOSED = { allowed: false, reason: "Auslesung zu alt für den Bus", onRead() {} };

test("a closed gate disables only the transfer, offers the new reading and names the reason in the text", () => {
  assert.deepEqual(Kit.changeBarView({ count: 3, gate: CLOSED }), {
    text: "3 Änderungen noch nicht auf den Bus übertragen · Auslesung zu alt für den Bus", buttonsDisabled: false, sendDisabled: true, readAction: true });
});

test("the bar shows only with open changes, or on error or behind a closed gate", () => {
  assert.equal(Kit.changeBarHidden({ count: 0 }), true);
  assert.equal(Kit.changeBarHidden({ count: 2 }), false);
  assert.equal(Kit.changeBarHidden({}), true);
  assert.equal(Kit.changeBarHidden({ count: 1 }), false);
  assert.equal(Kit.changeBarHidden({ count: 0, error: "x" }), false);
  assert.equal(Kit.changeBarHidden({ count: 0, gate: CLOSED }), false);
});

test("a closed gate offers the new reading also without open changes", () => {
  const view = Kit.changeBarView({ count: 0, gate: CLOSED });
  assert.deepEqual([view.text, view.buttonsDisabled, view.sendDisabled, view.readAction], ["Keine offenen Änderungen · Auslesung zu alt für den Bus", true, true, true]);
});

test("an open gate, no gate and odd gates leave the bar exactly as it was", () => {
  const plain = Kit.changeBarModel(2);
  for (const gate of [undefined, null, {}, { allowed: true }, { allowed: "no" }, "closed", 7, []]) {
    assert.deepEqual(Kit.changeBarView({ count: 2, gate }), plain, JSON.stringify(gate));
  }
});

test("a closed gate without a reason still says why", () => {
  assert.equal(Kit.changeBarView({ count: 1, gate: { allowed: false } }).text, "1 Änderung noch nicht auf den Bus übertragen · Auslesung zu alt");
  assert.equal(Kit.changeBarView({ count: 1, gate: { allowed: false, reason: "  " } }).sendDisabled, true);
});

test("changeCount adds the parameter edits of the summary", () => {
  assert.equal(Kit.changeCount([{ id: "a" }, { id: "b" }], [{ device: "d", edits: 13, saved_at: null }, { device: "e", edits: 0, saved_at: null }]), 15);
});

test("a device with only link changes (edits 0) counts nothing extra", () => {
  assert.equal(Kit.changeCount([{ id: "a" }], [{ device: "d", edits: 0, saved_at: null }]), 1);
  assert.equal(Kit.changeCount([], [{ device: "d", edits: 0, saved_at: null }]), 0);
});

test("odd answers count 0", () => {
  for (const odd of [null, undefined, {}, 5, "x"]) {
    assert.equal(Kit.changeCount(odd, odd), 0, String(odd));
    assert.equal(Kit.changeCount([], [odd, { edits: "3" }, { edits: -1 }, { edits: 1.5 }, { edits: null }]), 0, String(odd));
  }
});
