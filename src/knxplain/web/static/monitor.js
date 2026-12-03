"use strict";

// Pure part of the bus monitor of KNXplain (#monitor, board 9, read only): the view model of the telegrams of the WebSocket
// /ws/bus (api-contract.json, events.bus.event). A telegram becomes a row (eventRow), the rows kept are limited to MAX_ROWS
// (appendRow), a burst of one address is merged into one row with a counter (groupBurst), three filters combine with AND
// (applyFilters), monitorModel gives the state and texts of the whole view. Also the line texts of both modes, the detail facts, the
// CSV export and the connection texts. No DOM, no socket, nothing is ever sent. Every function never throws and the file also
// loads in Node (`require`). The DOM part is monitor-view.js.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t, tPlural, locale } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const MAX_ROWS = 200; // fixed limit of the rows kept: older rows fall out
  const BURST_RATE = 50; // from this many telegrams per second the same address is merged into one row
  const RATE_WINDOW_MS = 1000;
  const noSender = () => t("Unknown sender");
  const noFunction = () => t("without a known function");
  const serviceTexts = () => ({ Write: t("writes"), Read: t("reads"), Response: t("answers") }); // the keys are the services of the server
  const UNKNOWN_FUNCTION = "__no_function__"; // the value of the function filter for telegrams without a known function (an id, never shown)
  const FACET_LIMIT = 12; // entries of one filter group in the sidebar
  const REPLY_MS = 500;
  const csvHeader = () => [t("Time"), t("Sender"), t("Source address"), t("Target"), t("Service"), t("Value"), t("Unit"), t("Raw data"), t("Function"), t("Room"), t("Text"), t("Count")];
  const connectionTexts = () => ({
    connecting: t("Connecting …"),
    open: t("Connected. New telegrams appear at the top."),
    closed: t("Disconnected. Reconnecting."),
    failed: t("No connection to the monitor. Trying again."),
  });
  const has = (table, key) => typeof key === "string" && Object.prototype.hasOwnProperty.call(table, key);

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value.trim() : "");
  const orNull = (value) => text(value) || null;
  const fold = (value) => String(value || "").normalize("NFD").replace(/\p{M}/gu, "").replace(/ß/g, "ss").toLowerCase().trim();
  const bySeq = (a, b) => a.seq - b.seq;

  // --- rows ---

  function clockOf(time) {
    const found = /T(\d{2}:\d{2}:\d{2}(?:\.\d+)?)/.exec(text(time));
    return found ? found[1] : "";
  }

  function serviceOf(service) {
    const plain = text(service).replace(/^GroupValue/, "");
    const known = serviceTexts();
    return { plain, label: (has(known, plain) && known[plain]) || plain || t("Service unknown") };
  }

  // The sentence of the server, or one built from the raw fields when it is missing (the description failed there).
  function plainOf(row) {
    if (row.plain) return row.plain;
    const value = row.value || row.raw;
    return `${row.senderName || row.source || noSender()} → ${row.destination}${value ? `: ${value}` : ""}`;
  }

  // The value as the table shows it: Switch values as On/Off (Ein/Aus in German), else value and unit, else the raw bytes.
  function valueOf(row) {
    const symbol = row.value.replace(/^Switch\./, "").toUpperCase();
    if (symbol === "ON" || symbol === "TRUE") return t("On");
    if (symbol === "OFF" || symbol === "FALSE") return t("Off");
    return [row.value, row.unit].filter(Boolean).join(" ") || row.raw;
  }

  // One telegram of the stream as a row, or null when the message is no telegram (no destination): such a message is skipped.
  function eventRow(message, seq, arrived) {
    if (!isObject(message) || !text(message.destination)) return null;
    const service = serviceOf(message.service);
    const row = { seq, arrived: Number.isFinite(arrived) ? arrived : 0, time: text(message.time), timeText: clockOf(message.time),
      source: text(message.source), senderName: orNull(message.sender_name), destination: text(message.destination), destinationName: text(message.destination_name),
      service: service.plain, serviceText: service.label, value: text(message.value), unit: text(message.unit), raw: text(message.raw),
      function: orNull(message.function), functionId: orNull(message.function_id), room: orNull(message.room), plain: text(message.plain), count: 1 };
    return { ...row, plain: plainOf(row), known: row.function !== null, functionText: row.function || row.destinationName || row.destination, valueText: valueOf(row) };
  }

  // The object of one WebSocket message (text), or null when it is no JSON object.
  function messageFrom(data) {
    try { const parsed = JSON.parse(data); return isObject(parsed) ? parsed : null; } catch { return null; }
  }

  const appendRow = (rows, row) => (Array.isArray(rows) ? [...rows, row] : [row]).slice(-MAX_ROWS);

  // --- burst, rate, filters ---

  function mergeInto(found, row) {
    const before = found.get(row.destination);
    found.set(row.destination, { ...row, count: (before ? before.count : 0) + row.count });
  }

  // From BURST_RATE telegrams per second on, rows of one destination become one row: the latest telegram with the sum as `count`.
  function groupBurst(rows, rate) {
    const list = Array.isArray(rows) ? rows.filter(isObject) : [];
    if (!(Number.isFinite(rate) && rate >= BURST_RATE)) return list;
    const found = new Map();
    for (const row of list) mergeInto(found, row);
    return [...found.values()].sort(bySeq);
  }

  function telegramRate(rows, nowMs) {
    return Array.isArray(rows) ? rows.filter((row) => isObject(row) && row.arrived > nowMs - RATE_WINDOW_MS && row.arrived <= nowMs).length : 0;
  }

  const FILTER_KEYS = { room: (row) => row.room, function: (row) => row.function, sender: (row) => row.senderName || row.source };

  // The wanted values of one filter as a list of folded texts: a text or a list of texts (a blank one is dropped).
  const wantedOf = (value) => (Array.isArray(value) ? value : [value]).map(fold).filter(Boolean);

  function matches(row, read, wanted, key) {
    const own = fold(read(row));
    const unknown = key === "function" && !row.function && wanted.includes(UNKNOWN_FUNCTION);
    return unknown || wanted.includes(own);
  }

  // room, function and sender each hold a text or a list of texts (empty = no filter). Within a filter any value matches, the three filters
  // all have to match: AND. Equal ignoring case and umlauts. The function filter may also name the telegrams without a known function.
  function applyFilters(rows, chips) {
    const active = Object.entries(FILTER_KEYS).map(([key, read]) => [key, read, wantedOf(isObject(chips) ? chips[key] : "")]).filter(([, , wanted]) => wanted.length);
    return (Array.isArray(rows) ? rows : []).filter((row) => isObject(row) && active.every(([key, read, wanted]) => matches(row, read, wanted, key)));
  }

  // The values of each filter with the number of rows, the biggest first (at most FACET_LIMIT): the checkboxes of the sidebar.
  function facets(rows) {
    const found = { room: new Map(), function: new Map(), sender: new Map() };
    const add = (map, value, label) => map.set(value, { value, label, count: (map.has(value) ? map.get(value).count : 0) + 1 });
    for (const row of Array.isArray(rows) ? rows.filter(isObject) : []) {
      if (row.room) add(found.room, row.room, row.room.split(" › ").pop()); // the sidebar shows the room, the filter keeps the whole path
      if (row.function) add(found.function, row.function, row.function);
      else add(found.function, UNKNOWN_FUNCTION, t("Unknown"));
      add(found.sender, row.senderName || row.source, row.senderName || row.source);
    }
    const order = (map) => [...map.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, locale())).slice(0, FACET_LIMIT);
    return { room: order(found.room), function: order(found.function), sender: order(found.sender) };
  }

  const timeOf = (row) => { const parsed = Date.parse(row.time); return Number.isFinite(parsed) ? parsed : row.arrived; };

  // The telegram that most likely answers `row`: the next one of another sender within REPLY_MS. {text, afterMs} or null.
  function replyTo(rows, row) {
    if (!Array.isArray(rows) || !isObject(row)) return null;
    const answer = rows.filter(isObject).find((other) => other.seq > row.seq && other.source !== row.source && timeOf(other) - timeOf(row) <= REPLY_MS && timeOf(other) >= timeOf(row));
    return answer ? { text: answer.plain, afterMs: timeOf(answer) - timeOf(row) } : null;
  }

  const rateText = (rate) => (Number.isInteger(rate) && rate > 0 ? tPlural("{count} telegram per second", "{count} telegrams per second", rate) : t("No telegrams in the last second"));

  // The values of one filter ("room", "function", "sender") of the rows, sorted, without duplicates and empty ones.
  function choices(rows, key) {
    const read = Object.prototype.hasOwnProperty.call(FILTER_KEYS, key) ? FILTER_KEYS[key] : null;
    if (!read || !Array.isArray(rows)) return [];
    return [...new Set(rows.filter(isObject).map(read).filter(Boolean))].sort((a, b) => a.localeCompare(b, locale()));
  }

  // --- the model ---

  const unknownText = (count) => t("Telegrams without a known function: {count}", { count: Number.isInteger(count) && count > 0 ? count : 0 });
  const broken = () => t("The telegrams could not be read.");
  const noneYet = () => t("No telegrams received yet. As soon as something happens on the bus, it appears here.");
  const noneMatch = () => t("No telegram matches the filters.");

  // The model of rows that exist already (the view keeps them): filters, burst, counter of the unknown ones, state and text.
  function rowsModel(all, options) {
    const shown = groupBurst(applyFilters(all, options.chips), options.rate);
    const unknown = shown.filter((row) => !row.known).reduce((sum, row) => sum + row.count, 0);
    const state = shown.length ? "ready" : "empty";
    return { state, message: shown.length ? "" : all.length ? noneMatch() : noneYet(), rows: shown, unknown, unknownText: unknownText(unknown) };
  }

  function modelOf(list, options) {
    return rowsModel(list.map((message, index) => eventRow(message, index + 1, 0)).filter(Boolean).slice(-MAX_ROWS), options);
  }

  const brokenModel = () => ({ state: "error", message: broken(), rows: [], unknown: 0, unknownText: unknownText(0) });

  // View model of a list of stream messages. options: {chips: {room, function, sender}, rate}. state: "ready" | "empty" | "error".
  function monitorModel(payload, options) {
    try { return Array.isArray(payload) ? modelOf(payload, isObject(options) ? options : {}) : brokenModel(); } catch { return brokenModel(); }
  }

  // --- texts ---

  function rowText(row, mode) {
    if (!isObject(row)) return "";
    if (mode === "raw") return `${row.source} → ${row.destination}  ${row.service}  ${row.raw}`.trim();
    return row.count > 1 ? `${row.plain} (${row.count}×)` : row.plain;
  }

  function detailView(row) {
    if (!isObject(row)) return [];
    // `id` names the fact for the view, which never looks a fact up by its shown label.
    const facts = [["time", t("Time"), row.timeText], ["sender", t("Sender"), row.senderName || ""], ["source", t("Individual address"), row.source],
      ["destination", t("Destination address"), row.destination], ["name", t("Group name"), row.destinationName], ["function", t("Function"), row.function || noFunction()],
      ["room", t("Room"), row.room || ""], ["service", t("Service"), row.serviceText], ["value", t("Value"), [row.value, row.unit].filter(Boolean).join(" ")],
      ["raw", t("Raw data"), row.raw], ["text", t("Text"), row.plain], ["count", t("Count"), row.count > 1 ? String(row.count) : ""]];
    return facts.filter(([, , value]) => value).map(([id, label, value]) => ({ id, label, value }));
  }

  function connectionText(state) {
    const texts = connectionTexts();
    return has(texts, state) ? texts[state] : t("Connection status unknown.");
  }

  // --- CSV (German Excel: semicolon, CRLF) ---

  const NUMBER = /^-?\d+([.,]\d+)?$/;

  // A cell that a spreadsheet would run as a formula gets a leading apostrophe (numbers keep their sign), then quoting.
  function cell(value) {
    let out = String(value ?? "");
    if (/^[=+\-@\t\r]/.test(out) && !NUMBER.test(out)) out = `'${out}`;
    return /[;"\r\n]/.test(out) ? `"${out.replace(/"/g, '""')}"` : out;
  }

  function csvLine(row) {
    return [row.timeText, row.senderName || row.source, row.source, row.destination, row.service, row.value, row.unit, row.raw, row.function || "", row.room || "",
      row.plain, row.count > 1 ? row.count : ""].map(cell).join(";");
  }

  function toCsv(rows) {
    const lines = (Array.isArray(rows) ? rows.filter(isObject) : []).map(csvLine);
    return [csvHeader().join(";"), ...lines, ""].join("\r\n");
  }

  const monitor = { eventRow, messageFrom, appendRow, monitorModel, rowsModel, facets, replyTo, rateText, UNKNOWN_FUNCTION, FACET_LIMIT, groupBurst, applyFilters, choices, telegramRate, toCsv, detailView, rowText,
    unknownText, connectionText, MAX_ROWS, BURST_RATE, RATE_WINDOW_MS };
  if (typeof module === "object" && module.exports) module.exports = monitor;
  else globalThis.Monitor = monitor;
}
