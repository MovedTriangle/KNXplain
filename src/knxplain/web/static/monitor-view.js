"use strict";

// DOM part of the bus monitor (#monitor, board 9): filters with counts and the display mode in the sidebar, the table of telegrams in the
// middle, the chosen telegram on the right. The pure part is monitor.js. The view only LISTENS: it opens the WebSocket /ws/bus (same origin)
// and never sends anything itself ("Send value (test)" opens the dialog of the released bus test, bus-test-view.js, and stays off without a
// connected gateway in 10.10.0.0/16). Rows
// are kept in ctx.state.rows (at most Monitor.MAX_ROWS), the table is redrawn at most every RENDER_MS so a burst cannot freeze the page.
// Pause freezes the display, the telegrams still arrive and are counted. The socket closes when the view is left and reconnects every
// RECONNECT_MS while it is open. State lives in one object (ctx.state), every function at module level gets ctx as first parameter.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const Mo = root.Monitor;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox } = root.PanelView; // panel-view.js loads before this file
  const RENDER_MS = 250;
  const RECONNECT_MS = 3000;
  const FILTER_KEYS = ["room", "function", "sender"];
  const filterLabels = () => ({ room: t("Room"), function: t("Function"), sender: t("Sender") });
  const DETAIL_IDS = ["source", "destination", "raw", "room"]; // the facts of Mo.detailView the aside shows, by id
  const Bt = root.BusTest; // bus-test.js and bus-test-view.js load before this file
  const Btv = root.BusTestView;

  // --- sidebar: filters with counts and the display mode ---

  function facetBox(ctx, key, entry) {
    const id = `monitor-${key}-${ctx.state.boxes++}`;
    const input = el("input", { type: "checkbox", id, "data-key": key, "data-value": entry.value });
    input.checked = ctx.state.chips[key].has(entry.value);
    input.addEventListener("change", () => { toggleChip(ctx, key, entry.value, input.checked); drawNow(ctx); });
    const count = el("span", { class: "monitor-count", text: String(entry.count) });
    return { li: el("li", { class: "monitor-facet" }, input, el("label", { for: id, text: entry.label }), count), count };
  }

  function toggleChip(ctx, key, value, on) {
    const chosen = ctx.state.chips[key];
    if (on) chosen.add(value);
    else chosen.delete(value);
  }

  function buildFilterGroup(ctx, key, label) {
    const list = el("ul", { class: "monitor-facets" });
    ctx.state.facetNodes[key] = new Map();
    return [el("p", { class: "panel-title", text: label }), list];
  }

  function modeButton(ctx, value, label) {
    const button = el("button", { type: "button", "aria-pressed": ctx.state.mode === value ? "true" : "false", "data-mode": value, text: label });
    button.addEventListener("click", () => { ctx.state.mode = value; for (const other of button.parentElement.children) other.setAttribute("aria-pressed", String(other === button)); drawNow(ctx); });
    return button;
  }

  function buildSidebar(ctx) {
    const labels = filterLabels();
    const groups = FILTER_KEYS.flatMap((key) => buildFilterGroup(ctx, key, labels[key]));
    ctx.state.facetLists = Object.fromEntries(FILTER_KEYS.map((key, index) => [key, groups[index * 2 + 1]]));
    const mode = el("div", { class: "segmented", role: "group", "aria-label": t("Display") }, modeButton(ctx, "plain", t("Plain text")), modeButton(ctx, "raw", t("Raw data")));
    return [el("p", { class: "panel-title", text: t("Filter") }), ...groups, el("p", { class: "panel-title", text: t("Display") }), mode];
  }

  // New values are added at the end, counts change in place: a checkbox the user is on keeps its place and its focus.
  function drawFacets(ctx, rows) {
    const found = Mo.facets(rows);
    for (const key of FILTER_KEYS) {
      const nodes = ctx.state.facetNodes[key];
      for (const entry of found[key]) {
        const have = nodes.get(entry.value);
        if (have) { if (have.count.textContent !== String(entry.count)) have.count.textContent = String(entry.count); continue; }
        const made = facetBox(ctx, key, entry);
        nodes.set(entry.value, made);
        ctx.state.facetLists[key].append(made.li);
      }
    }
  }

  // --- the table ---

  function senderCell(ctx, row) {
    const selected = ctx.state.selected && ctx.state.selected.seq === row.seq;
    const button = el("button", { type: "button", class: `monitor-row${row.known ? "" : " monitor-unknown"}`, "aria-current": selected ? "true" : null }, el("strong", { text: row.senderName || row.source || t("Unknown sender") }),
      row.senderName && row.source ? el("span", { class: "hint", text: row.source }) : null);
    button.addEventListener("click", () => { ctx.state.selected = row; drawNow(ctx); });
    return el("td", {}, button);
  }

  function plainCells(row) {
    return [el("td", { class: "monitor-fn", text: row.functionText }), el("td", { class: "monitor-value" }, el("strong", { text: row.valueText }), row.count > 1 ? el("span", { class: "badge", text: `${row.count}×` }) : null)];
  }

  function rawCells(row) {
    return [el("td", { class: "monitor-address", text: `${row.destination}  ${row.service}`.trim() }), el("td", { class: "monitor-value", text: row.raw })];
  }

  function tableRow(ctx, row) {
    return el("tr", {}, el("td", { class: "monitor-time", text: row.timeText }), senderCell(ctx, row), ...(ctx.state.mode === "raw" ? rawCells(row) : plainCells(row)));
  }

  function drawTable(ctx, model) {
    const { table } = ctx.chrome;
    if (!model.rows.length) return table.replaceChildren(stateBox("info", model.message));
    const names = ctx.state.mode === "raw" ? [t("Time"), t("Source"), t("Target and service"), t("Raw data")] : [t("Time"), t("Sender"), t("Function"), t("Value")];
    const head = el("thead", {}, el("tr", {}, ...names.map((name) => el("th", { scope: "col", text: name }))));
    const body = el("tbody", {}, ...[...model.rows].reverse().map((row) => tableRow(ctx, row)));
    table.replaceChildren(el("table", { class: "monitor-table" }, el("caption", { class: "visually-hidden", text: t("Telegrams, newest first") }), head, body));
  }

  // --- the chosen telegram ---

  function keyValues(facts) {
    return el("dl", { class: "kv" }, ...facts.flatMap(([name, value]) => [el("dt", { text: name }), el("dd", { text: value })]));
  }

  function drawDetail(ctx) {
    const row = ctx.state.selected;
    const body = ctx.chrome.detail;
    const shown = ctx.state.shown;
    if (shown && shown.row === row && shown.gate === ctx.state.gate && body.contains(document.activeElement)) return; // a button the user is on keeps its focus
    ctx.state.shown = { row, gate: ctx.state.gate };
    if (!row) return body.replaceChildren(el("p", { class: "hint", text: t("Choose a telegram in the list to see all details.") }));
    const reply = Mo.replyTo(ctx.state.rows, row);
    const focus = row.functionId ? el("a", { class: "button", href: `#focus/${encodeURIComponent(row.functionId)}`, text: t("Show the connection in focus") }) : null;
    const send = sendButton(ctx, row);
    body.replaceChildren(el("p", { class: "pair-name", text: row.senderName || row.source }), el("p", { class: "pair-verb", text: row.serviceText }), el("p", { class: "pair-name", text: `${row.functionText}: ${row.valueText}` }),
      keyValues(Mo.detailView(row).filter((fact) => DETAIL_IDS.includes(fact.id)).map((fact) => [detailLabel(fact), fact.value])),
      ...(reply ? [el("p", { class: "note", text: t("Possible answer to it: {text}, {ms} ms later.", { text: reply.text, ms: reply.afterMs }) })] : []), ...(focus ? [focus] : []), send, el("p", { class: "hint", id: "monitor-send-note", text: Bt.sendAction(ctx.state.gate, row).note }));
  }

  // The detail shows the individual address as the physical one and the destination as the group address.
  function detailLabel(fact) {
    if (fact.id === "source") return t("Physical address");
    return fact.id === "destination" ? t("Target group address") : fact.label;
  }

  // "Send value (test)": off, with the reason, unless the server reports a connected gateway in 10.10.0.0/16; then it opens the dialog.
  function sendButton(ctx, row) {
    const action = Bt.sendAction(ctx.state.gate, row);
    const button = el("button", { type: "button", class: "button", id: "monitor-send", "aria-describedby": "monitor-send-note", disabled: action.disabled, "aria-disabled": action.disabled ? "true" : null, text: t("Send value (test)") });
    button.addEventListener("click", () => { if (!action.disabled) Btv.open({ trigger: button, address: action.address }); });
    return button;
  }

  async function loadGate(ctx) {
    ctx.state.gate = await Btv.loadGate();
    if (ctx.context.isCurrent()) drawDetail(ctx);
  }

  // --- page chrome and drawing ---

  function buildMain(ctx) {
    const state = el("span", { class: "badge monitor-state", role: "status" });
    const pause = actionButton(t("Pause"), () => togglePause(ctx));
    const save = actionButton(t("Export"), () => exportCsv(ctx));
    const title = el("div", { class: "view-title" }, el("h1", { text: t("Bus monitor") }), state, el("div", { class: "monitor-actions" }, pause, save));
    const connection = el("p", { class: "visually-hidden", role: "status", "aria-live": "polite" });
    const table = el("div", { class: "monitor-table-host", role: "region", "aria-label": t("Telegrams"), tabindex: "0" });
    const note = el("p", { class: "note monitor-note" });
    return { nodes: el("div", { class: "monitor-view" }, title, connection, table, note), state, pause, connection, table, note };
  }

  function buildChrome(ctx) {
    const main = buildMain(ctx);
    const detail = el("div", { class: "monitor-detail-body" });
    return { sidebar: buildSidebar(ctx), main: main.nodes, aside: [el("h2", { class: "panel-title", id: "monitor-detail-title", text: t("Selected telegram") }), detail], state: main.state, pause: main.pause,
      connection: main.connection, table: main.table, note: main.note, detail };
  }

  const shownRows = (ctx) => ctx.state.frozen || ctx.state.rows;

  function drawState(ctx) {
    const { state, chrome } = ctx;
    const text = state.frozen ? t("Paused") : state.connection === "open" ? t("Recording") : t("Not connected");
    chrome.state.textContent = text;
    chrome.state.className = `badge monitor-state${state.frozen || state.connection !== "open" ? " badge-warn" : ""}`;
    chrome.pause.textContent = state.frozen ? t("Resume") : t("Pause");
    chrome.pause.setAttribute("aria-pressed", state.frozen ? "true" : "false");
  }

  function drawNote(ctx, model) {
    const { state, chrome } = ctx;
    const kept = shownRows(ctx).length;
    const waiting = state.frozen ? tPlural("Paused: {count} new telegram is waiting.", "Paused: {count} new telegrams are waiting.", state.waiting) : "";
    chrome.note.textContent = [t("{rate} · {unknown}.", { rate: Mo.rateText(Mo.telegramRate(state.rows, Date.now())), unknown: Mo.unknownText(state.unknown) }),
      tPlural("{shown} of {count} kept telegram shown (at most {max}).", "{shown} of {count} kept telegrams shown (at most {max}).", kept, { shown: model.rows.length, max: Mo.MAX_ROWS }),
      t("With heavy traffic the same address appears as one row with a counter."), waiting].filter(Boolean).join(" ");
  }

  function chipLists(ctx) {
    return Object.fromEntries(FILTER_KEYS.map((key) => [key, [...ctx.state.chips[key]]]));
  }

  function draw(ctx) {
    ctx.timer = null;
    if (!ctx.context.isCurrent()) return;
    const rows = shownRows(ctx);
    const model = Mo.rowsModel(rows, { chips: chipLists(ctx), rate: Mo.telegramRate(ctx.state.rows, Date.now()) });
    drawFacets(ctx, rows);
    drawState(ctx);
    drawTable(ctx, model);
    drawDetail(ctx);
    drawNote(ctx, model);
  }

  function drawNow(ctx) {
    clearTimeout(ctx.timer);
    draw(ctx);
  }

  function schedule(ctx) {
    if (!ctx.timer) ctx.timer = setTimeout(() => draw(ctx), RENDER_MS);
  }

  function setConnection(ctx, state) {
    ctx.state.connection = state;
    ctx.chrome.connection.textContent = Mo.connectionText(state);
    drawState(ctx);
  }

  // --- actions ---

  function togglePause(ctx) {
    const { state } = ctx;
    state.frozen = state.frozen ? null : state.rows;
    state.waiting = 0;
    drawNow(ctx);
  }

  function exportCsv(ctx) {
    const rows = Mo.applyFilters(shownRows(ctx), chipLists(ctx));
    const blob = new Blob(["﻿", Mo.toCsv(rows)], { type: "text/csv;charset=utf-8" });
    const link = el("a", { href: URL.createObjectURL(blob), download: `knxplain-monitor-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.csv` });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 0);
    kit.toast(tPlural("{count} row exported as CSV.", "{count} rows exported as CSV.", rows.length), "ok");
  }

  // --- the stream ---

  function receive(ctx, data) {
    const row = Mo.eventRow(Mo.messageFrom(data), ++ctx.state.seq, Date.now());
    if (!row) return; // not a telegram: skipped, no error line
    const { state } = ctx;
    state.rows = Mo.appendRow(state.rows, row);
    if (!row.known) state.unknown += 1;
    if (state.frozen) state.waiting += 1;
    schedule(ctx);
  }

  function teardown(ctx) {
    clearTimeout(ctx.timer);
    clearTimeout(ctx.reconnect);
    window.removeEventListener("hashchange", ctx.leave);
    if (ctx.socket) { ctx.socket.onclose = null; ctx.socket.close(); }
    ctx.socket = null;
  }

  function connect(ctx) {
    if (!ctx.context.isCurrent()) return teardown(ctx);
    setConnection(ctx, "connecting");
    try { ctx.socket = new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/ws/bus`); } catch { return retry(ctx, "failed"); }
    ctx.socket.onopen = () => setConnection(ctx, "open");
    ctx.socket.onmessage = (event) => receive(ctx, event.data);
    ctx.socket.onclose = () => retry(ctx, "closed");
  }

  function retry(ctx, state) {
    if (!ctx.context.isCurrent()) return teardown(ctx);
    setConnection(ctx, state);
    clearTimeout(ctx.reconnect);
    ctx.reconnect = setTimeout(() => connect(ctx), RECONNECT_MS);
  }

  function render(_arg, context) {
    const ctx = { context, timer: null, reconnect: null, socket: null, chrome: null,
      state: { rows: [], frozen: null, waiting: 0, seq: 0, unknown: 0, mode: "plain", connection: "connecting", boxes: 0, selected: null, facetNodes: {}, facetLists: {}, gate: Btv.loadingGate(), shown: null,
        chips: { room: new Set(), function: new Set(), sender: new Set() } } };
    ctx.chrome = buildChrome(ctx);
    ctx.leave = () => { if (!context.isCurrent()) teardown(ctx); };
    window.addEventListener("hashchange", ctx.leave);
    kit.renderWorkspace({ sidebar: ctx.chrome.sidebar, main: ctx.chrome.main, aside: ctx.chrome.aside, sidebarLabel: t("Filters and display"), asideLabel: t("Selected telegram") });
    draw(ctx);
    connect(ctx);
    loadGate(ctx);
  }

  root.MonitorView = { render };
  if (typeof Views !== "undefined") Views.register("monitor", render);
}
