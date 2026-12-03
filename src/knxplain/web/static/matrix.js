"use strict";

// Pure part of the link matrix of KNXplain (#matrix): senders in the rows, receivers in the columns, one click links a pair.
// No DOM, no server call: the view model (matrixModel), the keyboard moves (moveFocus), paging, the room list, the preview and
// commit bodies and the stale-answer guard (createSequence). Every function never throws and the file also loads in Node
// (`require`). The DOM part is matrix-view.js (loads after this file). `possible` is only an upper bound: the preview of
// POST /api/connections/preview decides and its errors are shown as text.
// The file is one block, not a wrapper function: strict mode keeps its names private (no clash with other scripts) and every
// function in it stays small.
{
  const { t, tPlural } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const DEFAULT_LIMIT = 12; // 12 x 12 cells of 44 px: usable without a long scroll, 144 buttons
  const NARROW_LIMIT = 6; // viewports up to 640 px: 6 x 6 cells fit without a long sideways scroll
  const PAGE_STEP = 5; // PageUp / PageDown move this many rows
  const PATH_LEVELS = 4; // a room path shows at most this many levels (the last ones): a very deep tree must not make huge labels
  const PATH_SEPARATOR = " › ";
  const NAME_MAX = 120; // longest name of an own address the server accepts

  const stateInfo = () => ({
    linked: { symbol: "✓", word: t("linked"), text: t("linked") },
    possible: { symbol: "+", word: t("possible"), text: t("possible, 1 click") },
    incompatible: { symbol: "✕", word: t("incompatible"), text: t("not compatible") },
  });
  const unknownInfo = () => ({ symbol: "?", word: t("unknown"), text: t("unknown") });
  // The name of an axis entry without one; a function like stateInfo, so it follows the language.
  const unnamed = () => t("Unnamed");

  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const textOr = (value, fallback) => (isText(value) ? value.trim() : fallback);
  const list = (value) => (Array.isArray(value) ? value : []);
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const whole = (value) => (Number.isFinite(value) && value > 0 ? Math.floor(value) : 0);
  const own = (object, key) => (isObject(object) && Object.prototype.hasOwnProperty.call(object, key) ? object[key] : undefined);
  const textList = (value) => list(value).filter(isText).map((text) => text.trim());

  const cellKey = (rowId, colId) => `${rowId}|${colId}`;

  // Only a possible cell has something to do: it asks for the preview. Unknown states do nothing.
  function cellAction(state) {
    return state === "possible" ? "preview" : "none";
  }

  // Guard against late answers. Every async action takes a token with start(); a state change that overtakes the action
  // (another cell chosen, filter, page) calls cancel(). The answer is shown only while isCurrent(token) holds.
  function createSequence() {
    let current = 0;
    return { start: () => ++current, cancel() { current += 1; }, isCurrent: (token) => token === current };
  }

  // Page size for both axes: 12 normally, 6 on a narrow viewport.
  const pageLimitFor = (narrow) => (narrow === true ? NARROW_LIMIT : DEFAULT_LIMIT);

  const titleOf = (name, sub) => [name, sub].filter(Boolean).join(", ") || t("Unnamed object");

  function axis(value, withTag) {
    return list(value).filter((item) => isObject(item) && isText(item.id)).map((item) => {
      const name = textOr(item.name, "");
      const sub = textOr(item.sub, "");
      const entry = { id: item.id, name, sub, title: titleOf(name, sub) };
      if (withTag) {
        entry.tag = textOr(item.tag, "");
        entry.tagLabel = entry.tag ? `DPT ${entry.tag}` : t("no data type");
      }
      return entry;
    });
  }

  // The shared address and the owning function of a linked cell (payload.links), or null when the answer has none or an odd one.
  function linkOf(payload, key) {
    const raw = own(payload.links, key);
    return isObject(raw) && isText(raw.address) ? { address: raw.address.trim(), functionId: textOr(raw.function_id, "") } : null;
  }

  function cellModel(row, col, rowIndex, colIndex, payload) {
    const key = cellKey(row.id, col.id);
    const raw = own(payload.cells, key);
    const info_table = stateInfo();
    const known = typeof raw === "string" ? own(info_table, raw) : undefined;
    const info = known || unknownInfo();
    const given = textOr(own(payload.reasons, key), "");
    const odd = typeof raw === "string" && raw ? ` "${raw}"` : "";
    const reason = given || (known ? "" : t("Unknown state{detail}: The interface does not know it.", { detail: odd }));
    return { key, rowId: row.id, colId: col.id, rowIndex, colIndex, state: known ? raw : "unknown", symbol: info.symbol, word: info.word,
      text: info.text, reason, link: linkOf(payload, key), action: cellAction(known ? raw : "unknown"), label: `${row.title} → ${col.title}: ${info.text}` };
  }

  function emptyMessage(rows, cols) {
    if (!rows.length && !cols.length) return t("No senders and no receivers in this selection.");
    return rows.length ? t("No receivers in this selection.") : t("No senders in this selection.");
  }

  const count = (value, fallback) => (Number.isInteger(value) && value >= 0 ? value : fallback);

  // View model of the answer of GET /api/matrix. state: "ready" | "empty" | "error". The cells are a grid of rows x columns.
  // The trades of the answer as sidebar items ({id, name, functions?}, functions = how many functions the trade has); an entry without a whole id is skipped, a missing name is "Trade <id>".
  function tradesOf(value) {
    return list(value).filter((item) => isObject(item) && Number.isInteger(item.id) && item.id >= 0).map((item) => ({ id: item.id, name: textOr(item.name, t("Trade {id}", { id: item.id })), ...(Number.isInteger(item.functions) && item.functions >= 0 ? { functions: item.functions } : {}) }));
  }

  function matrixModel(payload) {
    const model = { state: "error", message: t("The matrix could not be read."), rows: [], cols: [], grid: [], totalRows: 0, totalCols: 0, trades: [] };
    try {
      if (!isObject(payload)) return model;
      const rows = axis(payload.rows, false);
      const cols = axis(payload.cols, true);
      const totals = { totalRows: count(payload.total_rows, rows.length), totalCols: count(payload.total_cols, cols.length) };
      const trades = tradesOf(payload.trades);
      if (!rows.length || !cols.length) return { ...model, state: "empty", message: emptyMessage(rows, cols), ...totals, trades };
      const grid = rows.map((row, r) => cols.map((col, c) => cellModel(row, col, r, c, payload)));
      return { state: "ready", message: "", rows, cols, grid, ...totals, trades };
    } catch {
      return { ...model, rows: [], cols: [], grid: [], trades: [] };
    }
  }

  const NAV_KEYS = new Set(["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown", "Control+Home", "Control+End"]);
  const isNavigationKey = (key) => typeof key === "string" && NAV_KEYS.has(key);

  const index = (value, last) => Math.min(last, Math.max(0, Number.isFinite(value) ? Math.trunc(value) : 0));

  // New cell position for a key in a grid of rows x cols. A foreign position is pulled into the grid, an unhandled key or an
  // empty grid changes nothing. The edge stops the move, it never wraps.
  function moveFocus(position, key, rows, cols) {
    if (!(Number.isInteger(rows) && rows > 0 && Number.isInteger(cols) && cols > 0)) return { row: 0, col: 0 };
    const from = position || {};
    const at = { row: index(from.row, rows - 1), col: index(from.col, cols - 1) };
    const moves = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1], PageUp: [-PAGE_STEP, 0], PageDown: [PAGE_STEP, 0] };
    if (key === "Home") return { row: at.row, col: 0 };
    if (key === "End") return { row: at.row, col: cols - 1 };
    if (key === "Control+Home") return { row: 0, col: 0 };
    if (key === "Control+End") return { row: rows - 1, col: cols - 1 };
    if (!isNavigationKey(key)) return at;
    const [down, right] = moves[key];
    return { row: index(at.row + down, rows - 1), col: index(at.col + right, cols - 1) };
  }

  // "{count} rows 1–12 of 40". Without a noun only the range ("1–12 of 40"). Odd numbers count as 0, a limit below 1 as 1.
  function pageLabel(offset, limit, total, noun) {
    const size = Math.max(1, whole(limit));
    const start = whole(offset);
    const all = whole(total);
    const prefix = noun ? `${noun} ` : "";
    if (all === 0) return noun ? t("No {noun}", { noun }) : t("none");
    if (start >= all) return t("No {noun} on this page (of {all})", { noun: noun || t("entries"), all });
    const end = Math.min(start + size, all);
    const range = end === start + 1 ? start + 1 : `${start + 1}–${end}`;
    return `${prefix}${range} ` + t("of {all}", { all });
  }

  // An offset behind the end (a filter shrank the list, a row was linked) goes back to the start of the last page.
  function clampOffset(offset, limit, total) {
    const size = Math.max(1, whole(limit));
    const all = whole(total);
    const start = whole(offset);
    if (all === 0) return 0;
    return start >= all ? Math.floor((all - 1) / size) * size : start;
  }

  // "Building › Ground Floor › Kitchen": the last PATH_LEVELS names of the node and its parents. Spaces as indentation would be dropped
  // by a browser inside <option> and mean nothing to a screen reader.
  function pathLabel(entry) {
    const names = [];
    let shortened = false;
    for (let step = entry; step; step = step.parent) {
      if (names.length === PATH_LEVELS) { shortened = true; break; }
      names.unshift(textOr(step.node.name, t("Unnamed room"))); // parents are objects: only objects are walked down
    }
    return (shortened ? `…${PATH_SEPARATOR}` : "") + names.join(PATH_SEPARATOR);
  }

  // Flat options for the room filter, labelled with the path. Nodes without an id cannot be chosen but their name stays in the
  // path of their children. Iterative: a deep tree must not overflow the call stack.
  function roomOptions(tree) {
    const found = [];
    const stack = list(tree).map((node) => ({ node, depth: 0, parent: null })).reverse();
    while (stack.length) {
      const entry = stack.pop();
      if (!isObject(entry.node)) continue;
      if (isText(entry.node.id)) found.push({ id: entry.node.id, depth: entry.depth, label: pathLabel(entry), type: textOr(entry.node.type, "") });
      for (const child of list(entry.node.spaces).slice().reverse()) stack.push({ node: child, depth: entry.depth + 1, parent: entry });
    }
    return found;
  }

  // The sidebar list of rooms: the options of roomOptions with the last name of the path and the depth for the indentation.
  function roomItems(options) {
    return list(options).filter((item) => isObject(item) && isText(item.id)).map((item) => ({ id: item.id, name: textOr(isText(item.label) ? item.label.split(PATH_SEPARATOR).pop() : "", t("Unnamed room")),
      depth: whole(item.depth) }));
  }

  // The query parameters of matrix.get for the state of the view; a parameter that is not set is left out by Api.request (undefined).
  function queryParams(state, limit) {
    const current = isObject(state) ? state : {};
    return { space: isText(current.space) ? current.space : undefined, only_unlinked: current.onlyUnlinked === true ? "true" : undefined, offset: whole(current.offset), limit,
      col_offset: whole(current.colOffset), trade: Number.isInteger(current.trade) ? current.trade : undefined };
  }

  // The request of one pair. `custom` ({address, name}) asks for an address of the user's instead of a generated one: the server also wants a
  // name for it (at most 120 characters). Without a usable address the request is the plain one.
  function linkRequest(cell, custom) {
    const usable = isObject(custom) && isText(custom.address);
    return { sender: cell.rowId, receiver: cell.colId, ...(usable ? { custom_address: custom.address.trim(), name: textOr(custom.name, "").slice(0, NAME_MAX) } : {}) };
  }

  const previewBody = (cell, custom) => ({ entries: [{ kind: "connection", request: linkRequest(cell, custom) }] });

  const messageOf = (error) => (isObject(error) && isText(error.message) ? error.message : t("The request failed."));
  const failed = (message) => ({ kind: "error", message });

  function reservationsOf(entry) {
    return list(entry.reservation_warnings).filter((item) => isObject(item) && isText(item.id))
      .map((item) => ({ id: item.id, message: textOr(item.message, t("Exception in a reserved block.")) }));
  }

  function readPreview(answer) {
    if (!isObject(answer)) return failed(t("The preview could not be read."));
    if (answer.ok !== true) return failed(messageOf(answer.error));
    const data = answer.data;
    const entry = isObject(data) ? list(data.entries)[0] : null;
    if (!isObject(entry)) return failed(t("The preview contains no link."));
    const errors = textList(entry.errors);
    if (data.ok !== true || entry.ok !== true || errors.length) {
      return { kind: "blocked", errors: errors.length ? errors : [t("The link is not possible.")], warnings: textList(entry.warnings) };
    }
    if (!isText(data.preview_token)) return failed(t("The preview contains no approval. Please reload."));
    return { kind: "ready", token: data.preview_token, address: textOr(entry.address, ""), descriptions: textList(entry.descriptions),
      warnings: textList(entry.warnings), reservations: reservationsOf(entry) };
  }

  // Panel model of an Api.request answer to the preview: "ready" (can be committed), "blocked" (error lines, no commit)
  // or "error" (the call failed or the answer is odd).
  function previewModel(answer) {
    try { return readPreview(answer); } catch { return failed(t("The preview could not be read.")); }
  }

  // Body of the commit: the entries of the preview, its token and exactly those confirmed ids the preview asked for.
  function commitBody(cell, preview, confirmed, custom) {
    const asked = list(preview && preview.reservations).map((item) => item.id);
    return { entries: previewBody(cell, custom).entries, preview_token: isObject(preview) && isText(preview.token) ? preview.token : "",
      confirmed_reservations: list(confirmed).filter((id) => asked.includes(id)) };
  }

  function canCommit(preview, confirmed) {
    if (!isObject(preview) || preview.kind !== "ready") return false;
    return list(preview.reservations).every((item) => list(confirmed).includes(item.id));
  }

  // Text of a failed commit. 409 (stale preview) and 422 (the server refused the preview) mean the page shows old data: reload.
  function failureNotice(result) {
    const status = isObject(result) ? result.status : undefined;
    const message = isObject(result) && isObject(result.error) && isText(result.error.message) ? result.error.message : "";
    const fallback = status === 409 ? t("The project status has changed. Please reload.") : t("The link could not be adopted.");
    return { text: message || fallback, reload: status === 409 || status === 422 };
  }

  const matrix = { cellAction, cellKey, matrixModel, moveFocus, isNavigationKey, pageLabel, clampOffset, roomOptions, roomItems, queryParams, previewBody, previewModel,
    commitBody, canCommit, failureNotice, createSequence, pageLimitFor, clampIndex: index, stateInfo, unnamed };
  if (typeof module === "object" && module.exports) module.exports = matrix;
  else globalThis.Matrix = matrix;
}
