"use strict";

// DOM part of the focus view (#focus/<function unit id>). The pure part is focus.js, the preview and commit helpers are in
// matrix.js (both load before this file). Loads after app.js and registers the view with Views.register. State lives in one
// object (ctx.state), every function at module level gets ctx as first parameter. All server calls go through kit.api.
// Async actions are guarded by sequence counters (ctx.loads for the graph, ctx.previews for preview and commit, ctx.filters for
// the candidate filter of the add panel, ctx.rooms for the room list of the duplicate panel): every state change that overtakes
// a pending action starts or cancels one, so a late answer never overwrites a newer graph or panel.
// "Duplicate function" opens a panel with a room checklist (rooms only, without the own room), a preview of the copies per room
// with the suggested objects, and "Adopt" (the pure parts are templates.js and Focus.duplicateSetup).
// The graph is two lists (senders left, receivers right) around the card of the function. Everything the lines show is also
// text in the lists. The SVG layer is decoration (aria-hidden), sized from the measured boxes.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const M = root.Matrix;
  const F = root.Focus;
  const T = root.Templates;
  const kit = root.Kit;
  const { el, t } = kit;
  const SVG_NS = "http://www.w3.org/2000/svg";
  const dupTitle = () => t("Duplicate function");
  const dupNote = () => t("Duplicates function kind, name, trade and data types into the chosen rooms, each with new group addresses. The objects are only suggested and cannot be changed here.");

  const { actionButton, stateBox, setEnabled } = root.PanelView; // panel-view.js loads before this file

  // --- page chrome: depth switch, status line, actions, panel shell ---

  function buildDepth(on) {
    const group = el("div", { class: "pill-row focus-depth", role: "group", "aria-label": t("Depth") }, el("span", { class: "hint", "aria-hidden": "true", text: t("Depth") }));
    const inputs = F.depthOptions(1).map((option) => {
      const button = el("button", { type: "button", class: "pill", "aria-pressed": "false", "data-depth": String(option.value), text: option.label });
      button.addEventListener("click", () => on.depth(option.value));
      group.append(button);
      return button;
    });
    return { group, inputs };
  }

  function buildActions(on) {
    const buttons = { sender: actionButton(t("Add sender"), () => on.add("sender")), receiver: actionButton(t("Add receiver"), () => on.add("receiver")),
      duplicate: actionButton(t("Duplicate function for another room"), () => on.duplicate()) };
    return { node: el("div", { class: "focus-actions" }, buttons.sender, buttons.receiver, buttons.duplicate), buttons };
  }

  function buildPanel() {
    const title = el("h2", { id: "focus-panel-title", tabindex: "-1" });
    const status = el("p", { class: "matrix-panel-status", role: "status", "aria-live": "polite" });
    const body = el("div", { class: "matrix-panel-body" });
    const node = el("aside", { class: "matrix-panel focus-panel", "aria-labelledby": "focus-panel-title", hidden: true }, title, status, body);
    return { node, title, status, body };
  }

  function buildChrome(on, id) {
    const depth = buildDepth(on);
    const actions = buildActions(on);
    const panel = buildPanel();
    const title = el("h1", { id: "focus-title", text: t("Focus") });
    const status = el("p", { class: "focus-status", role: "status", "aria-live": "polite" });
    const deeper = actionButton(t("Show neighbors of neighbors"), () => on.depth(2));
    deeper.hidden = true;
    const stageHost = el("div", { class: "focus-host", role: "region", "aria-label": t("Focus of the function") });
    const nav = el("nav", { class: "segmented", "aria-label": t("View of the links") }, el("a", { href: "#matrix" }, t("Matrix")),
      el("a", { href: `#focus/${encodeURIComponent(id)}`, "aria-current": "page" }, t("Focus")));
    const facts = el("div", { class: "focus-facts" });
    const library = buildLibrary(on);
    const main = el("div", { class: "focus-view" }, el("div", { class: "view-title" }, title, nav, depth.group),
      el("div", { class: "focus-work" }, el("div", {}, stageHost, el("div", { class: "note focus-note" }, status, deeper)), library.node));
    const aside = [el("h2", { class: "panel-title", text: t("This function") }), facts, actions.node,
      el("p", { class: "note", text: t("A new connection from the focus node offers only suitable devices. The address is created automatically.") }), panel.node];
    return { main, aside, title, inputs: depth.inputs, status, deeper, facts, stageHost, buttons: actions.buttons, panel, library };
  }

  // --- library: the channels of the project by device, dragged onto the senders or the receivers (spec Stufe 4) ---
  // Only a column whose side takes the channel (the candidates of the server: direction and data type) accepts the drop; those columns
  // are marked while dragging. A drop opens the preview of the connection in the panel, "Adopt" puts it into the change list.
  // "Add sender" / "Add receiver" stay the way without dragging (WCAG 2.2, 2.5.7).

  function buildLibrary(on) {
    const search = el("input", { id: "focus-library-search", type: "search", autocomplete: "off", maxlength: String(F.FILTER_MAX) });
    search.addEventListener("input", () => on.libraryFilter(search.value));
    const list = el("div", { class: "focus-library-list" });
    const note = el("p", { class: "hint", role: "status" });
    const node = el("section", { class: "focus-library", "aria-label": t("Library of channels") }, el("h2", { class: "panel-title", text: t("Library") }),
      el("p", { class: "hint", text: t("Drag a channel by its handle ⠿ onto senders or receivers. Only matching sides accept it.") }),
      el("div", { class: "matrix-field" }, el("label", { for: "focus-library-search", text: t("Search channel or device") }), search), note, list);
    return { node, list, note };
  }

  function libraryChannel(ctx, channel) {
    const sides = [channel.sender ? t("Sender") : "", channel.receiver ? t("Receiver") : ""].filter(Boolean).join(" / ");
    const node = el("li", { class: "focus-channel", draggable: "true" }, el("span", { class: "fn-grip", "aria-hidden": "true", text: "⠿" }),
      el("span", {}, el("span", { text: channel.sub || channel.id }), el("span", { class: "room-hint", text: [channel.tag, sides].filter(Boolean).join(" · ") })));
    node.addEventListener("dragstart", (event) => {
      ctx.state.dragging = channel.id;
      event.dataTransfer.setData("text/plain", channel.id);
      event.dataTransfer.effectAllowed = "link";
      markColumns(ctx);
    });
    node.addEventListener("dragend", () => { ctx.state.dragging = null; markColumns(ctx); });
    return node;
  }

  function drawLibrary(ctx) {
    const library = F.libraryModel(ctx.state.model);
    ctx.chrome.library.note.textContent = library.note;
    // Devices start closed; one the user opened stays open across a redraw. While searching every hit is open.
    const searching = Boolean(ctx.state.libraryFilter.trim());
    ctx.chrome.library.list.replaceChildren(...library.groups.map((group) => {
      const details = el("details", { class: "focus-device", open: searching || ctx.state.openDevices.has(group.device) },
        el("summary", {}, el("span", { class: "focus-device-head" }, el("strong", { text: group.device }), el("span", { class: "hint", text: ` (${group.channels.length})` }),
          group.room ? el("span", { class: "room-hint", text: group.room }) : "")),
        el("ul", { class: "focus-channel-list" }, ...group.channels.map((channel) => libraryChannel(ctx, channel))));
      details.addEventListener("toggle", () => {
        if (searching) return;
        if (details.open) ctx.state.openDevices.add(group.device); else ctx.state.openDevices.delete(group.device);
      });
      return details;
    }));
  }

  // The library search asks the server for the candidates again (like the filter of the add panel); a late answer is dropped.
  function scheduleLibrary(ctx, text) {
    ctx.state.libraryFilter = text;
    root.clearTimeout(ctx.state.libraryTimer);
    ctx.state.libraryTimer = root.setTimeout(async () => {
      const token = ctx.library.start();
      const answer = await kit.api("focus.get", { params: { function_id: ctx.id, depth: ctx.state.depth, q: F.filterQuery(ctx.state.libraryFilter) } });
      if (!ctx.library.isCurrent(token) || !ctx.context.isCurrent() || !answer.ok) return;
      const model = F.focusModel(answer.data);
      if (model.state !== "ready") return;
      ctx.state.model = { ...ctx.state.model, candidates: model.candidates, candidateTotals: model.candidateTotals };
      drawLibrary(ctx);
    }, F.FILTER_DELAY_MS);
  }

  function markColumns(ctx) {
    for (const column of ctx.chrome.stageHost.querySelectorAll(".focus-col[data-side]")) {
      const fits = Boolean(ctx.state.dragging) && Boolean(F.dropPair(ctx.state.model, column.dataset.side, ctx.state.dragging));
      column.classList.toggle("focus-drop-ok", fits);
      if (!fits) column.classList.remove("focus-drop-over");
    }
  }

  function dropColumn(ctx, column) {
    const pair = () => (ctx.state.dragging ? F.dropPair(ctx.state.model, column.dataset.side, ctx.state.dragging) : null);
    column.addEventListener("dragover", (event) => {
      if (!pair()) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "link";
      column.classList.add("focus-drop-over");
    });
    column.addEventListener("dragleave", () => column.classList.remove("focus-drop-over"));
    column.addEventListener("drop", (event) => {
      const found = pair();
      if (!found) return;
      event.preventDefault();
      ctx.state.dragging = null;
      markColumns(ctx);
      runPreview(ctx, column.dataset.side, found);
    });
  }

  // The facts of the function next to the graph: room, trade and the counts of the two sides.
  function drawFacts(ctx, model) {
    const rows = model ? [[t("Room"), model.center.roomText], [t("Trade"), model.center.tradeText], [t("Sender"), String(model.senders.length)], [t("Receiver"), String(model.receivers.length)]] : [];
    ctx.chrome.facts.replaceChildren(...(rows.length ? [el("dl", { class: "kv" }, ...rows.flatMap(([name, value]) => [el("dt", { text: name }), el("dd", { text: value })]))] : []));
  }

  function markDepth(ctx) {
    for (const button of ctx.chrome.inputs) button.setAttribute("aria-pressed", String(Number(button.dataset.depth) === ctx.state.depth));
  }

  // --- the graph: two lists around the card, the lines on top of a decorative layer ---

  // One other address of a neighbour. The names behind it (depth 2) are a nested list, "and N more" closes it.
  function alsoItem(entry) {
    const names = entry.neighbours.map((other) => el("li", { text: other.title }));
    if (entry.moreText) names.push(el("li", { class: "focus-more", text: entry.moreText }));
    const nested = names.length ? el("ul", { class: "focus-names", "aria-label": t("More objects at {address}", { address: entry.address }) }, ...names) : null;
    return el("li", {}, entry.text, nested);
  }

  function neighbourItem(node) {
    const meta = [node.kindLabel, node.addressText, node.role].filter(Boolean).join(" · ");
    const also = node.also.length ? el("ul", { class: "focus-also", "aria-label": t("More connections of {title}", { title: node.title }) }, ...node.also.map(alsoItem)) : null;
    return el("li", { class: "focus-item" }, el("strong", { class: "focus-name", text: node.name || t("Unnamed object") }),
      node.sub ? el("span", { class: "focus-sub", text: node.sub }) : null, el("span", { class: "focus-meta", text: meta }), also);
  }

  function neighbourColumn(id, title, nodes, emptyText) {
    const items = nodes.length ? nodes.map(neighbourItem) : [el("li", { class: "focus-empty", text: emptyText })];
    return el("section", { class: "focus-col", "aria-labelledby": id }, el("h2", { id, text: `${title} (${nodes.length})` }), el("ul", { class: "focus-list" }, ...items));
  }

  function centerCard(center) {
    const addresses = center.addresses.map((entry) => el("li", { text: entry.text }));
    return el("section", { class: "focus-center", "aria-labelledby": "focus-center-title" }, el("h2", { id: "focus-center-title", text: center.title }),
      el("p", { class: "focus-kind", text: center.kindLabel }), center.sub ? el("p", { class: "focus-sub", text: center.sub }) : null,
      el("ul", { class: "focus-addresses", "aria-label": t("Group addresses of the function") }, ...addresses));
  }

  function buildStage(model) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "focus-lines");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    const senders = neighbourColumn("focus-senders-title", t("Sender"), model.senders, model.senderEmptyText);
    const receivers = neighbourColumn("focus-receivers-title", t("Receiver"), model.receivers, model.receiverEmptyText);
    senders.dataset.side = "sender";  // drop targets of the library
    receivers.dataset.side = "receiver";
    const center = centerCard(model.center);
    const node = el("div", { class: "focus-stage" }, svg, el("div", { class: "focus-grid" }, senders, center, receivers));
    return { node, svg, center, left: [...senders.querySelectorAll("li.focus-item")], right: [...receivers.querySelectorAll("li.focus-item")] };
  }

  function boxOf(node, base) {
    const rect = node.getBoundingClientRect();
    return { left: rect.left - base.left, right: rect.right - base.left, top: rect.top - base.top, width: rect.width, height: rect.height };
  }

  function measure(stage) {
    const base = stage.node.getBoundingClientRect();
    const own = (node) => boxOf(node, base);
    return { width: base.width, height: base.height, center: own(stage.center), left: stage.left.map(own), right: stage.right.map(own) };
  }

  function svgPath(d) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    return path;
  }

  // The lines follow the measured boxes: drawn after every render and when the stage changes its size.
  function drawLines(ctx) {
    const stage = ctx.state.stage;
    if (!stage || !stage.node.isConnected) return;
    const layout = F.connectorLayout(measure(stage));
    stage.svg.setAttribute("width", String(layout.width));
    stage.svg.setAttribute("height", String(layout.height));
    stage.svg.setAttribute("viewBox", `0 0 ${layout.width} ${layout.height}`);
    stage.svg.replaceChildren(...layout.lines.map((item) => svgPath(item.d)));
  }

  function drawModel(ctx, model) {
    const { chrome, state } = ctx;
    state.model = model;
    if (model.state !== "ready") {
      const failed = model.state === "error";
      state.stage = null;
      chrome.status.textContent = "";
      chrome.title.textContent = t("Focus");
      chrome.deeper.hidden = true;
      drawFacts(ctx, null);
      chrome.stageHost.replaceChildren(stateBox(failed ? "error" : "info", model.message, failed ? () => loadFocus(ctx) : null));
      return;
    }
    state.stage = buildStage(model);
    chrome.stageHost.replaceChildren(state.stage.node);
    for (const column of chrome.stageHost.querySelectorAll(".focus-col[data-side]")) dropColumn(ctx, column);
    drawLibrary(ctx);
    if (state.libraryFilter) scheduleLibrary(ctx, state.libraryFilter); // a reload brings unfiltered candidates: the typed search again
    chrome.status.textContent = `${model.summary} · ${model.hiddenText}`;
    chrome.title.textContent = t("Focus: {title}", { title: model.center.title });
    chrome.deeper.hidden = !(state.depth < 2 && model.hidden > 0);
    drawFacts(ctx, model);
    drawLines(ctx);
    if (state.panel.kind !== "form") return;
    fillResults(ctx); // the candidates came with this answer: an open form shows them
    // This answer may be older than the typed filter (the refresh for it landed first): ask again instead of staying stale.
    if (F.needsCandidateRefresh(state.modelFilter, state.filter)) refreshCandidates(ctx);
  }

  // Reads the graph. A late answer (another depth, a newer load, another view meanwhile) is dropped. quiet keeps the old graph on
  // screen while the new one loads (depth switch, reload after a commit).
  async function loadFocus(ctx, quiet = false) {
    const token = ctx.loads.start();
    const { chrome, state } = ctx;
    chrome.stageHost.setAttribute("aria-busy", "true");
    if (!quiet || !state.stage) chrome.stageHost.replaceChildren(kit.loadingState(t("Loading function …")));
    const query = F.filterQuery(state.filter); // the candidates come filtered the way the open form shows them
    const answer = await kit.api("focus.get", { params: { function_id: ctx.id, depth: state.depth, q: query } });
    if (!ctx.loads.isCurrent(token) || !ctx.context.isCurrent()) return;
    chrome.stageHost.removeAttribute("aria-busy");
    if (!answer.ok) {
      state.stage = null;
      chrome.status.textContent = "";
      chrome.stageHost.replaceChildren(stateBox("error", answer.error.message, () => loadFocus(ctx)));
      return;
    }
    state.modelFilter = query || "";
    drawModel(ctx, F.focusModel(answer.data));
  }

  function changeDepth(ctx, value) {
    ctx.state.depth = value;
    markDepth(ctx);
    loadFocus(ctx, true);
  }

  // --- add panel: choose a free object, preview, commit ---

  // Every change of the panel overtakes a pending preview or commit answer: it is cancelled here, in one place.
  function showPanel(ctx, next) {
    ctx.previews.cancel();
    ctx.rooms.cancel(); // the room list of the duplicate panel must not land in the next panel
    ctx.filters.cancel(); // a filter request or its pending timer must not land in the next panel
    root.clearTimeout(ctx.state.timer);
    ctx.state.form = null;
    ctx.state.panel = next;
    ctx.state.confirmed = new Set();
    drawPanel(ctx);
  }

  function setPanel(ctx, title, status, ...nodes) {
    const { panel } = ctx.chrome;
    const hadFocus = panel.node.contains(document.activeElement);
    panel.title.textContent = title;
    panel.status.textContent = status;
    panel.body.replaceChildren(...nodes.filter(Boolean));
    if (hadFocus && !panel.node.contains(document.activeElement)) panel.title.focus(); // the focused button was replaced
  }

  const titleOf = (ctx, side) => F.addPanelModel(ctx.state.model, side).title;

  function closePanel(ctx, side) {
    showPanel(ctx, { kind: "idle" });
    ctx.chrome.buttons[side].focus();
  }

  // A fresh form starts without a filter; "Back to selection" (keep) returns to the filter the user had typed.
  function openPanel(ctx, side, keep = false) {
    if (!keep) ctx.state.filter = "";
    showPanel(ctx, { kind: "form", side });
    (ctx.chrome.panel.body.querySelector("input") || ctx.chrome.panel.title).focus();
  }

  const noteOf = (text) => (text ? el("p", { class: "hint", text }) : null);

  // The text filter: typing waits FILTER_DELAY_MS, then only the candidates are asked for again (the input keeps the focus).
  function scheduleFilter(ctx, text) {
    ctx.state.filter = text;
    ctx.filters.cancel(); // an older request must not land after the typing went on
    root.clearTimeout(ctx.state.timer);
    ctx.state.timer = root.setTimeout(() => refreshCandidates(ctx), F.FILTER_DELAY_MS);
  }

  function filterField(ctx) {
    const input = el("input", { type: "search", id: "focus-filter", autocomplete: "off", maxlength: String(F.FILTER_MAX) });
    input.value = ctx.state.filter;
    input.addEventListener("input", () => scheduleFilter(ctx, input.value));
    return el("div", { class: "matrix-field" }, el("label", { for: "focus-filter", text: t("Filter objects") }), input);
  }

  // Fills the candidate select, the note and the live count of the open form; the filter input is not touched.
  function fillResults(ctx) {
    const { state } = ctx;
    const form = state.form;
    if (!form || !form.results.isConnected) return;
    const model = F.addPanelModel(state.model, state.panel.side, state.modelFilter);
    const stale = F.needsCandidateRefresh(state.modelFilter, state.filter); // the list belongs to an older filter: it is on its way
    const select = el("select", { id: "focus-candidate" }, ...model.options.map((option) => el("option", { value: option.id, text: option.label })));
    if (model.options.some((option) => option.id === state.selected)) select.value = state.selected;
    select.addEventListener("change", () => { state.selected = select.value; });
    const field = model.empty ? el("p", { text: stale ? t("Updating selection …") : model.note }) : el("div", { class: "matrix-field" },
      el("label", { for: "focus-candidate", text: model.label }), select);
    form.results.replaceChildren(...[field, model.empty ? null : noteOf(model.note)].filter(Boolean)); // replaceChildren(null) would add the text "null"
    if (model.empty || stale) form.preview.setAttribute("aria-disabled", "true");
    else form.preview.removeAttribute("aria-disabled");
    ctx.chrome.panel.status.textContent = stale ? "" : model.empty ? model.note : model.status;
  }

  // Asks for the candidates again with the typed filter. A late answer (more typing, another panel) is dropped.
  async function refreshCandidates(ctx) {
    const { state } = ctx;
    const token = ctx.filters.start();
    const query = F.filterQuery(state.filter);
    const answer = await kit.api("focus.get", { params: { function_id: ctx.id, depth: 1, q: query } });
    if (!ctx.filters.isCurrent(token) || !ctx.context.isCurrent() || state.panel.kind !== "form" || !state.form) return;
    const model = answer.ok ? F.focusModel(answer.data) : null;
    if (!model || model.state !== "ready") {
      const message = model ? model.message : answer.error.message;
      state.form.results.replaceChildren(stateBox("error", message, () => refreshCandidates(ctx)));
      state.form.preview.setAttribute("aria-disabled", "true"); // the select is gone: nothing to preview
      return;
    }
    state.model = { ...state.model, candidates: model.candidates, candidateTotals: model.candidateTotals };
    state.modelFilter = query || "";
    fillResults(ctx);
  }

  function drawForm(ctx, panel) {
    const model = F.addPanelModel(ctx.state.model, panel.side, ctx.state.modelFilter);
    const cancel = actionButton(t("Cancel"), () => closePanel(ctx, panel.side));
    if (model.unavailable) return setPanel(ctx, model.title, "", el("p", { text: model.unavailable }), noteOf(model.roleNote), cancel);
    const results = el("div", { class: "focus-results" });
    const preview = actionButton(t("Check preview"), () => startPreview(ctx, panel.side), "button button-primary");
    ctx.state.form = { results, preview };
    setPanel(ctx, model.title, "", filterField(ctx), results, noteOf(model.roleNote), preview, cancel);
    fillResults(ctx);
    if (F.needsCandidateRefresh(ctx.state.modelFilter, ctx.state.filter)) refreshCandidates(ctx);
  }

  const nodeTitle = (model, id) => ([...model.senders, ...model.receivers].find((node) => node.id === id) || { title: id }).title;

  function pairNames(ctx, side, pair) {
    const mine = side === "sender" ? pair.rowId : pair.colId;
    const partner = side === "sender" ? pair.colId : pair.rowId;
    const option = F.addPanelModel(ctx.state.model, side).options.find((entry) => entry.id === mine);
    return { candidate: option ? option.label : mine, partner: nodeTitle(ctx.state.model, partner) };
  }

  function startPreview(ctx, side) {
    if (ctx.state.panel.kind !== "form") return;
    const select = ctx.chrome.panel.body.querySelector("select");
    const pair = F.connectionPair(side, select && select.value, F.addPanelModel(ctx.state.model, side).partner);
    if (pair) runPreview(ctx, side, pair);
  }

  function previewPanel(preview, base, retry) {
    if (preview.kind === "ready") return { kind: "ready", preview, ...base };
    if (preview.kind === "blocked") return { kind: "blocked", ...preview, ...base };
    return { kind: "error", message: preview.message, retry, ...base };
  }

  async function runPreview(ctx, side, pair) {
    const base = { side, pair, names: pairNames(ctx, side, pair) };
    showPanel(ctx, { kind: "loading", ...base });
    const token = ctx.previews.start();
    const answer = await kit.api("connections.preview", { body: M.previewBody(pair) });
    if (!ctx.previews.isCurrent(token) || !ctx.context.isCurrent()) return;
    showPanel(ctx, previewPanel(M.previewModel(answer), base, () => runPreview(ctx, side, pair)));
  }

  function factRows(ctx, panel) {
    const { names, preview, side } = panel;
    const facts = [[side === "sender" ? t("New sender") : t("New receiver"), names.candidate], [t("Connected with"), names.partner],
      [t("Group address of the connection"), F.addressFact(ctx.state.model, preview.address).text], [t("Rule"), preview.descriptions.join(" ") || t("The server names no change.")]];
    return el("dl", { class: "matrix-facts" }, ...facts.flatMap(([name, value]) => [el("dt", { text: name }), el("dd", { text: value })]));
  }

  function reservationBox(ctx, item) {
    const box = el("input", { type: "checkbox", id: `focus-reservation-${item.id}` });
    box.checked = ctx.state.confirmed.has(item.id);
    box.addEventListener("change", () => {
      if (box.checked) ctx.state.confirmed.add(item.id);
      else ctx.state.confirmed.delete(item.id);
      syncCommit(ctx);
    });
    return el("fieldset", { class: "matrix-reservation" }, el("legend", { text: item.message }), el("div", { class: "matrix-check" }, box,
      el("label", { for: box.id, text: t("Confirm exception") })));
  }

  // "Adopt" stays focusable (aria-disabled) until every reservation is confirmed.
  function syncCommit(ctx) {
    const commitButton = ctx.chrome.panel.body.querySelector(".focus-commit");
    if (!commitButton) return;
    if (M.canCommit(ctx.state.panel.preview, [...ctx.state.confirmed])) commitButton.removeAttribute("aria-disabled");
    else commitButton.setAttribute("aria-disabled", "true");
  }

  const backButton = (ctx, side) => actionButton(t("Back to selection"), () => openPanel(ctx, side, true));

  function drawReady(ctx, panel) {
    const { preview, side } = panel;
    const commitButton = actionButton(t("Adopt"), () => commit(ctx), "button button-primary focus-commit");
    const notes = preview.warnings.length ? el("ul", { class: "matrix-warnings" }, ...preview.warnings.map((text) => el("li", { text: t("Note: {text}", { text }) }))) : null;
    const target = preview.address ? t("Group address {address}", { address: preview.address }) : t("new link");
    const warning = F.addressFact(ctx.state.model, preview.address).warning;
    setPanel(ctx, titleOf(ctx, side), t("Preview ready: {target}. Adopt with Adopt to put in draft.", { target }), factRows(ctx, panel),
      warning ? el("p", { class: "focus-warning", role: "note", text: warning }) : null, notes,
      ...preview.reservations.map((item) => reservationBox(ctx, item)), commitButton, backButton(ctx, side));
    syncCommit(ctx);
  }

  function drawBlocked(ctx, panel) {
    const box = el("div", { class: "state state-error", role: "alert" }, el("p", { text: t("This link is not possible:") }),
      el("ul", {}, ...panel.errors.map((text) => el("li", { text }))), panel.warnings.length ? el("p", { class: "hint", text: panel.warnings.join(" ") }) : null);
    setPanel(ctx, titleOf(ctx, panel.side), "", box, backButton(ctx, panel.side));
  }

  // --- duplicate panel: choose rooms, preview, commit (functions.duplicate.preview, draft.function-duplicates.add) ---

  function closeDuplicate(ctx) {
    showPanel(ctx, { kind: "idle" });
    ctx.chrome.buttons.duplicate.focus();
  }

  const dupCancel = (ctx) => actionButton(t("Cancel"), () => closeDuplicate(ctx));

  function readDuplicate(ctx, project, catalog) {
    const model = catalog.ok ? T.catalogModel(catalog.data) : null;
    const setup = F.duplicateSetup(project.ok && project.data ? project.data.tree : [], model, ctx.id);
    return { ...setup, catalog: model, error: project.ok ? "" : project.error.message, selected: new Set(), ui: null };
  }

  // Reads the rooms (project.get) and the function catalog (own room, kind, role names). A late answer is dropped.
  async function openDuplicate(ctx) {
    showPanel(ctx, { kind: "dup-loading" });
    const token = ctx.rooms.start();
    const [project, catalog] = await Promise.all([kit.api("project.get"), kit.api("functions.catalog")]);
    if (!ctx.rooms.isCurrent(token) || !ctx.context.isCurrent()) return;
    ctx.state.dup = readDuplicate(ctx, project, catalog);
    showPanel(ctx, { kind: "dup-form" });
    (ctx.chrome.panel.body.querySelector("input") || ctx.chrome.panel.title).focus();
  }

  // Every chosen room gets one new function: the estimate equals the number of rooms.
  const dupInfo = (ctx) => T.selectionLimit(ctx.state.dup.selected.size, ctx.state.dup.selected.size, T.MAX_PLANS);

  // The limit text says why "Check preview" is not available; it is an alert only when the limit is exceeded.
  function syncDuplicate(ctx) {
    const { ui } = ctx.state.dup;
    const info = dupInfo(ctx);
    ui.limit.textContent = info.text;
    if (info.over) ui.limit.setAttribute("role", "alert");
    else ui.limit.removeAttribute("role");
    setEnabled(ui.preview, info.allowed);
  }

  function drawDupForm(ctx) {
    const dup = ctx.state.dup;
    if (dup.error) return setPanel(ctx, dupTitle(), "", stateBox("error", t("Room list not available: {error}", { error: dup.error }), () => openDuplicate(ctx)), dupCancel(ctx));
    if (!dup.options.length) return setPanel(ctx, dupTitle(), "", el("p", { text: t("There is no other room into which this function can be duplicated.") }), dupCancel(ctx));
    const choices = (filter) => T.roomChoices(dup.options, null, filter);
    const checklist = root.PanelView.roomChecklist({ id: "focus-dup-rooms", legend: t("Target rooms"), choices, selected: dup.selected, onChange: () => syncDuplicate(ctx) });
    const preview = actionButton(t("Check preview"), () => startDuplicatePreview(ctx), "button button-primary");
    dup.ui = { limit: el("p", { class: "tpl-limit" }), preview };
    syncDuplicate(ctx);
    setPanel(ctx, dupTitle(), "", el("p", { class: "hint", text: dupNote() }), checklist.node, dup.ui.limit, preview, dupCancel(ctx));
  }

  function startDuplicatePreview(ctx) {
    if (ctx.state.panel.kind === "dup-form" && dupInfo(ctx).allowed) runDuplicatePreview(ctx);
  }

  function duplicateFlow(ctx, answer, rooms) {
    const retry = () => runDuplicatePreview(ctx);
    if (!answer.ok) return { kind: "dup-error", message: answer.error.message, retry };
    const { catalog, templateId } = ctx.state.dup;
    const summary = T.previewSummary(answer.data, { roomLabels: T.roomLabels(ctx.state.dup.options), roleLabel: T.roleFinder(catalog, () => templateId) });
    return summary.state === "ready" ? { kind: "dup-ready", rooms, summary } : { kind: "dup-error", message: summary.message, retry };
  }

  async function runDuplicatePreview(ctx) {
    const rooms = [...ctx.state.dup.selected];
    showPanel(ctx, { kind: "dup-wait" });
    const token = ctx.previews.start();
    const answer = await kit.api("functions.duplicate.preview", { params: { function_id: ctx.id }, body: T.previewBody(rooms) });
    if (!ctx.previews.isCurrent(token) || !ctx.context.isCurrent()) return;
    showPanel(ctx, duplicateFlow(ctx, answer, rooms));
  }

  function drawDupReady(ctx, panel) {
    const commitButton = actionButton(t("Adopt"), () => commitDuplicate(ctx), "button button-primary");
    setEnabled(commitButton, T.canApply(panel.summary));
    const back = actionButton(t("Back to selection"), () => showPanel(ctx, { kind: "dup-form" }));
    setPanel(ctx, dupTitle(), t("Preview ready: {counts}. “Adopt” puts it in the draft.", { counts: panel.summary.countsText }), root.PanelView.previewBlock(panel.summary), commitButton, back);
  }

  // Sends exactly the previewed rooms, objects and token (T.duplicateBody). A 409 or 422 drops the preview: "Reload" previews again.
  async function commitDuplicate(ctx) {
    const { state } = ctx;
    const panel = state.panel;
    const body = panel.kind === "dup-ready" ? T.duplicateBody(ctx.id, panel.rooms, panel.summary) : null;
    if (!body || state.busy) return;
    state.busy = true;
    const token = ctx.previews.start();
    const answer = await kit.api("draft.function-duplicates.add", { body });
    state.busy = false;
    if (!ctx.context.isCurrent()) return;
    const stillShown = ctx.previews.isCurrent(token); // the user may have moved on while the commit was running
    if (answer.ok) {
      const text = T.commitText(panel.summary);
      kit.toast(text, "ok");
      if (stillShown) showPanel(ctx, { kind: "dup-done", text: t("{text}. The duplicates are in the draft.", { text }) });
      return reloadAll(ctx);
    }
    const notice = T.failureNotice(answer, t("The duplicates could not be adopted."));
    if (stillShown) showPanel(ctx, { kind: "dup-error", message: notice.text, retry: () => runDuplicatePreview(ctx) });
    if (notice.reload) await reloadAll(ctx);
  }

  const previewLoading = () => t("Preview is loading...");
  const focusReloaded = () => t("The focus was reloaded.");

  const PANEL_DRAWERS = {
    idle: (ctx) => setPanel(ctx, "", ""),
    "dup-loading": (ctx) => setPanel(ctx, dupTitle(), t("Loading rooms …"), kit.loadingState(t("Loading rooms …"))),
    "dup-wait": (ctx) => setPanel(ctx, dupTitle(), previewLoading(), kit.loadingState(previewLoading())),
    "dup-form": drawDupForm,
    "dup-ready": drawDupReady,
    "dup-error": (ctx, panel) => setPanel(ctx, dupTitle(), "", stateBox("error", panel.message, panel.retry), actionButton(t("Back to selection"), () => showPanel(ctx, { kind: "dup-form" })), dupCancel(ctx)),
    "dup-done": (ctx, panel) => setPanel(ctx, dupTitle(), panel.text, el("p", { text: focusReloaded() }), dupCancel(ctx)),
    form: drawForm,
    loading: (ctx, panel) => setPanel(ctx, titleOf(ctx, panel.side), previewLoading(), el("p", { class: "matrix-pair", text: `${panel.names.candidate} → ${panel.names.partner}` })),
    done: (ctx, panel) => setPanel(ctx, titleOf(ctx, panel.side), t("Adopted. The link is in the draft."), el("p", { text: focusReloaded() })),
    error: (ctx, panel) => setPanel(ctx, titleOf(ctx, panel.side), "", stateBox("error", panel.message, panel.retry), backButton(ctx, panel.side)),
    blocked: drawBlocked,
    ready: drawReady,
  };

  function drawPanel(ctx) {
    const panel = ctx.state.panel;
    ctx.chrome.panel.node.hidden = panel.kind === "idle";
    (PANEL_DRAWERS[panel.kind] || PANEL_DRAWERS.idle)(ctx, panel);
  }

  // The draft changed (own commit, stale token): bar and graph read it again, once. The draftchange of the bar refresh is ours.
  async function reloadAll(ctx) {
    ctx.state.ownChange = true;
    try { await Promise.all([kit.refreshChangeBar(), loadFocus(ctx, true)]); } finally { ctx.state.ownChange = false; }
  }

  async function commit(ctx) {
    const { state } = ctx;
    const panel = state.panel;
    const confirmed = [...state.confirmed];
    if (state.busy || panel.kind !== "ready" || !M.canCommit(panel.preview, confirmed)) return;
    state.busy = true;
    const token = ctx.previews.start();
    const answer = await kit.api("draft.connections.add", { body: M.commitBody(panel.pair, panel.preview, confirmed) });
    state.busy = false;
    if (!ctx.context.isCurrent()) return;
    const stillShown = ctx.previews.isCurrent(token); // the user may have moved on while the commit was running
    if (answer.ok) {
      kit.toast(t("Link in draft."), "ok");
      if (stillShown) showPanel(ctx, { kind: "done", side: panel.side });
      return reloadAll(ctx);
    }
    const notice = M.failureNotice(answer);
    if (stillShown) showPanel(ctx, { kind: "error", message: notice.text, retry: null, side: panel.side, pair: panel.pair, names: panel.names });
    if (notice.reload) await reloadAll(ctx);
  }

  // --- events and start ---

  // Another change of the draft (undo in the change bar, another tab) changes the graph: read it again, close an open preview.
  function onDraftChange(ctx, event, listener) {
    if (!ctx.context.isCurrent()) { document.removeEventListener("draftchange", listener); return; }
    const count = event.detail && event.detail.count;
    if (typeof count !== "number") return;
    const changed = ctx.state.lastCount !== undefined && count !== ctx.state.lastCount;
    ctx.state.lastCount = count;
    if (!changed || ctx.state.ownChange) return;
    showPanel(ctx, { kind: "idle" });
    loadFocus(ctx, true);
  }

  function onResize(ctx, observer) {
    if (!ctx.context.isCurrent()) { observer.disconnect(); return; }
    root.requestAnimationFrame(() => drawLines(ctx));
  }

  function wireEvents(ctx) {
    const listener = (event) => onDraftChange(ctx, event, listener);
    document.addEventListener("draftchange", listener);
    if (!root.ResizeObserver) return;
    const observer = new root.ResizeObserver(() => onResize(ctx, observer));
    observer.observe(ctx.chrome.stageHost);
  }

  function createContext(context, id) {
    const state = { depth: 1, model: null, stage: null, panel: { kind: "idle" }, confirmed: new Set(), selected: "", busy: false, ownChange: false, lastCount: undefined,
      filter: "", modelFilter: "", timer: 0, form: null, dup: null, dragging: null, libraryFilter: "", libraryTimer: 0, openDevices: new Set() };
    const ctx = { context, id, state, loads: M.createSequence(), previews: M.createSequence(), filters: M.createSequence(), rooms: M.createSequence(),
      library: M.createSequence(), chrome: null };
    ctx.chrome = buildChrome({ depth: (value) => changeDepth(ctx, value), add: (side) => openPanel(ctx, side), duplicate: () => openDuplicate(ctx),
      libraryFilter: (text) => scheduleLibrary(ctx, text) }, id);
    markDepth(ctx);
    return ctx;
  }

  // #focus without an id has nothing to show: functions are chosen in their room (#rooms).
  async function render(arg, context) {
    const id = F.routeId(arg);
    if (!id) {
      root.location.replace("#rooms");
      return;
    }
    const ctx = createContext(context, id);
    wireEvents(ctx);
    kit.renderWorkspace({ main: ctx.chrome.main, aside: ctx.chrome.aside, asideLabel: t("This function") });
    drawPanel(ctx);
    await loadFocus(ctx);
  }

  root.FocusView = { render };
  if (typeof Views !== "undefined") Views.register("focus", render);
}
