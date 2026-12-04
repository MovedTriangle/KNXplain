"use strict";

// DOM part of the link matrix (#matrix, board 1): the sidebar chooses room and trade, the main column holds the matrix and its filters, the
// detail column the chosen link. The pure part is matrix.js (loads before this file). Loads after app.js and registers
// the view with Views.register. State lives in one object (ctx.state), every function at module level gets ctx as first
// parameter. All server calls go through kit.api. Async actions are guarded by sequence counters (ctx.loads, ctx.previews):
// every state change that overtakes a pending action cancels it, so a late answer never overwrites a newer panel or page.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const NARROW_QUERY = "(max-width: 640px)";

  const pageLimit = () => M.pageLimitFor(Boolean(root.matchMedia && root.matchMedia(NARROW_QUERY).matches));

  const { actionButton, stateBox } = root.PanelView; // panel-view.js loads before this file

  // --- page chrome: sidebar, filters, pager, legend, detail column ---

  function legend() {
    const info = M.stateInfo();
    const item = (state) => el("li", {}, el("span", { class: `cell-dot matrix-${state}`, "aria-hidden": "true" }), ` ${info[state].text}`);
    return el("ul", { class: "matrix-legend", "aria-label": t("Legend") }, ...Object.keys(info).map(item));
  }

  function sidebarItem(label, pressed, depth, onClick) {
    const button = el("button", { type: "button", class: "sidebar-item matrix-side-item", "aria-pressed": pressed ? "true" : "false", style: `padding-inline-start: ${12 + depth * 16}px`, text: label });
    button.addEventListener("click", onClick);
    return el("li", {}, button);
  }

  function buildSidebar() {
    const rooms = el("ul", { class: "sidebar-list matrix-rooms" });
    const trades = el("ul", { class: "sidebar-list matrix-trades" });
    const note = el("p", { class: "hint", role: "status" });
    return { rooms, trades, note, nodes: [el("p", { class: "panel-title", text: t("Building") }), rooms, el("p", { class: "panel-title", text: t("Trades") }), trades, note] };
  }

  function buildToolbar(on) {
    const only = el("button", { type: "button", class: "pill", "aria-pressed": "false", id: "matrix-only-unlinked", text: t("Only unlinked") });
    only.addEventListener("click", () => { const next = only.getAttribute("aria-pressed") !== "true"; only.setAttribute("aria-pressed", String(next)); on.filter({ onlyUnlinked: next }); });
    const filters = el("div", { class: "pill-row matrix-filters", role: "group", "aria-label": t("Filter") });
    // The focus of one function opens from its room or from the function itself: #focus without a function has nothing to show.
    return { filters, only, node: el("div", { class: "view-title" }, el("h1", { text: t("Links") }), filters, only) };
  }

  function buildPager(on) {
    const pagers = { rowsBack: actionButton(t("Previous rows"), () => on.page("rows", -1)), rowsNext: actionButton(t("Next rows"), () => on.page("rows", 1)),
      colsBack: actionButton(t("Previous columns"), () => on.page("cols", -1)), colsNext: actionButton(t("Next columns"), () => on.page("cols", 1)) };
    return { node: el("div", { class: "matrix-pager" }, ...Object.values(pagers)), pagers };
  }

  function buildPanel() {
    const panelStatus = el("p", { class: "matrix-panel-status", role: "status", "aria-live": "polite" });
    const panelBody = el("div", { class: "matrix-panel-body" });
    return { nodes: [el("h2", { class: "panel-title", id: "matrix-panel-title", text: t("Selected link") }), panelStatus, panelBody], panelStatus, panelBody };
  }

  function buildChrome(on) {
    const sidebar = buildSidebar();
    const toolbar = buildToolbar(on);
    const pager = buildPager(on);
    const side = buildPanel();
    const status = el("p", { class: "matrix-status", role: "status", "aria-live": "polite" });
    const gridHost = el("div", { class: "matrix-scroll", role: "region", "aria-label": t("Link matrix") });
    const main = el("div", { class: "matrix-view" }, toolbar.node, el("div", { class: "matrix-bar" }, status, legend()), pager.node, gridHost);
    return { sidebar, main, aside: side.nodes, filters: toolbar.filters, only: toolbar.only, pagers: pager.pagers, status, gridHost, panelStatus: side.panelStatus, panelBody: side.panelBody };
  }

  // The sidebar: "All rooms" and the rooms (indented by depth), "All trades" and the trades. The chosen entry is aria-pressed, a second click on it clears the filter.
  function drawSidebar(ctx) {
    const { state, chrome } = ctx;
    const rooms = [sidebarItem(t("All rooms"), !state.space, 0, () => changeFilter(ctx, { space: "" })),
      ...ctx.rooms.map((room) => sidebarItem(room.name, state.space === room.id, room.depth, () => changeFilter(ctx, { space: state.space === room.id ? "" : room.id })))];
    chrome.sidebar.rooms.replaceChildren(...rooms);
    const trades = [sidebarItem(t("All trades"), state.trade === null, 0, () => changeFilter(ctx, { trade: null })),
      ...ctx.trades.map((trade) => sidebarItem(Number.isInteger(trade.functions) ? `${trade.name} (${trade.functions})` : trade.name, state.trade === trade.id, 0, () => changeFilter(ctx, { trade: state.trade === trade.id ? null : trade.id })))];
    chrome.sidebar.trades.replaceChildren(...trades);
  }

  // The active room and trade as pills next to the title: each removes its own filter.
  function drawFilterPills(ctx) {
    const { state, chrome } = ctx;
    const pill = (label, clear) => {
      const button = el("button", { type: "button", class: "pill", "aria-pressed": "true", "aria-label": t("Remove filter: {label}", { label }) }, `${label} `, kit.icon("close", 14));
      button.addEventListener("click", clear);
      return button;
    };
    const room = ctx.rooms.find((item) => item.id === state.space);
    const trade = ctx.trades.find((item) => item.id === state.trade);
    chrome.filters.replaceChildren(...[room ? pill(t("Room: {name}", { name: room.name }), () => changeFilter(ctx, { space: "" })) : null, trade ? pill(t("Trade: {name}", { name: trade.name }), () => changeFilter(ctx, { trade: null })) : null].filter(Boolean));
  }

  // --- the table ---

  function headers(model) {
    const corner = el("th", { scope: "col", class: "matrix-corner" }, el("span", { class: "visually-hidden", text: t("Sender in rows, receiver in columns") }),
      el("span", { "aria-hidden": "true", text: t("Sender ↓ · Receiver →") }));
    const cols = model.cols.map((col) => el("th", { scope: "col", class: "matrix-col-head" }, el("span", { class: "matrix-name", text: col.name || M.unnamed() }),
      col.sub ? el("span", { class: "matrix-sub", text: col.sub }) : null, el("span", { class: "matrix-tag", text: col.tagLabel })));
    return el("thead", {}, el("tr", {}, corner, ...cols));
  }

  function cellButton(cell, focus) {
    const roving = cell.rowIndex === focus.row && cell.colIndex === focus.col;
    return el("td", {}, el("button", { type: "button", class: `matrix-cell matrix-${cell.state}`, "aria-label": cell.label, tabindex: roving ? 0 : -1,
      "data-row": cell.rowIndex, "data-col": cell.colIndex }, el("span", { class: "cell-dot", "aria-hidden": "true", text: cell.state === "unknown" ? cell.symbol : "" })));
  }

  function tableRow(model, r, focus) {
    const row = model.rows[r];
    const head = el("th", { scope: "row", class: "matrix-row-head" }, el("span", { class: "matrix-name", text: row.name || M.unnamed() }),
      row.sub ? el("span", { class: "matrix-sub", text: row.sub }) : null);
    return el("tr", { "aria-label": t("Sender in rows, receiver in columns") }, head, ...model.grid[r].map((cell) => cellButton(cell, focus)));
  }

  function buildTable(model, focus) {
    const body = model.grid.map((cells, r) => tableRow(model, r, focus));
    return el("table", { class: "matrix-table", role: "grid", "aria-label": t("Sender in rows, receiver in columns") }, headers(model), el("tbody", {}, ...body));
  }

  const cellAt = (ctx, r, c) => ctx.chrome.gridHost.querySelector(`[data-row="${r}"][data-col="${c}"]`);

  // Roving tabindex: exactly one cell has tabindex 0, it is the one that was last chosen or moved to.
  function setRoving(ctx, r, c) {
    const old = cellAt(ctx, ctx.state.focus.row, ctx.state.focus.col);
    if (old) old.setAttribute("tabindex", "-1");
    ctx.state.focus = { row: r, col: c };
    const next = cellAt(ctx, r, c);
    if (next) next.setAttribute("tabindex", "0");
    return next;
  }

  function updateControls(ctx, model) {
    const { state, chrome } = ctx;
    const limit = pageLimit();
    const text = `${M.pageLabel(state.offset, limit, model.totalRows, t("Rows"))} · ${M.pageLabel(state.colOffset, limit, model.totalCols, t("Columns"))}`;
    if (chrome.status.textContent !== text) chrome.status.textContent = text;
    const off = { rowsBack: state.offset <= 0, rowsNext: state.offset + limit >= model.totalRows,
      colsBack: state.colOffset <= 0, colsNext: state.colOffset + limit >= model.totalCols };
    for (const [name, disabled] of Object.entries(off)) {
      if (disabled) chrome.pagers[name].setAttribute("aria-disabled", "true"); // not `disabled`: the focused button would lose the focus
      else chrome.pagers[name].removeAttribute("aria-disabled");
    }
  }

  function drawGrid(ctx, model, refocus) {
    const { state, chrome } = ctx;
    const hadFocus = chrome.gridHost.contains(document.activeElement);
    if (model.state !== "ready") {
      const failed = model.state === "error";
      const trade = state.trade !== null ? ctx.trades.find((item) => item.id === state.trade) : null;
      const none = !failed && trade && trade.functions === 0 ? t("The trade “{name}” has no function yet. Create one under Functions.", { name: trade.name }) : model.message;
      chrome.gridHost.replaceChildren(stateBox(failed ? "error" : "info", none, failed ? () => loadMatrix(ctx) : null));
      return;
    }
    state.focus = { row: M.clampIndex(state.focus.row, model.rows.length - 1), col: M.clampIndex(state.focus.col, model.cols.length - 1) };
    chrome.gridHost.replaceChildren(buildTable(model, state.focus));
    markSelected(ctx);
    if (hadFocus || refocus) cellAt(ctx, state.focus.row, state.focus.col).focus();
  }

  // The cell whose link is shown in the detail column carries a ring (and aria-current), so the choice is not only a colour.
  function markSelected(ctx) {
    const { chrome, state } = ctx;
    for (const node of chrome.gridHost.querySelectorAll(".matrix-cell.is-selected")) { node.classList.remove("is-selected"); node.removeAttribute("aria-current"); }
    const chosen = state.panel.cell && cellAt(ctx, state.panel.cell.rowIndex, state.panel.cell.colIndex);
    if (chosen) { chosen.classList.add("is-selected"); chosen.setAttribute("aria-current", "true"); }
  }

  // Offsets behind the end (a filter shrank the list) go back to the last page; true when something had to change.
  function pullOffsetsBack(state, model) {
    const limit = pageLimit();
    const next = { offset: M.clampOffset(state.offset, limit, model.totalRows), colOffset: M.clampOffset(state.colOffset, limit, model.totalCols) };
    const changed = next.offset !== state.offset || next.colOffset !== state.colOffset;
    if (changed) Object.assign(state, next);
    return changed;
  }

  // Reads one page. A late answer (another filter, another page, a newer load meanwhile) is dropped.
  async function loadMatrix(ctx, refocus = false) {
    const token = ctx.loads.start();
    const { chrome, state } = ctx;
    chrome.gridHost.setAttribute("aria-busy", "true");
    const answer = await kit.api("matrix.get", { params: M.queryParams(state, pageLimit()) });
    if (!ctx.loads.isCurrent(token) || !ctx.context.isCurrent()) return;
    chrome.gridHost.removeAttribute("aria-busy");
    if (!answer.ok) {
      chrome.gridHost.replaceChildren(stateBox("error", answer.error.message, () => loadMatrix(ctx)));
      return;
    }
    const model = M.matrixModel(answer.data);
    if (pullOffsetsBack(state, model)) return loadMatrix(ctx, refocus);
    state.model = model;
    if (model.trades.length || ctx.trades.length === 0) ctx.trades = model.trades;
    drawSidebar(ctx);
    drawFilterPills(ctx);
    updateControls(ctx, model);
    drawGrid(ctx, model, refocus);
  }

  function changeFilter(ctx, change) {
    Object.assign(ctx.state, change, { offset: 0, colOffset: 0, focus: { row: 0, col: 0 } });
    drawSidebar(ctx);
    drawFilterPills(ctx);
    ctx.chrome.only.setAttribute("aria-pressed", String(ctx.state.onlyUnlinked));
    showPanel(ctx, { kind: "idle" });
    loadMatrix(ctx);
  }

  function changePage(ctx, axisName, step) {
    const { state } = ctx;
    if (!state.model) return;
    const key = axisName === "rows" ? "offset" : "colOffset";
    const total = axisName === "rows" ? state.model.totalRows : state.model.totalCols;
    const next = state[key] + step * pageLimit();
    if (next < 0 || next >= total) return;
    state[key] = next;
    showPanel(ctx, { kind: "idle" });
    loadMatrix(ctx);
  }

  // --- side panel ---

  // Every change of the panel overtakes a pending preview or commit answer: it is cancelled here, in one place.
  function showPanel(ctx, next) {
    ctx.previews.cancel();
    ctx.state.panel = next;
    ctx.state.confirmed = new Set();
    ctx.state.customOpen = Boolean(next.customAddress);
    drawPanel(ctx);
  }

  // The pair as the board shows it: sender, "sends to", receiver.
  const pairText = (panel) => el("div", { class: "matrix-pair" }, el("p", { class: "pair-name", text: panel.row.title }), el("p", { class: "pair-verb", text: t("Sends to") }),
    el("p", { class: "pair-name", text: panel.col.title }));

  function setPanel(ctx, status, ...nodes) {
    ctx.chrome.panelStatus.textContent = status;
    ctx.chrome.panelBody.replaceChildren(...nodes.filter(Boolean));
  }

  const keyValues = (facts) => el("dl", { class: "kv matrix-facts" }, ...facts.flatMap(([name, value]) => [el("dt", { text: name }), el("dd", {}, ...[value].flat())]));

  function factRows(panel) {
    const { row, col, preview, customAddress } = panel;
    const address = preview.address || t("Will be assigned");
    const source = customAddress ? t("Manual") : t("Automatic");
    return keyValues([[t("Function"), `${row.sub || row.name || M.unnamed()} → ${col.sub || col.name || M.unnamed()}`], [t("Data type"), col.tagLabel], [t("Direction"), t("Send → Receive")],
      [t("Group address"), [address, " ", el("span", { class: "badge", text: source })]]]);
  }

  // "Override address manually": the same preview again with an address of the user's. A reserved block still needs its confirmation.
  function customForm(ctx, panel) {
    const given = panel.customAddress || {};
    const address = el("input", { id: "matrix-custom-address", type: "text", autocomplete: "off", placeholder: "1/0/20", value: given.address || "", "aria-describedby": "matrix-custom-hint" });
    const name = el("input", { id: "matrix-custom-name", type: "text", autocomplete: "off", maxlength: "120", value: given.name || `${panel.row.name || M.unnamed()} → ${panel.col.name || M.unnamed()}` });
    const check = () => openCell(ctx, panel.cell, { address: address.value.trim(), name: name.value.trim() });
    for (const input of [address, name]) input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); check(); } });
    return el("div", { class: "matrix-custom" }, el("label", { for: "matrix-custom-address", text: t("Custom group address") }), address,
      el("p", { class: "hint", id: "matrix-custom-hint", text: t("Three-level, for example 1/0/20. In a reserved block you confirm the exception.") }),
      el("label", { for: "matrix-custom-name", text: t("Address name") }), name, actionButton(t("Check with this address"), check));
  }

  function reservationBox(ctx, item) {
    const box = el("input", { type: "checkbox", id: `matrix-reservation-${item.id}` });
    box.checked = ctx.state.confirmed.has(item.id);
    box.addEventListener("change", () => {
      if (box.checked) ctx.state.confirmed.add(item.id);
      else ctx.state.confirmed.delete(item.id);
      syncCommit(ctx);
    });
    return el("fieldset", { class: "matrix-reservation" }, el("legend", { text: item.message }), el("div", { class: "matrix-check" }, box,
      el("label", { for: box.id, text: t("Confirm exception") })));
  }

  // "Übernehmen" stays focusable (aria-disabled) until every reservation is confirmed.
  function syncCommit(ctx) {
    const commitButton = ctx.chrome.panelBody.querySelector(".matrix-commit");
    if (!commitButton) return;
    if (M.canCommit(ctx.state.panel.preview, [...ctx.state.confirmed])) commitButton.removeAttribute("aria-disabled");
    else commitButton.setAttribute("aria-disabled", "true");
  }

  function drawReady(ctx, panel) {
    const { preview } = panel;
    const commitButton = actionButton(t("Adopt"), () => commit(ctx));
    commitButton.classList.add("button-primary", "matrix-commit");
    const notes = preview.warnings.length ? el("ul", { class: "matrix-warnings" }, ...preview.warnings.map((text) => el("li", { text: t("Hint: {text}", { text }) }))) : null;
    const rule = preview.descriptions.join(" ");
    const target = preview.address ? t("Group address {address}", { address: preview.address }) : t("new link");
    const toggle = actionButton(ctx.state.customOpen ? t("Hide custom address") : t("Override address manually"), () => { ctx.state.customOpen = !ctx.state.customOpen; drawPanel(ctx); });
    const status = t("Preview ready: {target}. Adopt with Adopt to put in draft.", { target });
    setPanel(ctx, status, pairText(panel), factRows(panel), rule ? el("p", { class: "note", text: t("Rule: {rule}", { rule }) }) : null, notes,
      ...preview.reservations.map((item) => reservationBox(ctx, item)), commitButton, toggle, ctx.state.customOpen ? customForm(ctx, panel) : null);
    syncCommit(ctx);
  }

  function drawBlocked(ctx, panel) {
    const box = el("div", { class: "state state-error", role: "alert" }, el("p", { text: t("This link is not possible:") }),
      el("ul", {}, ...panel.errors.map((text) => el("li", { text }))), panel.warnings.length ? el("p", { class: "hint", text: panel.warnings.join(" ") }) : null);
    setPanel(ctx, "", pairText(panel), box);
  }

  // A cell that has nothing to link: its state with the reason; a linked one names its address and offers the focus of its function.
  function drawInfo(ctx, panel) {
    const { cell } = panel;
    const link = cell.link;
    const facts = [[t("State"), cell.text], ...(link ? [[t("Group address"), link.address]] : [])];
    const focus = link && link.functionId ? el("a", { class: "button", href: `#focus/${encodeURIComponent(link.functionId)}`, text: t("Show connection in focus graph") }) : null;
    setPanel(ctx, t("State: {text}", { text: cell.text }), pairText(panel), keyValues(facts), el("p", { class: "note", text: cell.reason || t("No further information.") }), focus);
  }

  const PANEL_DRAWERS = {
    idle: (ctx) => setPanel(ctx, t("No cell chosen yet."), el("p", { class: "hint", text: t("Arrow keys choose, Enter opens, Escape closes.") })),
    info: drawInfo,
    loading: (ctx, panel) => setPanel(ctx, t("Preview is loading..."), pairText(panel)),
    done: (ctx, panel) => setPanel(ctx, t("Adopted. The cell is now linked."), pairText(panel)),
    error: (ctx, panel) => setPanel(ctx, "", pairText(panel), stateBox("error", panel.message, panel.retry)),
    blocked: drawBlocked,
    ready: drawReady,
  };

  function drawPanel(ctx) {
    const panel = ctx.state.panel;
    (PANEL_DRAWERS[panel.kind] || PANEL_DRAWERS.idle)(ctx, panel);
    markSelected(ctx);
  }

  // --- preview and commit ---

  function previewPanel(preview, base, retry) {
    if (preview.kind === "ready") return { kind: "ready", preview, ...base };
    if (preview.kind === "blocked") return { kind: "blocked", ...preview, ...base };
    return { kind: "error", message: preview.message, retry, ...base };
  }

  async function openCell(ctx, cell, customAddress = null) {
    const { model } = ctx.state;
    const base = { cell, row: model.rows[cell.rowIndex], col: model.cols[cell.colIndex], customAddress };
    if (M.cellAction(cell.state) === "none") return showPanel(ctx, { kind: "info", ...base }); // also cancels a pending preview
    showPanel(ctx, { kind: "loading", ...base });
    const token = ctx.previews.start();
    const answer = await kit.api("connections.preview", { body: M.previewBody(cell, customAddress) });
    if (!ctx.previews.isCurrent(token) || !ctx.context.isCurrent()) return;
    showPanel(ctx, previewPanel(M.previewModel(answer), base, () => openCell(ctx, cell, customAddress)));
  }

  // The draft changed (own commit, stale token): bar and matrix read it again, once. The draftchange of the bar refresh is ours.
  async function reloadAll(ctx, refocus) {
    ctx.state.ownChange = true;
    try { await Promise.all([kit.refreshChangeBar(), loadMatrix(ctx, refocus)]); } finally { ctx.state.ownChange = false; }
  }

  async function commit(ctx) {
    const { state } = ctx;
    const panel = state.panel;
    const confirmed = [...state.confirmed];
    if (state.busy || panel.kind !== "ready" || !M.canCommit(panel.preview, confirmed)) return;
    state.busy = true;
    const token = ctx.previews.start();
    const answer = await kit.api("draft.connections.add", { body: M.commitBody(panel.cell, panel.preview, confirmed, panel.customAddress) });
    state.busy = false;
    if (!ctx.context.isCurrent()) return;
    const stillShown = ctx.previews.isCurrent(token); // the user may have moved on while the commit was running
    if (answer.ok) {
      kit.toast(t("Link in draft."), "ok");
      if (stillShown) showPanel(ctx, { kind: "done", cell: panel.cell, row: panel.row, col: panel.col, customAddress: null });
      return reloadAll(ctx, stillShown);
    }
    const notice = M.failureNotice(answer);
    if (stillShown) showPanel(ctx, { kind: "error", message: notice.text, retry: null, cell: panel.cell, row: panel.row, col: panel.col, customAddress: panel.customAddress });
    if (notice.reload) await reloadAll(ctx, false);
  }

  // --- events ---

  function onKeydown(ctx, event) {
    const target = event.target.closest && event.target.closest("button.matrix-cell");
    const model = ctx.state.model;
    if (!target || event.altKey || !model) return;
    const key = (event.ctrlKey || event.metaKey) && (event.key === "Home" || event.key === "End") ? `Control+${event.key}` : event.key;
    if (!M.isNavigationKey(key)) return;
    event.preventDefault();
    const here = { row: Number(target.dataset.row), col: Number(target.dataset.col) };
    const next = M.moveFocus(here, key, model.rows.length, model.cols.length);
    const node = setRoving(ctx, next.row, next.col);
    if (node) node.focus();
  }

  function onClick(ctx, event) {
    const target = event.target.closest && event.target.closest("button.matrix-cell");
    const model = ctx.state.model;
    if (!target || !model || ctx.state.busy) return;
    const cell = model.grid[Number(target.dataset.row)]?.[Number(target.dataset.col)];
    if (!cell) return;
    setRoving(ctx, cell.rowIndex, cell.colIndex);
    openCell(ctx, cell);
  }

  // Another change of the draft (undo in the change bar, another tab) changes the cells: read the page again.
  function onDraftChange(ctx, event, listener) {
    if (!ctx.context.isCurrent()) { document.removeEventListener("draftchange", listener); return; }
    const count = event.detail && event.detail.count;
    if (typeof count !== "number") return;
    const changed = ctx.state.lastCount !== undefined && count !== ctx.state.lastCount;
    ctx.state.lastCount = count;
    if (changed && !ctx.state.ownChange) loadMatrix(ctx);
  }

  function wireEvents(ctx) {
    ctx.chrome.gridHost.addEventListener("keydown", (event) => onKeydown(ctx, event));
    ctx.chrome.gridHost.addEventListener("click", (event) => onClick(ctx, event));
    const listener = (event) => onDraftChange(ctx, event, listener);
    document.addEventListener("draftchange", listener);
  }

  // --- start ---

  async function loadRooms(ctx) {
    const answer = await kit.api("project.get");
    if (!ctx.context.isCurrent()) return;
    if (!answer.ok) { ctx.chrome.sidebar.note.textContent = t("Room list not available: {error}", { error: answer.error.message }); return; }
    ctx.rooms = M.roomItems(M.roomOptions(answer.data && answer.data.tree));
    drawSidebar(ctx);
    drawFilterPills(ctx);
  }

  function createContext(context) {
    const state = { space: "", trade: null, onlyUnlinked: false, offset: 0, colOffset: 0, focus: { row: 0, col: 0 }, model: null, panel: { kind: "idle" },
      confirmed: new Set(), customOpen: false, busy: false, ownChange: false, lastCount: undefined };
    const ctx = { context, state, rooms: [], trades: [], loads: M.createSequence(), previews: M.createSequence(), chrome: null };
    ctx.chrome = buildChrome({ filter: (change) => changeFilter(ctx, change), page: (axisName, step) => changePage(ctx, axisName, step) });
    return ctx;
  }

  // The matrix belongs to the advanced view of the project: without it a direct link says where to switch it on.
  function advancedOnly() {
    kit.renderMain(el("section", { class: "settings-view" }, el("div", { class: "view-title" }, el("h1", { text: t("Matrix") })),
      el("p", { class: "state state-info", role: "status" }, t("Matrix belongs to advanced view. Enable it under "),
        el("a", { href: "#project", text: t("Project → Settings") }), ".")));
  }

  async function render(arg, context) {
    if (root.Nav && !root.Nav.advanced()) return advancedOnly();
    const ctx = createContext(context);
    wireEvents(ctx);
    kit.renderWorkspace({ sidebar: ctx.chrome.sidebar.nodes, main: ctx.chrome.main, aside: ctx.chrome.aside, sidebarLabel: t("Rooms and trades"), asideLabel: t("Selected link") });
    drawSidebar(ctx);
    drawPanel(ctx);
    ctx.chrome.gridHost.replaceChildren(kit.loadingState(t("Matrix is loading...")));
    await Promise.all([loadRooms(ctx), loadMatrix(ctx)]);
  }

  root.MatrixView = { render };
  if (typeof Views !== "undefined") Views.register("matrix", render);
}
