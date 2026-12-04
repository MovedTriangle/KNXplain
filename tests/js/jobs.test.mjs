// Tests of the pure functions in web/static/jobs.js (job list, detail, joint review, batch, job texts). Plain `node --test`, no DOM: the
// view itself is checked in the browser against the showcase server.
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Jobs = require(fileURLToPath(new URL("jobs.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const E = CONTRACT.endpoints;
const { statusTable, stopRule, connectionLost, isRunning, canRecover, statusText, jobView, changeGroups, selection, readingPlan, readBody, readingNotes, detailModel, downloadModes, batchBody, reviewModel, canStart,
  executeBody, batchView, removeNotice, dryRunView } = Jobs;

const ORDER = E["jobs.list"].example[0];
const order = (extra = {}) => ({ ...ORDER, address: null, ...extra }); // titles without address unless a test sets one
const config = (extra = {}) => ({ ...E["configuration-draft.list"].example[0], ...extra });
const PREVIEW = { batch_token: "t", batch_digest: "d", mode: "simulation", rejected: [],
  devices: [{ device_id: "a", name: "Schaltaktor", address: "1.1.5", serial_number: "0083:1234", download_mode: "full", changes: [{ label: "Kanal A › Funktion", device_value: "0", requested: "1" }], communication_changes: [] },
    { device_id: "b", name: "Taster", address: "1.1.6", download_mode: "par", changes: [], communication_changes: [{ links: [1, 2], flags: { x: 1 } }] }] };
const ODD = [undefined, null, {}, [], 5, "x"];

test("in English the approval, the stop rule and the counts say the same as the German", () => {
  inEnglish(() => {
    const real = reviewModel({ ...PREVIEW, mode: "real" });
    assert.equal(real.confirmText, "Program 2 devices with the complete programming sequence and final restart. The devices are programmed one after the other. The job stops at the first error.");
    assert.equal(real.startLabel, "Program 2 devices now");
    assert.equal(reviewModel(PREVIEW).confirmText, "Check 2 devices on the virtual counterpart only. No device is changed.");
    assert.equal(connectionLost(), "Check job status after reload, do not program again unchecked.");
    assert.equal(statusText("completion_pending"), "Intended content confirmed; final restart not verified. A new explicit approval is required.");
    assert.equal(batchView({ status: "stopped", devices: [] }).text, "The job stopped at the first error. The remaining devices were not started.");
    assert.equal(readingNotes({ dropped_plans: ["a"] })[0], "1 planned change no longer applies after the new reading.");
  });
});

// Two devices share the function "Küche Licht" (plan a1b2c3d4): one change, two devices. The actuator has its own parameter change too.
const LINK = (device, label) => ({ kind: "link", label, before: "–", after: "1/1/7 Licht Küche", plan_id: "a1b2c3d4", note: "Funktion „Küche Licht“" });
const ACTUATOR = order({ device: "act", name: "Schaltaktor", updated_at: "2026-11-29T10:05:00+00:00",
  changes: [{ kind: "parameter", label: "Kanal A › Funktion", before: "0", after: "1", plan_id: null, note: null }, LINK("act", "Kanal A Schalten")] });
const BUTTON = order({ device: "btn", name: "Taster", space_id: "R-2", updated_at: "2026-11-29T11:00:00+00:00", changes: [LINK("btn", "Taste 1 Schalten")] });
const DIMMER = order({ device: "dim", name: "Dimmer", updated_at: "2026-11-29T09:00:00+00:00", changes: [{ kind: "parameter", label: "Kanal 1 › Min", before: "1", after: "5", plan_id: null }] });

test("the list is grouped by change: one function over two devices is one row", () => {
  const model = changeGroups([ACTUATOR, BUTTON, DIMMER], { rooms: { "R-1": "Küche", "R-2": "Flur" } });
  assert.equal(model.state, "ready");
  assert.deepEqual(model.groups.map((group) => [group.title, group.kindText, group.deviceText]), [
    ["Funktion „Küche Licht“", "Verknüpfung", "2 Geräte"], ["Schaltaktor", "Parameter", "1 Gerät"], ["Dimmer", "Parameter", "1 Gerät"]]);
  const [light] = model.groups;
  assert.deepEqual(light.devices.map((device) => [device.title, device.room, device.changes.map((change) => change.label)]), [
    ["Schaltaktor", "Küche", ["Kanal A Schalten"]], ["Taster", "Flur", ["Taste 1 Schalten"]]]);
  assert.deepEqual([light.status, light.statusText, light.selectable], ["created", "Erstellt", true]);
  assert.ok(light.time);
  assert.equal(light.detailsLabel, "2 Geräte von Verknüpfung Funktion „Küche Licht“ anzeigen");
});

test("two devices with the same name differ by their address, an unknown time says so", () => {
  const twins = [order({ device: "p1", name: "Präsenzmelder", address: "1.1.20", updated_at: null, changes: [DIMMER.changes[0]] }),
    order({ device: "p2", name: "Präsenzmelder", address: "1.1.21", changes: [DIMMER.changes[0]] })];
  const model = changeGroups(twins, {});
  assert.deepEqual(model.groups.map((group) => group.title).sort(), ["Präsenzmelder (1.1.20)", "Präsenzmelder (1.1.21)"]);
  assert.equal(model.groups.find((group) => group.title.endsWith("1.1.20)")).time, "unbekannt");
});

test("a change is as far as its least advanced device and cannot be chosen while one runs", () => {
  const [group] = changeGroups([ACTUATOR, { ...BUTTON, status: "running" }], {}).groups;
  assert.deepEqual([group.status, group.selectable], ["running", false]);
});

test("a link without a plan and a parameter change get their own rows per device", () => {
  const model = changeGroups([order({ device: "x", name: "X", changes: [{ kind: "link", label: "O", before: "–", after: "1/1/1", plan_id: null }] })], {});
  assert.deepEqual(model.groups.map((group) => [group.kindText, group.title]), [["Verknüpfung", "X"]]);
});

test("every row that can be taken back names what discards it, a running one and a plan-less link do not", () => {
  const { groups } = changeGroups([ACTUATOR, BUTTON, DIMMER], {});
  const byKey = Object.fromEntries(groups.map((group) => [group.key, group.discard]));
  assert.deepEqual(byKey, { "plan:a1b2c3d4": { planId: "a1b2c3d4" }, "param:act": { device: "act" }, "param:dim": { device: "dim" } });
  const running = changeGroups([{ ...DIMMER, status: "running" }], {}).groups[0];
  assert.equal(running.discard, null);
  const bare = changeGroups([order({ device: "x", name: "X", changes: [{ kind: "link", label: "O", before: "–", after: "1/1/1", plan_id: null }] })], {}).groups[0];
  assert.equal(bare.discard, null);
});

test("done devices show only with the filter", () => {
  const done = order({ device: "old", name: "Alt", status: "done", changes: [] });
  assert.deepEqual([changeGroups([ACTUATOR, done], {}).hidden, changeGroups([ACTUATOR, done], {}).done.length], [1, 0]);
  assert.deepEqual(changeGroups([ACTUATOR, done], { showDone: true }).done.map((item) => item.title), ["Alt"]);
  assert.equal(changeGroups([done], {}).state, "empty");
});

test("an empty list says how a change comes about, a broken one is an error", () => {
  assert.equal(changeGroups([], {}).state, "empty");
  assert.match(changeGroups([], {}).message, /gespeicherte Änderung/);
  assert.equal(changeGroups(null, {}).state, "error");
});

test("choosing a change also takes every change on the same devices", () => {
  const { groups } = changeGroups([ACTUATOR, BUTTON, DIMMER], {});
  const light = selection(groups, ["plan:a1b2c3d4"]);
  assert.deepEqual([...light.keys].sort(), ["param:act", "plan:a1b2c3d4"]);
  assert.deepEqual(light.devices.sort(), ["act", "btn"]);
  assert.deepEqual(light.added, ["Parameter Schaltaktor"]);
  const dimmer = selection(groups, ["param:dim"]);
  assert.deepEqual([dimmer.devices, dimmer.added], [["dim"], []]);
  assert.deepEqual(selection(groups, ["unknown"]).devices, []);
});

test("a stale, missing or broken reading is read again before the review, with a bus", () => {
  const fresh = { ...ACTUATOR, reading: { state: "fresh", transfer_allowed: true } };
  const stale = { ...BUTTON, reading: { state: "stale", transfer_allowed: false } };
  const none = { ...DIMMER, reading: null };
  const plan = readingPlan([fresh, stale, none], ["act", "btn", "dim"], { real_available: true });
  assert.deepEqual(plan.read.map((item) => [item.device, item.reason]), [["btn", "Auslesung älter als 24 Stunden"], ["dim", "Auslesung unbekannt"]]);
  assert.deepEqual(plan.noBus, []);
  const offline = readingPlan([fresh, stale], ["act", "btn"], { real_available: false });
  assert.deepEqual([offline.read, offline.noBus.map((item) => item.title)], [[], ["Taster"]]);
  assert.deepEqual(readingPlan([fresh], ["act"], { real_available: true }), { read: [], noBus: [] });
});

test("what a new reading did to the drafts is shown word for word", () => {
  assert.deepEqual(readingNotes(E["configuration.read"].example), E["configuration.read"].example.object_changes.filter((text) => text.trim()));
  assert.deepEqual(readingNotes({ object_changes: ["Konfigurationsentwurf entfällt: erfüllt"], dropped_plans: ["a", "b"] }),
    ["Konfigurationsentwurf entfällt: erfüllt", "2 geplante Änderungen entfallen nach der neuen Auslesung."]);
  assert.deepEqual(readingNotes({ dropped_plans: ["a"] }), ["1 geplante Änderung entfällt nach der neuen Auslesung."]);
  for (const odd of ODD) assert.deepEqual(readingNotes(odd), [], JSON.stringify(odd));
});

test("the reading body carries the fingerprint of the draft", () => {
  assert.deepEqual(readBody([config()], config().device), { fingerprint: config().fingerprint });
  assert.deepEqual(readBody([], "x"), { fingerprint: "" });
});

test("status is never color only", () => {
  for (const [name, value] of Object.entries(statusTable())) assert.ok(value.text && value.sign, name);
});

test("a failed job without changes cannot be chosen: there is no draft left", () => {
  assert.equal(detailModel([order({ status: "failed", changes: [] })], ORDER.device, {}).selectable, false);
  assert.equal(detailModel([order({ status: "failed" })], ORDER.device, {}).selectable, true);
});

test("detail shows before and after", () => {
  const detail = detailModel([ORDER], ORDER.device, {});
  assert.equal(detail.state, "ready");
  assert.deepEqual(detail.changes.map((change) => change.text), ["Kanal A › Funktion: 0 → 1", "Kanal A Schalten: 1/1/6 Licht EG → 1/1/6 Licht EG, 1/1/7 Licht Küche"]);
  assert.deepEqual(detail.changes.map((change) => change.planId), ["", "a1b2c3d4"]);
  assert.equal(detailModel([ORDER], "other", {}).state, "missing");
  const failed = detailModel([order({ status: "failed", job: { id: "j", detail: "Gerät antwortet nicht.", checked: true, recover: true } })], ORDER.device, {});
  assert.deepEqual([failed.job.detail, failed.job.recover, failed.job.checkedText], ["Gerät antwortet nicht.", true, "Nach der letzten Änderung virtuell geprüft."]);
});

test("batch body leaves out devices without a configuration draft", () => {
  const body = batchBody([config().device, "unknown", config().device], [config()], {});
  assert.equal(body.mode, "simulation");
  assert.deepEqual(body.devices, [{ device_id: config().device, fingerprint: config().fingerprint, parameters: config().proposals, download_options: {}, download_mode: "full" }]);
  assert.deepEqual(Api.validateShape(E["programming.batch.preview"].request, body), []);
});

test("batch body keeps the expert scope of one device, a real run is always full", () => {
  const modes = { [config().device]: "grp" };
  assert.deepEqual(batchBody([config().device], [config()], { modes }).devices[0].parameters, {});
  assert.equal(batchBody([config().device], [config()], { modes }).devices[0].download_mode, "grp");
  assert.equal(batchBody([config().device], [config()], { mode: "real", modes }).devices[0].download_mode, "full");
  assert.equal(batchBody([config().device], [config()], { mode: "other" }).mode, "simulation");
});

test("the download modes come from the device profile and auto only when it makes sense", () => {
  assert.deepEqual(downloadModes(config()).map((mode) => mode.value), ["full", "par", "auto"]);
  assert.equal(downloadModes(config({ download_options: { x: "1" } })).find((mode) => mode.value === "auto").disabled, true);
  assert.deepEqual(downloadModes(null).map((mode) => mode.value), ["full"]);
});

test("review names every device and its changes", () => {
  const review = reviewModel(PREVIEW);
  assert.equal(review.state, "ready");
  assert.deepEqual(review.devices.map((device) => device.title), ["Schaltaktor (1.1.5)", "Taster (1.1.6)"]);
  assert.deepEqual(review.devices[0].changes, ["Kanal A › Funktion: 0 → 1"]);
  assert.match(review.devices[1].header, /Nur Parameter/);
  assert.deepEqual(review.devices[1].communication, ["Kommunikation: 2 Verknüpfungen und Flags für 1 Objekt prüfen"]);
  assert.match(review.confirmText, /^2 Geräte ausschließlich an der virtuellen Gegenstelle prüfen/);
  assert.equal(review.real, false);
  assert.deepEqual(reviewModel({ ...PREVIEW, rejected: [{ device_id: "c", name: "Dimmer", detail: "Keine Auslesung." }] }).rejected, ["Dimmer: Keine Auslesung."]);
});

test("the review names the fields it skips because they have no device memory, as a note and not as an error", () => {
  const review = reviewModel({ ...PREVIEW, devices: [{ ...PREVIEW.devices[0], not_written: ["Variant"] }, PREVIEW.devices[1]] });
  assert.equal(review.state, "ready");
  assert.deepEqual(review.devices[0].notWritten, ["Wird nicht ins Gerät geschrieben (kein Speicher im Gerät): Variant"]);
  assert.deepEqual(review.devices[1].notWritten, []);
});

test("a change without device memory says it stays in the project", () => {
  const [group] = changeGroups([order({ device: "ps", name: "Netzteil", changes: [{ kind: "parameter", label: "Variant › Variant", before: "0", after: "1",
    plan_id: null, written: false }, { kind: "parameter", label: "Grenzwert", before: "1", after: "2", plan_id: null, written: true }] })], {}).groups;
  assert.deepEqual(group.devices[0].changes.map((change) => change.notWrittenText),
    ["Wird nicht ins Gerät geschrieben (kein Speicher im Gerät). Bleibt im Projekt.", ""]);
});

test("review of a real batch says it stops at the first error", () => {
  const review = reviewModel({ ...PREVIEW, mode: "real" });
  assert.equal(review.real, true);
  assert.ok(review.confirmText.includes(stopRule()));
  assert.equal(stopRule(), "Die Geräte werden nacheinander programmiert. Beim ersten Fehler hält der Auftrag an.");
  assert.equal(review.startLabel, "2 Geräte jetzt programmieren");
  assert.equal(reviewModel({ ...PREVIEW, mode: "maybe" }).real, false);
});

test("a broken review cannot start", () => {
  for (const odd of [...ODD, { ...PREVIEW, batch_token: "" }, { ...PREVIEW, devices: [] }]) assert.equal(reviewModel(odd).state, "error", JSON.stringify(odd));
  assert.equal(canStart(PREVIEW, true), true);
  assert.equal(canStart(PREVIEW, false), false);
  assert.equal(canStart({ batch_token: "t" }, true), false);
  assert.deepEqual(executeBody(PREVIEW, true), { batch_token: "t", batch_digest: "d", confirmed: true });
  assert.equal(executeBody(null, true).batch_token, "");
});

test("batch after a failure shows the rest as not started", () => {
  const view = batchView({ status: "stopped", devices: [{ name: "Aktor", status: "failed_before_write", detail: "Gerät antwortet nicht." }, { name: "Taster", status: "waiting" },
    { name: "Dimmer", status: "not_started" }] });
  assert.equal(view.running, false);
  assert.match(view.text, /beim ersten Fehler angehalten/);
  assert.deepEqual(view.devices.map((device) => device.statusText), ["Vor dem Schreiben abgebrochen: Gerät antwortet nicht.", "Nicht gestartet", "Nicht gestartet"]);
  const running = batchView({ status: "running", devices: [{ name: "Taster", status: "waiting" }] });
  assert.deepEqual([running.running, running.devices[0].statusText], [true, "Wartet"]);
  assert.equal(batchView(E["programming.batch.status"].example).devices[1].statusText, "Nicht gestartet");
});

test("the job texts follow the status and an unknown status is shown as it is", () => {
  assert.equal(statusText("programming"), "Gerät wird programmiert");
  assert.equal(statusText("constructor"), "Status: constructor");
  assert.equal(statusText(undefined), "Status unbekannt");
  const unclear = jobView({ job_id: "j", status: "delivery_unknown", simulated: false, error: "Zeitüberschreitung" });
  assert.deepEqual([unclear.recover, unclear.error], [true, "Zeitüberschreitung"]);
  assert.equal(jobView({ job_id: "j", status: "queued" }).running, true);
  assert.equal(jobView(null).text, "Status unbekannt · Auftrag ohne Kennung");
});

test("canRecover only for jobs on the device in one of the four open states", () => {
  for (const status of ["interrupted", "delivery_unknown", "local_pending", "device_verified"]) assert.equal(canRecover({ simulated: false, status }), true, status);
  assert.equal(canRecover({ simulated: true, status: "interrupted" }), false);
  for (const odd of ODD) assert.equal(canRecover(odd), false, JSON.stringify(odd));
});

test("isRunning knows the five running states and nothing else", () => {
  for (const status of ["queued", "reading_before", "programming", "reading_after", "resolving"]) assert.equal(isRunning(status), true, status);
  for (const status of ["completed", "failed_before_write", "", undefined, null, 5]) assert.equal(isRunning(status), false, String(status));
});

test("the connection loss text never suggests a new attempt", () => {
  assert.match(connectionLost(), /nicht ungeprüft erneut programmieren/);
});

test("a removal that is refused says that other changes depend on it", () => {
  assert.equal(removeNotice({ ok: true }).kind, "ok");
  assert.equal(removeNotice({ ok: false, status: 409, error: { message: "Spätere Pläne hängen davon ab." } }).message, "Andere Änderungen hängen davon ab. Spätere Pläne hängen davon ab.");
  assert.equal(removeNotice(undefined).kind, "error");
});

test("the dry run lists each device with a status text", () => {
  const view = dryRunView({ devices: [{ name: "Aktor", status: "ok", reasons: [], warnings: [] }, { status: "future" }], written: false });
  assert.deepEqual(view.devices.map((device) => device.statusText), ["Die Tabellen würden sich ändern", "Ergebnis: future"]);
  assert.equal(dryRunView({ devices: [] }).state, "empty");
});

test("odd answers never throw", () => {
  for (const odd of ODD) {
    for (const call of [() => changeGroups(odd, odd), () => selection(odd, odd), () => readingPlan(odd, odd, odd), () => readBody(odd, odd), () => detailModel(odd, odd, odd), () => batchBody(odd, odd, odd), () => reviewModel(odd), () => batchView(odd),
      () => jobView(odd), () => downloadModes(odd), () => dryRunView(odd), () => removeNotice(odd), () => executeBody(odd, odd)]) {
      assert.doesNotThrow(call, JSON.stringify(odd));
    }
  }
  assert.equal(changeGroups([null, 5, { device: "" }], {}).state, "empty");
});

