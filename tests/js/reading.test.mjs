// Tests of the pure functions in web/static/reading.js (readingAgeView, sourceLine, readOutcome, readRequest, readFailureText).
// Plain `node --test`, no DOM: the view itself is checked in the browser against the demo server.
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Reading = require(fileURLToPath(new URL("reading.js", STATIC)));
const Parameters = require(fileURLToPath(new URL("parameters.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const { readingAgeView, sourceLine, readOutcome, readRequest, readFailureText, formatTime, ageText } = Reading;

const GET = CONTRACT.endpoints["configuration.get"];
const READ = CONTRACT.endpoints["configuration.read"];
const age = (extra = {}) => ({ state: "fresh", age_hours: 3.5, transfer_allowed: true, captured_at: "2026-11-18T09:30:00+00:00", ...extra });
const NOTE_FULFILLED = "Konfigurationsentwurf für Bewegungsmelder: Die Parameter sind im Gerät angekommen, der Entwurf entfällt.";
const NOTE_OPEN = "Konfigurationsentwurf für Bewegungsmelder: Der neue Gerätestand ist die Basis, 2 Änderungen bleiben offen.";
const NOTE_DROPPED = "Konfigurationsentwurf für Bewegungsmelder: Verzögerung = 7 verworfen (Wert nicht mehr zulässig).";
const OUTCOMES = [{ kind: "fulfilled", text: NOTE_FULFILLED }, { kind: "open", text: NOTE_OPEN }, { kind: "dropped", text: NOTE_DROPPED }];

test("the contract examples fit their shapes", () => {
  assert.deepEqual(Api.validateShape(GET.response, GET.example), []);
  assert.deepEqual(Api.validateShape(READ.request, READ.example_request), []);
  assert.deepEqual(Api.validateShape(READ.response, READ.example), []);
  assert.equal(readingAgeView(GET.example.reading_age, "UTC").state, "fresh");
  assert.equal(readOutcome(READ.example).state, "ready");
});

test("a fresh reading names the time and the age and lets the transfer through", () => {
  const view = readingAgeView(age(), "UTC");
  assert.equal(view.text, "Gerät gelesen am 18.11.2026, 09:30 Uhr (vor 3 Std.)");
  assert.equal(view.deviceSource, "Gerät gelesen am 18.11.2026, 09:30 Uhr");
  assert.deepEqual([view.state, view.blocked, view.allowed, view.reason], ["fresh", false, true, ""]);
});

test("a stale reading says it is older than 24 hours, asks for a new reading and closes the gate", () => {
  const view = readingAgeView(age({ state: "stale", age_hours: 30, transfer_allowed: false }), "UTC");
  assert.match(view.text, /^Auslesung vom 18\.11\.2026, 09:30 Uhr \(vor 30 Std\.\)\. Sie ist älter als 24 Stunden/);
  assert.deepEqual([view.state, view.blocked, view.reason], ["stale", true, "Auslesung zu alt für den Bus"]);
  assert.match(readingAgeView(age({ state: "stale", age_hours: 100, transfer_allowed: false }), "UTC").text, /vor 4 Tagen/);
});

test("missing and invalid readings close the gate with their own text", () => {
  const missing = readingAgeView({ state: "missing", age_hours: null, transfer_allowed: false, captured_at: null });
  assert.equal(missing.text, "Es gibt keine gespeicherte Auslesung des Geräts. Vor dem Schreiben auslesen.");
  assert.equal(missing.deviceSource, "");
  const invalid = readingAgeView({ state: "invalid", age_hours: null, transfer_allowed: false, captured_at: "nonsense" });
  assert.equal(invalid.text, "Der Zeitpunkt der Auslesung ist ungültig. Vor dem Schreiben neu auslesen.");
  assert.deepEqual([missing.blocked, invalid.blocked], [true, true]);
});

test("a state that never allows a transfer stays closed even without the field", () => {
  for (const state of ["stale", "missing", "invalid"]) assert.equal(readingAgeView({ state }).blocked, true, state);
  assert.equal(readingAgeView({ state: "stale", transfer_allowed: true }).blocked, false);
  assert.equal(readingAgeView(age({ transfer_allowed: false })).blocked, true);
});

test("an unknown state or an odd answer is neutral with a text: no wrong claim and no throw", () => {
  for (const odd of [undefined, null, {}, [], "x", 3, { state: "paused" }, { state: "constructor" }, { state: 7 }]) {
    const view = readingAgeView(odd);
    assert.equal(view.state, "unknown", JSON.stringify(odd));
    assert.equal(view.text, "Das Alter der Auslesung ist nicht bekannt.");
    assert.equal(view.blocked, false);
  }
  assert.equal(readingAgeView({ state: "paused", transfer_allowed: false }).blocked, true);
});

test("odd values in the fields never print undefined or throw", () => {
  const view = readingAgeView({ state: "fresh", age_hours: "x", captured_at: 12, transfer_allowed: true });
  assert.equal(view.text, "Gerät gelesen (Zeitpunkt unbekannt)");
  assert.ok(!/undefined|null|NaN|\[object/.test(JSON.stringify(view)));
  assert.equal(formatTime("nope"), "");
  assert.equal(formatTime(undefined), "");
  assert.equal(formatTime("2026-11-18T09:30:00+00:00", "Not/AZone"), "");
});

test("the age text rounds down and switches to days after two days", () => {
  assert.deepEqual([0.2, 1, 23.9, 47.9, 48, 100].map(ageText), ["vor weniger als 1 Std.", "vor 1 Std.", "vor 23 Std.", "vor 47 Std.", "vor 2 Tagen", "vor 4 Tagen"]);
  assert.deepEqual([-1, NaN, null, "3", undefined].map(ageText), ["", "", "", "", ""]);
});

test("sourceLine gives the device value its time, everything else keeps its text", () => {
  const reading = readingAgeView(age(), "UTC");
  const hit = (source) => Parameters.hitView({ id: "P", label: "L", source });
  assert.equal(sourceLine(hit("gerät"), reading), "Gerät gelesen am 18.11.2026, 09:30 Uhr");
  assert.equal(sourceLine(hit("standard"), reading), "Standard laut Hersteller");
  assert.equal(sourceLine(hit("entwurf"), reading), "Entwurf");
  assert.equal(sourceLine(hit("neu"), reading), "Herkunft unbekannt");
  assert.equal(sourceLine(hit("gerät"), readingAgeView({ state: "missing" })), "Gerät gelesen");
  for (const odd of [undefined, null, {}, "x"]) assert.equal(sourceLine(odd, odd), "");
});

test("the outcome sorts the notes into fulfilled, open and dropped and counts them", () => {
  const model = readOutcome({ saved: true, dropped_plans: [], object_changes: [NOTE_FULFILLED, NOTE_OPEN, NOTE_DROPPED, "Objekt 3 wurde angepasst."], draft_outcomes: OUTCOMES });
  assert.deepEqual(model.lines.map((line) => [line.kind, line.label]), [["fulfilled", "erfüllt"], ["open", "bleibt offen"], ["dropped", "verworfen"], ["info", ""]]);
  assert.equal(model.lines[2].text, NOTE_DROPPED);
  assert.equal(model.summary, "Entwürfe: 1 erfüllt, 1 bleibt offen, 1 verworfen");
  assert.equal(model.droppedText, "");
});

test("the kind comes from draft_outcomes, never from the text", () => {
  const english = "Configuration draft for motion sensor: The new device state is the base, 1 change stays open.";
  const model = readOutcome({ saved: true, object_changes: [english, NOTE_FULFILLED], draft_outcomes: [{ kind: "open", text: english }, { kind: "odd", text: NOTE_FULFILLED }, null, "x"] });
  assert.deepEqual(model.lines.map((line) => line.kind), ["open", "info"]);
});

test("a note that is not about a draft is never counted as one", () => {
  const model = readOutcome({ saved: true, dropped_plans: [], object_changes: ["Objekt verworfen, Entwurf entfällt, Änderungen bleiben offen"] });
  assert.deepEqual(model.lines.map((line) => line.kind), ["info"]);
  assert.equal(model.summary, "Es gab keinen Entwurf zu prüfen.");
});

test("dropped plans of the change bar are named, with the singular", () => {
  assert.equal(readOutcome({ saved: true, dropped_plans: ["a"], object_changes: [] }).droppedText, "1 Änderung der Änderungsleiste gilt nach der neuen Auslesung nicht mehr.");
  assert.equal(readOutcome({ saved: true, dropped_plans: ["a", "b"] }).droppedText, "2 Änderungen der Änderungsleiste gelten nach der neuen Auslesung nicht mehr.");
});

test("an empty or broken answer gives a state with a text, never a throw", () => {
  assert.equal(readOutcome({ saved: true, dropped_plans: [], object_changes: [] }).summary, "Es gab keinen Entwurf zu prüfen.");
  assert.equal(readOutcome({ saved: true }).state, "ready");
  for (const odd of [undefined, null, [], "x", {}, { saved: false }, { saved: "yes" }]) {
    const model = readOutcome(odd);
    assert.equal(model.state, "error", JSON.stringify(odd));
    assert.match(model.message, /Ergebnis konnte aber nicht gelesen werden/);
  }
  assert.deepEqual(readOutcome({ saved: true, object_changes: [1, null, "", "  ", {}] }).lines, []);
});

test("the request carries only the fingerprint and the failure text is the server text or a German fallback", () => {
  assert.deepEqual(readRequest("abc"), { fingerprint: "abc" });
  assert.deepEqual(readRequest(undefined), { fingerprint: "" });
  assert.equal(readFailureText({ ok: false, status: 409, error: { message: "Der Bus ist nicht verbunden." } }), "Der Bus ist nicht verbunden.");
  for (const odd of [undefined, null, {}, { error: {} }, { error: { message: "  " } }]) assert.match(readFailureText(odd), /Das Auslesen ist fehlgeschlagen/);
});

test("in English the reading age, its gate reason and the outcome are the texts of the code, with the locale for the time", () => {
  inEnglish(() => {
    const fresh = readingAgeView(age(), "UTC");
    assert.equal(fresh.text, "Read from the device on 11/18/2026, 09:30 (3 h ago)");
    const stale = readingAgeView(age({ state: "stale", age_hours: 100, transfer_allowed: false }), "UTC");
    assert.deepEqual([stale.reason, ageText(100), ageText(0.5)], ["Reading too old for the bus", "4 days ago", "less than 1 h ago"]);
    assert.equal(readingAgeView({ state: "missing", transfer_allowed: false }).text, "There is no stored reading of the device. Read it before writing.");
    const outcome = readOutcome({ saved: true, object_changes: [NOTE_FULFILLED, NOTE_OPEN, NOTE_DROPPED], draft_outcomes: OUTCOMES, dropped_plans: ["a"] });
    assert.equal(outcome.summary, "Drafts: 1 fulfilled, 1 stays open, 1 dropped");
    assert.equal(outcome.droppedText, "1 change of the change bar no longer applies after the new reading.");
    assert.equal(readFailureText(null), "The reading failed. The previous reading stays.");
  });
});
