// Tests of the pure functions in web/static/monitor.js (eventRow, monitorModel, groupBurst, applyFilters, telegramRate, toCsv, ...).
// Plain `node --test`, no DOM: the view itself is checked in the browser against the demo server (`--telegrams`).
import { inEnglish } from "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Monitor = require(fileURLToPath(new URL("monitor.js", STATIC)));
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const CONTRACT = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const { eventRow, messageFrom, appendRow, monitorModel, groupBurst, applyFilters, choices, telegramRate, toCsv, detailView, rowText,
  unknownText, connectionText, MAX_ROWS, BURST_RATE, facets, replyTo, rateText, UNKNOWN_FUNCTION, FACET_LIMIT } = Monitor;

const EVENT = CONTRACT.events["bus.event"];
const msg = (extra = {}) => ({ ...EVENT.example, ...extra });
const rowOf = (extra = {}, seq = 1, arrived = 1000) => eventRow(msg(extra), seq, arrived);

test("the contract example fits its shape and becomes a known row with its plain text", () => {
  assert.deepEqual(Api.validateShape(EVENT.shape, EVENT.example), []);
  const row = rowOf();
  assert.equal(row.plain, "Taster Küche, Wippe 1 schaltet Deckenlicht Küche: Ein");
  assert.deepEqual([row.known, row.function, row.room, row.senderName, row.count], [true, "Deckenlicht Küche", "Haus › EG › Küche", "Taster Küche", 1]);
  assert.equal(row.timeText, "12:00:00.123");
});

test("a telegram without a function is unknown and still has a printable line", () => {
  const row = rowOf({ function: null, room: null, plain: null, sender_name: null, value: "Switch.ON", source_name: "" });
  assert.equal(row.known, false);
  assert.equal(row.function, null);
  assert.equal(row.plain, "1.1.2 → 1/0/10: Switch.ON");
  assert.ok(!/undefined|null|\[object/.test(Object.values(row).filter((value) => typeof value === "string").join(" ")));
});

test("missing optional fields and an unknown service never print undefined", () => {
  const row = eventRow({ destination: "1/1/1" }, 1, 0);
  assert.deepEqual([row.known, row.timeText, row.serviceText], [false, "", "Dienst unbekannt"]);
  assert.equal(row.plain, "Unbekannter Sender → 1/1/1");
  assert.equal(rowOf({ service: "Wake" }).serviceText, "Wake");
  assert.deepEqual([rowOf({ service: "Write" }).serviceText, rowOf({ service: "Read" }).serviceText, rowOf({ service: "Response" }).serviceText], ["schreibt", "liest", "antwortet"]);
});

test("a message that is no telegram is skipped, never thrown", () => {
  for (const odd of [null, undefined, 5, "x", [], {}, { destination: 5 }, { destination: "" }]) assert.equal(eventRow(odd, 1, 0), null, JSON.stringify(odd));
  assert.equal(messageFrom("not json"), null);
  assert.equal(messageFrom("[1]"), null);
  assert.equal(messageFrom(JSON.stringify(EVENT.example)).destination, "1/0/10");
});

test("the rows kept are limited to MAX_ROWS and the oldest fall out", () => {
  let rows = [];
  for (let seq = 1; seq <= MAX_ROWS + 50; seq += 1) rows = appendRow(rows, rowOf({}, seq));
  assert.equal(rows.length, MAX_ROWS);
  assert.equal(rows[0].seq, 51);
  assert.equal(rows[MAX_ROWS - 1].seq, MAX_ROWS + 50);
});

test("a burst of one address becomes one row with a counter, a slow stream stays as it is", () => {
  const rows = Array.from({ length: 1000 }, (_, index) => rowOf({}, index + 1));
  const merged = groupBurst(rows, 1000);
  assert.equal(merged.length, 1);
  assert.deepEqual([merged[0].count, merged[0].seq], [1000, 1000]);
  assert.equal(groupBurst(rows, BURST_RATE - 1).length, 1000);
  assert.equal(groupBurst(rows, BURST_RATE).length, 1);
});

test("a burst keeps different addresses apart and orders by the latest telegram", () => {
  const rows = [rowOf({ destination: "1/1/1" }, 1), rowOf({ destination: "1/1/2" }, 2), rowOf({ destination: "1/1/1" }, 3)];
  const merged = groupBurst(rows, 100);
  assert.deepEqual(merged.map((row) => [row.destination, row.count, row.seq]), [["1/1/2", 1, 2], ["1/1/1", 2, 3]]);
  for (const odd of [undefined, null, "x", {}]) assert.deepEqual(groupBurst(odd, 100), []);
  assert.equal(groupBurst(rows, "fast").length, 3);
  assert.equal(groupBurst(rows, NaN).length, 3);
});

test("the rate counts the telegrams of the last second", () => {
  const rows = [0, 500, 1500, 1900, 2000].map((arrived, index) => rowOf({}, index, arrived));
  assert.equal(telegramRate(rows, 2000), 3);
  assert.equal(telegramRate(rows, 100000), 0);
  assert.equal(telegramRate(undefined, 5), 0);
});

test("the filters room, function and sender combine with AND and ignore case and umlauts", () => {
  const rows = [rowOf({ room: "Haus › EG › Küche", function: "Deckenlicht", sender_name: "Taster A" }, 1),
    rowOf({ room: "Haus › EG › Küche", function: "Steckdose", sender_name: "Taster A" }, 2),
    rowOf({ room: "Haus › EG › Bad", function: "Deckenlicht", sender_name: "Taster B" }, 3), rowOf({ room: null, function: null, sender_name: null }, 4)];
  const seqs = (chips) => applyFilters(rows, chips).map((row) => row.seq);
  assert.deepEqual(seqs({}), [1, 2, 3, 4]);
  assert.deepEqual(seqs({ room: "haus › eg › kuche" }), [1, 2]);
  assert.deepEqual(seqs({ room: "Haus › EG › Küche", function: "Deckenlicht" }), [1]);
  assert.deepEqual(seqs({ room: "Haus › EG › Küche", function: "Deckenlicht", sender: "Taster B" }), []);
  assert.deepEqual(seqs({ sender: "taster a", room: "", function: "  " }), [1, 2]);
  assert.deepEqual(seqs({ sender: "1.1.2" }), [4]); // no sender name: the individual address is the sender
  assert.deepEqual(applyFilters(undefined, { room: "x" }), []);
  assert.deepEqual(seqs(null), [1, 2, 3, 4]);
});

test("the choices of a filter are the distinct values, sorted, without empty ones", () => {
  const rows = [rowOf({ room: "B" }, 1), rowOf({ room: "A" }, 2), rowOf({ room: "B" }, 3), rowOf({ room: null }, 4)];
  assert.deepEqual(choices(rows, "room"), ["A", "B"]);
  assert.deepEqual(choices(rows, "nonsense"), []);
});

test("the model of an empty or broken list is a state with a text", () => {
  const empty = monitorModel([], {});
  assert.deepEqual([empty.state, empty.rows.length, empty.unknown], ["empty", 0, 0]);
  assert.match(empty.message, /Noch keine Telegramme/);
  for (const odd of [undefined, null, {}, "x", 3]) {
    const model = monitorModel(odd, {});
    assert.equal(model.state, "error", String(odd));
    assert.match(model.message, /nicht gelesen werden/);
  }
});

test("the model counts the telegrams without a known function and respects the filters", () => {
  const list = [msg(), msg({ function: null, room: null }), msg({ function: null, room: null }), 7, { destination: 3 }];
  const model = monitorModel(list, {});
  assert.deepEqual([model.state, model.rows.length, model.unknown], ["ready", 3, 2]);
  assert.equal(model.unknownText, "Telegramme ohne bekannte Funktion: 2");
  const filtered = monitorModel(list, { chips: { function: "Deckenlicht Küche" } });
  assert.deepEqual([filtered.rows.length, filtered.unknown], [1, 0]);
  assert.match(monitorModel(list, { chips: { room: "Gibt es nicht" } }).message, /Kein Telegramm passt zu den Filtern/);
});

test("the model shows a burst as one row", () => {
  const list = Array.from({ length: 300 }, () => msg());
  assert.equal(monitorModel(list, { rate: 300 }).rows.length, 1);
  assert.equal(monitorModel(list, { rate: 3 }).rows.length, MAX_ROWS);
});

test("the text of a row follows the mode: plain text or raw data", () => {
  const row = rowOf();
  assert.equal(rowText(row, "plain"), "Taster Küche, Wippe 1 schaltet Deckenlicht Küche: Ein");
  assert.equal(rowText(row, "raw"), "1.1.2 → 1/0/10  Write  0x01");
  assert.equal(rowText(row, "other"), rowText(row, "plain"));
  assert.equal(rowText({ ...row, count: 7 }, "plain"), "Taster Küche, Wippe 1 schaltet Deckenlicht Küche: Ein (7×)");
  assert.equal(rowText(null, "raw"), "");
});

test("the detail lists the facts and says so when there is no function", () => {
  const facts = Object.fromEntries(detailView(rowOf()).map((fact) => [fact.label, fact.value]));
  assert.deepEqual([facts.Funktion, facts.Raum, facts.Zieladresse, facts.Rohdaten], ["Deckenlicht Küche", "Haus › EG › Küche", "1/0/10", "0x01"]);
  const unknown = Object.fromEntries(detailView(rowOf({ function: null, room: null })).map((fact) => [fact.label, fact.value]));
  assert.equal(unknown.Funktion, "ohne bekannte Funktion");
  assert.deepEqual(detailView(null), []);
});

test("the CSV has a header, quotes what needs it and defuses formulas", () => {
  const csv = toCsv([rowOf({ plain: 'Sagt "Hallo"; und mehr', sender_name: "=1+1" })]);
  const [header, line, end] = csv.split("\r\n");
  assert.equal(header, "Zeit;Sender;Adresse;Ziel;Dienst;Wert;Einheit;Rohdaten;Funktion;Raum;Text;Anzahl");
  assert.ok(line.includes("'=1+1"));
  assert.ok(line.includes('"Sagt ""Hallo""; und mehr"'));
  assert.equal(end, "");
  assert.equal(toCsv(undefined), `${header}\r\n`);
});

test("the connection texts name every state and never print undefined", () => {
  assert.equal(connectionText("open"), "Verbunden. Neue Telegramme erscheinen oben.");
  for (const state of ["connecting", "closed", "failed", "paused", undefined, "x"]) assert.match(connectionText(state), /\S/);
  assert.equal(unknownText(0), "Telegramme ohne bekannte Funktion: 0");
  assert.equal(unknownText("x"), "Telegramme ohne bekannte Funktion: 0");
});

// --- board layout: columns, several values per filter, counts and the reply ---

test("a row has the texts of the table columns: function (or the address name) and value", () => {
  const row = rowOf();
  assert.deepEqual([row.functionText, row.valueText, row.functionId], ["Deckenlicht Küche", "Ein", EVENT.example.function_id]);
  const unknown = rowOf({ function: null, function_id: null, plain: null, destination_name: "Küche-Licht", value: "21.5", unit: "°C" });
  assert.deepEqual([unknown.functionText, unknown.valueText, unknown.functionId], ["Küche-Licht", "21.5 °C", null]);
  assert.equal(rowOf({ function: null, destination_name: "", value: null, raw: "0x40" }).valueText, "0x40");
  assert.equal(rowOf({ function: null, destination_name: "" }).functionText, "1/0/10");
  assert.equal(rowOf({ value: "Switch.OFF" }).valueText, "Aus");
});

test("a filter may hold several values: any of them, and the groups still combine with AND", () => {
  const rows = [rowOf({ room: "Küche", function: "Licht" }, 1), rowOf({ room: "Bad", function: "Licht" }, 2), rowOf({ room: "Flur", function: "Heizung" }, 3), rowOf({ room: null, function: null }, 4)];
  const seqs = (chips) => applyFilters(rows, chips).map((row) => row.seq);
  assert.deepEqual(seqs({ room: ["Küche", "Bad"] }), [1, 2]);
  assert.deepEqual(seqs({ room: ["küche", "FLUR"], function: ["Heizung", "Licht"] }), [1, 3]);
  assert.deepEqual(seqs({ room: [] }), [1, 2, 3, 4]);
  assert.deepEqual(seqs({ function: [UNKNOWN_FUNCTION] }), [4]);
  assert.deepEqual(seqs({ function: ["Licht", UNKNOWN_FUNCTION] }), [1, 2, 4]);
  assert.deepEqual(seqs({ room: "Küche" }), [1]); // a single text still works
});

test("the facets count the rows per value, the biggest first, the unknown function as its own entry", () => {
  const rows = [rowOf({ room: "Küche", function: "Licht" }, 1), rowOf({ room: "Küche", function: "Licht" }, 2), rowOf({ room: "Bad", function: null }, 3), rowOf({ room: null, function: null, sender_name: "Taster" }, 4)];
  const found = facets(rows);
  assert.deepEqual(found.room, [{ value: "Küche", label: "Küche", count: 2 }, { value: "Bad", label: "Bad", count: 1 }]);
  assert.deepEqual(found.function, [{ value: "Licht", label: "Licht", count: 2 }, { value: UNKNOWN_FUNCTION, label: "Unbekannt", count: 2 }]);
  assert.equal(found.sender.find((entry) => entry.value === "Taster").count, 1);
  assert.deepEqual(facets(undefined), { room: [], function: [], sender: [] });
  const many = Array.from({ length: 30 }, (_, index) => rowOf({ room: `Raum ${index}` }, index));
  assert.equal(facets(many).room.length, FACET_LIMIT);
});

test("the reply is the next telegram of another sender within half a second", () => {
  const first = rowOf({ time: "2026-11-18T12:00:00.100+01:00" }, 1, 1000);
  const answer = rowOf({ time: "2026-11-18T12:00:00.114+01:00", source: "1.1.5", plain: "Aktor meldet Ein" }, 2, 1014);
  const same = rowOf({ time: "2026-11-18T12:00:00.120+01:00" }, 3, 1020);
  const late = rowOf({ time: "2026-11-18T12:00:02.000+01:00", source: "1.1.6" }, 4, 2900);
  assert.deepEqual(replyTo([first, same, answer, late], first), { text: "Aktor meldet Ein", afterMs: 14 });
  assert.equal(replyTo([first, late], first), null);
  assert.equal(replyTo([first, same], first), null);
  for (const odd of [undefined, null, [], "x"]) assert.equal(replyTo(odd, first), null);
  assert.equal(replyTo([first], null), null);
});

test("the rate text names the telegrams of the last second", () => {
  assert.equal(rateText(38), "38 Telegramme pro Sekunde");
  assert.equal(rateText(1), "1 Telegramm pro Sekunde");
  assert.equal(rateText(0), "Keine Telegramme in der letzten Sekunde");
  assert.equal(rateText("x"), "Keine Telegramme in der letzten Sekunde");
});

test("the facts of the detail carry an id, so the view never looks them up by their label", () => {
  const ids = detailView(rowOf()).map((fact) => fact.id);
  assert.deepEqual(ids, ["time", "sender", "source", "destination", "name", "function", "room", "service", "value", "raw", "text"]);
  assert.deepEqual(detailView(rowOf({ value: null, unit: null })).map((fact) => fact.id).includes("value"), false);
});

test("in English the monitor speaks English, the telegram values stay data", () => inEnglish(() => {
  assert.deepEqual([rowOf({ service: "Write" }).serviceText, rowOf({ service: "Read" }).serviceText, rowOf({ service: "Response" }).serviceText], ["writes", "reads", "answers"]);
  assert.equal(rowOf({ value: "Switch.OFF" }).valueText, "Off");
  assert.equal(rowOf({ value: "21.5", unit: "°C", function: null }).valueText, "21.5 °C");
  assert.equal(eventRow({ destination: "1/1/1" }, 1, 0).plain, "Unknown sender → 1/1/1");
  assert.equal(rateText(1), "1 telegram per second");
  assert.equal(rateText(38), "38 telegrams per second");
  assert.equal(rateText(0), "No telegrams in the last second");
  assert.equal(unknownText(2), "Telegrams without a known function: 2");
  assert.equal(connectionText("open"), "Connected. New telegrams appear at the top.");
  assert.equal(monitorModel([], {}).message, "No telegrams received yet. As soon as something happens on the bus, it appears here.");
  assert.equal(toCsv([]).split("\r\n")[0], "Time;Sender;Source address;Target;Service;Value;Unit;Raw data;Function;Room;Text;Count");
  assert.equal(Object.fromEntries(detailView(rowOf({ function: null })).map((fact) => [fact.id, fact.value])).function, "without a known function");
  assert.equal(facets([rowOf({ function: null })]).function[0].label, "Unknown");
}));

test("the room facet shows the last name of the path and filters by the whole path", () => {
  const rows = [rowOf({ room: "Haus › EG › Küche" }, 1), rowOf({ room: "Haus › EG › Bad" }, 2)];
  assert.deepEqual(facets(rows).room.map((entry) => [entry.value, entry.label]), [["Haus › EG › Bad", "Bad"], ["Haus › EG › Küche", "Küche"]]);
  assert.deepEqual(applyFilters(rows, { room: ["Haus › EG › Bad"] }).map((row) => row.seq), [2]);
});

