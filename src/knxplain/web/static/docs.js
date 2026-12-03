"use strict";

// Pure part of the documents view of KNXplain (#docs, board "Raumbuch und Dokumentation", read only): the view model of the answer of
// documents.get (docsModel: a table or the sections of the room book), the footer of a printed page (footerText), the tabs and the CSV link.
// No DOM, no server call. Every function never throws and the file also loads in Node (`require`). The DOM part is docs-view.js, the print
// layout is print.css. The folding of the time comes from reading.js.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const R = typeof module === "object" && module.exports ? require("./reading.js") : globalThis.Reading;
  const { t, tPlural } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  // [id of the document at the server, label]
  const tabs = () => [["room-book", t("Room book")], ["function-list", t("Function list")], ["button-list", t("Button list")], ["terminal-plan", t("Terminal plan")],
    ["address-list", t("Address list")], ["bill-of-materials", t("Bill of materials")], ["handover", t("Handover report")]];
  const broken = () => t("The document could not be read.");
  const SEPARATOR = " › ";

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value.trim() : "");
  const objects = (value) => (Array.isArray(value) ? value.filter(isObject) : []);
  const textList = (value) => (Array.isArray(value) ? value.filter((item) => typeof item === "string" && item.trim()).map((item) => item.trim()) : []);

  // The footer of every printed page: "<project> · <version> · As of <time>". Missing parts are left out.
  function footerText(document, zone) {
    const data = isObject(document) ? document : {};
    const time = R && typeof R.formatTime === "function" ? R.formatTime(data.as_of, zone) : "";
    return [text(data.project_name), text(data.project_version), time ? t("As of {time}", { time }) : ""].filter(Boolean).join(" · ");
  }

  function titleOf(data) {
    return text(data.title) || (text(data.name) ? t("Document {name}", { name: text(data.name) }) : t("Document"));
  }

  // --- the room book ---

  const joined = (parts, glue = " · ") => parts.filter(Boolean).join(glue);

  function deviceLine(device) {
    const hardware = text(device.hardware) ? ` (${text(device.hardware)})` : "";
    return joined([`${text(device.name) || t("Device without a name")}${hardware}`, text(device.address)]);
  }

  function functionLine(unit) {
    return joined([text(unit.name) || t("Function without a name"), text(unit.template), textList(unit.addresses).join(", ")]);
  }

  function rockerLine(rocker) {
    const name = joined([text(rocker.device), text(rocker.object)], ", ");
    if (!name) return t("Rocker without details");
    const targets = textList(rocker.targets);
    return joined([t("{name} sends to {address}", { name, address: text(rocker.address) || t("an unknown address") }),
      text(rocker.function) ? t("Function {name}", { name: text(rocker.function) }) : "",
      targets.length ? t("Receivers: {targets}", { targets: targets.join("; ") }) : t("no receivers")]);
  }

  function roomView(room) {
    const path = textList(room.path);
    return { id: text(room.id), name: text(room.name) || path[path.length - 1] || t("Room without a name"), pathText: path.join(SEPARATOR),
      devices: objects(room.devices).map(deviceLine), functions: objects(room.functions).map(functionLine), rockers: objects(room.rockers).map(rockerLine),
      emptyDevices: t("No devices in this room."), emptyFunctions: t("No functions in this room."), emptyRockers: t("No rockers with a link.") };
  }

  // --- tables ---

  const cellText = (value) => (Array.isArray(value) ? value.filter((item) => item !== null && typeof item !== "object").map(String).join(", ")
    : value === null || typeof value === "object" || value === undefined ? "" : String(value));

  function tableOf(data) {
    const columns = objects(data.columns).filter((column) => text(column.key)).map((column) => ({ key: text(column.key), label: text(column.label) || text(column.key) }));
    const rows = list(data.rows).map((row) => columns.map((column) => (isObject(row) ? cellText(row[column.key]) : "")));
    return { columns, rows };
  }

  const list = (value) => (Array.isArray(value) ? value : []);

  function head(data) {
    return { title: titleOf(data), footer: "" };
  }

  // View model of the answer of documents.get. kind: "table" | "rooms". state: "ready" | "empty" | "error". Never throws.
  function docsModel(payload, zone) {
    if (!isObject(payload)) return { state: "error", kind: "", message: broken(), title: t("Document"), footer: "", columns: [], rows: [], rooms: [], countText: "" };
    const common = { ...head(payload), footer: footerText(payload, zone), name: text(payload.name) };
    if (Array.isArray(payload.rooms)) {
      const rooms = objects(payload.rooms).map(roomView);
      return { ...common, state: rooms.length ? "ready" : "empty", kind: "rooms", message: rooms.length ? "" : t("No rooms in the project."), columns: [], rows: [], rooms,
        countText: tPlural("{count} room", "{count} rooms", rooms.length) };
    }
    if (Array.isArray(payload.rows) && Array.isArray(payload.columns)) {
      const { columns, rows } = tableOf(payload);
      return { ...common, state: rows.length ? "ready" : "empty", kind: "table", message: rows.length ? "" : t("No entries in this document."), columns, rows, rooms: [],
        countText: tPlural("{count} entry", "{count} entries", rows.length) };
    }
    return { state: "error", kind: "", message: broken(), title: common.title, footer: "", columns: [], rows: [], rooms: [], countText: "" };
  }

  // --- tabs, links, failures ---

  const docTabs = () => tabs().map(([name, label]) => ({ name, label }));

  // The download of a document as CSV (a plain link: the answer is a file, not JSON). `space` limits the room book.
  function csvUrl(name, space) {
    const where = text(space) ? `&space=${encodeURIComponent(text(space))}` : "";
    return `/api/documents/${encodeURIComponent(text(name))}?format=csv${where}`;
  }

  // Every document as CSV in one ZIP (a plain download link as well).
  const archiveUrl = () => "/api/documents-archive";

  function failureText(result) {
    const message = isObject(result) && isObject(result.error) ? text(result.error.message) : "";
    return message || t("The document could not be loaded.");
  }

  const docs = { docsModel, footerText, docTabs, csvUrl, archiveUrl, failureText };
  if (typeof module === "object" && module.exports) module.exports = docs;
  else globalThis.Docs = docs;
}
