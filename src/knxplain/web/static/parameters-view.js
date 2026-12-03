"use strict";

// DOM part of the device parameter view (#parameters and #parameters/<device id>, board 2). The pure part is parameters.js, the
// editing panel of a chosen channel (intents, copy, into the configuration draft) is parameters-actions-view.js (both load before
// this file; the reading age and the new reading are reading-view.js). Loads after app.js and registers the view with Views.register. State lives in one object (ctx.state),
// every function at module level gets ctx as first parameter. All server calls go through kit.api. Every async action is guarded by
// a sequence counter (ctx.searches, ctx.loads): a key, a filter or a navigation that overtakes a pending answer cancels it, so a late
// answer never overwrites a newer list. Choosing a group in the tree asks the server for its hits and tells the editing panel.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const P = root.Parameters;
  const M = root.Matrix;
  const R = root.Reading;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox } = root.PanelView; // panel-view.js loads before this file
  const DEBOUNCE_MS = 250; // typing pauses this long before the server is asked
  const CHOICE_LIMIT = 100; // the device chooser lists at most this many devices
  const subtitle = () => t("The manufacturer structure stays. The search jumps straight to the parameter, whatever level it is on.");
  const intro = () => t("Search the parameters of a device across all levels. A chosen channel gets an intent from the product file or serves as a template; proposals reach the draft only after confirmation.");
  const pageTitle = () => t("Device parameters");
  const sameKey = (path) => JSON.stringify(path);

  // --- device chooser (#parameters) ---

  function chooserItem(choice) {
    return el("li", {}, el("a", { class: "params-device", href: choice.href }, el("span", { class: "params-device-name", text: choice.label }),
      choice.hint ? el("span", { class: "params-device-hint", text: choice.hint }) : null));
  }

  function drawChooser(ctx) {
    const { state, chrome } = ctx;
    const choices = P.deviceChoices(state.devices, state.filter);
    const shown = choices.slice(0, CHOICE_LIMIT);
    chrome.status.textContent = state.devices.length ? tPlural("{shown} of {count} device", "{shown} of {count} devices", state.devices.length, { shown: choices.length }) : "";
    if (!state.devices.length) return chrome.list.replaceChildren(stateBox("info", t("The project has no devices yet.")));
    if (!shown.length) return chrome.list.replaceChildren(stateBox("info", t("No device matches the filter.")));
    const note = P.truncationText(shown.length, choices.length);
    chrome.list.replaceChildren(el("ul", { class: "params-device-list" }, ...shown.map(chooserItem)), ...(note ? [el("p", { class: "hint", text: note })] : []));
  }

  async function loadChooser(ctx) {
    const token = ctx.loads.start();
    const answer = await kit.api("devices.list");
    if (!ctx.loads.isCurrent(token) || !ctx.context.isCurrent()) return;
    if (!answer.ok) return ctx.chrome.list.replaceChildren(stateBox("error", P.failureText(answer), () => loadChooser(ctx)));
    ctx.state.devices = Array.isArray(answer.data) ? answer.data : [];
    drawChooser(ctx);
  }

  function buildChooser(onFilter) {
    const input = el("input", { id: "params-device-filter", type: "search", autocomplete: "off", maxlength: String(P.QUERY_MAX) });
    input.addEventListener("input", () => onFilter(input.value));
    const form = el("form", { class: "params-search", role: "search", "aria-label": t("Search device") }, el("label", { for: "params-device-filter", text: t("Search device") }), input);
    form.addEventListener("submit", (event) => event.preventDefault());
    const status = el("p", { class: "params-status", role: "status", "aria-live": "polite" });
    const list = el("div", { class: "params-devices" });
    const view = el("section", { class: "params-view" }, kit.pageHeading(pageTitle(), t("{intro} Choose a device first.", { intro: intro() })), form, status, list);
    return { view, status, list };
  }

  async function renderChooser(context) {
    const ctx = { context, state: { devices: [], filter: "" }, loads: M.createSequence(), chrome: null };
    ctx.chrome = buildChooser((value) => { ctx.state.filter = value; drawChooser(ctx); });
    kit.renderMain(ctx.chrome.view);
    ctx.chrome.list.replaceChildren(kit.loadingState(t("Devices are loading …")));
    await loadChooser(ctx);
  }

  // --- device view: page chrome ---

  // A filter as a pill: aria-pressed says whether it is on.
  function pill(id, text, pressed, onChange) {
    const button = el("button", { type: "button", class: "pill", id, "aria-pressed": String(pressed), text });
    button.addEventListener("click", () => { const next = button.getAttribute("aria-pressed") !== "true"; button.setAttribute("aria-pressed", String(next)); onChange(next); });
    return button;
  }

  function buildSearch(on) {
    const input = el("input", { id: "params-query", type: "search", autocomplete: "off", maxlength: String(P.QUERY_MAX), placeholder: t("Search parameters (name or level)") });
    input.addEventListener("input", () => on.input(input.value));
    const relevant = pill("params-relevant", t("Only relevant"), true, (checked) => on.toggle({ onlyRelevant: checked }));
    const changed = pill("params-changed", t("Only changed"), false, (checked) => on.toggle({ onlyChanged: checked }));
    const status = el("p", { class: "params-status", role: "status", "aria-live": "polite" });
    const field = el("div", { class: "search-field" }, kit.icon("search"), el("label", { for: "params-query", class: "visually-hidden", text: t("Search parameters (name or level)") }), input);
    const form = el("form", { class: "params-search", role: "search", "aria-label": t("Search parameters") }, field,
      el("div", { class: "pill-row", role: "group", "aria-label": t("Filter") }, relevant, changed, status));
    form.addEventListener("submit", (event) => { event.preventDefault(); on.submit(); });
    return { form, relevant, status };
  }

  function buildSidebar() {
    const device = el("p", { class: "params-device-line visually-hidden" }, el("strong", { id: "params-device-name", text: t("loading …") })); // the tree root names the device
    const tree = el("ul", { class: "sidebar-list params-tree" });
    const others = el("div", { class: "params-others" });
    const choose = el("a", { class: "hint", href: "#parameters", text: t("Choose another device") });
    return { tree, others, name: device.querySelector("#params-device-name"), nodes: [el("p", { class: "panel-title", text: t("Device") }), device, tree, others, choose] };
  }

  function buildChrome(on, actions, reading) {
    const search = buildSearch(on);
    const side = buildSidebar();
    const title = el("h1", { id: "params-title", text: pageTitle() });
    const hiddenNote = el("div", { class: "params-note" });
    const notes = el("div", { class: "params-notes", role: "status" });
    const list = el("div", { class: "params-hits-host" });
    const main = [reading.node, el("div", { class: "view-title" }, title), el("p", { class: "view-intro", text: subtitle() }), search.form, hiddenNote, notes, list];
    const help = el("section", { class: "params-help", "aria-label": t("Help for the parameter"), hidden: true });
    return { sidebar: side.nodes, main, aside: [help, actions.node], help, relevant: search.relevant, tree: side.tree, others: side.others, title, status: search.status, hiddenNote, notes, list, name: side.name };
  }

  // --- device view: tree ---

  function treeItem(ctx, node) {
    const selected = sameKey(node.path) === sameKey(ctx.state.group);
    const button = el("button", { type: "button", class: "sidebar-item params-node", "data-path": sameKey(node.path), "aria-label": node.ariaLabel, "aria-current": selected ? "true" : null },
      el("span", { class: "params-node-label", text: node.label }), node.badge ? el("span", { class: "badge badge-warn", text: node.badge }) : el("span", { class: "params-count", text: String(node.count) }));
    button.addEventListener("click", () => selectGroup(ctx, node.path));
    const kids = node.children.map((child) => treeItem(ctx, child));
    return el("li", {}, button, kids.length ? el("ul", { class: "sidebar-list" }, ...kids) : null);
  }

  function drawTree(ctx) {
    const { chrome, state } = ctx;
    const focused = document.activeElement && document.activeElement.closest ? document.activeElement.closest(".params-node") : null;
    const keep = focused && chrome.tree.contains(focused) ? focused.dataset.path : null;
    chrome.tree.replaceChildren(treeItem(ctx, state.tree));
    const again = keep === null ? null : [...chrome.tree.querySelectorAll(".params-node")].find((button) => button.dataset.path === keep);
    if (again) again.focus();
  }

  function markSelected(ctx) {
    for (const button of ctx.chrome.tree.querySelectorAll(".params-node")) {
      if (button.dataset.path === sameKey(ctx.state.group)) button.setAttribute("aria-current", "true");
      else button.removeAttribute("aria-current");
    }
  }

  // A node asks the server for the parameters below its path (a search with `group`): the list is complete up to 200 hits, also
  // for a group that a cut list never loaded. It needs no answer yet, so it cannot fail before the first one or after a failure.
  function selectGroup(ctx, path) {
    ctx.state.group = path;
    markSelected(ctx);
    ctx.actions.setChannel(path, ctx.state.model ? ctx.state.model.groups : []);
    searchNow(ctx);
  }

  // --- device view: hits ---

  // The value of a hit as a field (select, number, text), saved into the configuration draft when the user leaves it or presses Enter.
  function editField(ctx, view) {
    const edit = view.edit;
    const id = `params-edit-${view.id}`;
    const control = edit.control === "select"
      ? el("select", { id, "data-hit": view.id }, ...edit.options.map((option) => el("option", { value: option.value, text: option.text })))
      : el("input", { id, "data-hit": view.id, type: "text", inputmode: edit.control === "number" ? "decimal" : "text", autocomplete: "off", "aria-describedby": edit.hint ? `${id}-hint` : null });
    control.value = edit.raw;
    control.addEventListener("change", () => saveValue(ctx, view, control));
    if (edit.control !== "select") control.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); saveValue(ctx, view, control); } });
    return el("div", { class: "hit-edit" }, el("label", { for: id, class: "visually-hidden", text: t("Value: {label}", { label: view.label }) }), control, edit.hint ? el("span", { class: "hint", id: `${id}-hint`, text: edit.hint }) : null);
  }

  // The saved draft (configuration.get) plus the new value (configuration.put). Never the bus, never a retained draft: editPlan refuses it.
  const saveValue = (ctx, view, control) => savePlan(ctx, view, control, (data) => P.editPlan(data, view, control.value),
    () => { control.value = view.edit.raw; }, t("Saved in the draft."));

  const discardValue = (ctx, view, button) => savePlan(ctx, view, button, (data) => P.discardPlan(data, view), () => {}, t("Change discarded."));

  // planFor(saved draft) gives the body for configuration.put; onFail restores the field after a refusal.
  async function savePlan(ctx, view, busy, planFor, onFail, savedText) {
    const token = ctx.saves.start();
    const card = busy.closest(".params-hit");
    const say = (text, kind) => { const old = card.querySelector(".hit-message"); if (old) old.remove(); if (text) card.append(el("p", { class: `hit-message hit-${kind}`, role: kind === "error" ? "alert" : "status", text })); };
    busy.setAttribute("aria-busy", "true");
    const current = await kit.api("configuration.get", { params: { address: ctx.state.deviceId } });
    const plan = current.ok ? planFor(current.data) : { ok: false, message: P.failureText(current), clear: false };
    const answer = plan.ok && !plan.same ? await kit.api("configuration.put", { params: { address: ctx.state.deviceId }, body: plan.body }) : null;
    if (!ctx.saves.isCurrent(token) || !ctx.context.isCurrent()) return;
    busy.removeAttribute("aria-busy");
    if (!plan.ok || (answer && !answer.ok)) { onFail(); return say(plan.ok ? P.draftFailureText(answer) : plan.message, "error"); }
    if (plan.same) return say("", "ok");
    ctx.state.refocus = view.id;
    kit.toast(savedText, "ok");
    searchNow(ctx);
  }

  // --- help of one parameter (spec Stufe 4): the hints of the product and the passages of its manuals, in the sidebar ---

  async function showHelp(ctx, view, button) {
    const host = ctx.chrome.help;
    const token = ctx.helps.start();
    host.hidden = false;
    host.replaceChildren(kit.loadingState(t("The help is loading …")));
    const answer = await kit.api("parameters.help", { params: { address: ctx.state.deviceId, id: view.id } });
    if (!ctx.helps.isCurrent(token) || !ctx.context.isCurrent()) return;
    const close = actionButton(t("Close help"), () => { host.hidden = true; button.focus(); });
    if (!answer.ok) return host.replaceChildren(el("p", { class: "hint", role: "alert", text: answer.error.message }), close);
    const help = P.helpView(answer.data);
    const heading = el("h2", { class: "panel-title", tabindex: "-1", text: help.title });
    host.replaceChildren(...[heading,
      help.infoTexts.length ? el("h3", { text: t("Hints from the product data") }) : null, ...help.infoTexts.map((text) => el("p", { class: "params-help-text", text })),
      help.passages.length ? el("h3", { text: t("In the manual") }) : null, help.matchNote ? el("p", { class: "hint", text: help.matchNote }) : null,
      ...help.passages.map((p) => el("div", { class: "params-help-passage" }, el("p", { text: p.text }),
        el("a", { href: p.href, target: "_blank", rel: "noopener", text: t("Open {label}", { label: p.label }) }))),
      help.emptyText ? el("p", { class: "hint", text: help.emptyText }) : null, close].filter(Boolean));
    heading.focus();
  }

  function helpButton(ctx, view) {
    const button = actionButton(t("Help"), () => showHelp(ctx, view, button));
    button.setAttribute("aria-label", t("Help for {label}", { label: view.label }));
    return button;
  }

  const resetValue = (ctx, view, button) => savePlan(ctx, view, button, (data) => P.defaultPlan(data, view), () => {}, t("Set to the default of the manufacturer."));

  function defaultButton(ctx, view) {
    const button = actionButton(t("To default"), () => resetValue(ctx, view, button));
    button.setAttribute("aria-label", t("Set to default: {label} ({std})", { label: view.label, std: view.stdText }));
    return button;
  }

  function discardButton(ctx, view) {
    const button = actionButton(t("Discard change"), () => discardValue(ctx, view, button));
    button.setAttribute("aria-label", t("Discard change: {label}", { label: view.label }));
    return button;
  }

  function hitItem(ctx, view, reading) {
    const side = [view.changed ? el("span", { class: "badge badge-warn", text: view.changedText }) : null, view.hiddenText ? el("span", { class: "badge", text: view.hiddenText }) : null,
      view.local ? el("span", { class: "badge", text: view.localText }) : null,
      view.edit ? editField(ctx, view) : el("p", { class: "params-value", text: view.valueText }), view.resettable ? defaultButton(ctx, view) : null,
      view.discardable ? discardButton(ctx, view) : null, helpButton(ctx, view)];
    return el("li", { class: `params-hit card${view.changed ? " params-changed" : ""}` }, el("div", { class: "hit-main" }, el("p", { class: "params-path", text: view.pathText }),
      el("p", { class: "params-label", text: view.label }), el("p", { class: "hint params-facts-line", text: `${view.stdText} · ${R.sourceLine(view, reading)}` })), el("div", { class: "hit-side" }, ...side));
  }

  function drawHiddenNote(ctx, model) {
    const { chrome } = ctx;
    if (!model.hidden) return chrome.hiddenNote.replaceChildren();
    chrome.hiddenNote.replaceChildren(el("div", { class: "note params-note-box" }, el("p", { text: model.hiddenText }), actionButton(t("Show anyway"), () => showAll(ctx))));
  }

  function listBody(ctx, model) {
    if (model.state === "error") return stateBox("error", model.message, () => runSearch(ctx));
    if (model.hits.length) return el("ul", { class: "params-hits" }, ...model.hits.map((hit) => hitItem(ctx, hit, ctx.state.reading)));
    return stateBox("info", model.message);
  }

  // "<Gerät>: <Kanal>" like the board; the device alone at the root of the tree.
  function drawTitle(ctx) {
    const { state, chrome } = ctx;
    const labels = P.groupLabels(state.model ? state.model.groups : [], state.group); // state.group holds ids, the title shows texts
    const channel = labels.length ? labels[labels.length - 1] : "";
    chrome.title.textContent = [state.deviceName, channel].filter(Boolean).join(": ") || pageTitle();
  }

  function drawNotes(ctx, model) {
    ctx.chrome.notes.replaceChildren(...model.notes.map((text) => el("p", { text })));
  }

  // The answer (already the hits of the chosen group, the server filtered) with the status text, the notes and the truncation note.
  function drawResults(ctx) {
    const { chrome, state } = ctx;
    const model = state.model;
    if (!model) return; // nothing asked yet or the last search failed: the list shows that state itself
    const scope = P.groupLabels(model.groups, state.group).join(" › ");
    chrome.status.textContent = model.state === "error" ? "" : P.statusText(model.total, model.levels, model.hidden, model.truncated, scope);
    drawTitle(ctx);
    drawHiddenNote(ctx, model);
    drawNotes(ctx, model);
    const notes = model.truncatedText ? [el("p", { class: "hint", text: model.truncatedText })] : []; // replaceChildren(null) would print "null"
    chrome.list.replaceChildren(listBody(ctx, model), ...notes);
    if (state.refocus) { const again = chrome.list.querySelector(`[data-hit="${CSS.escape(state.refocus)}"]`); if (again) again.focus(); state.refocus = null; }
  }

  // The tree follows the groups of the last answer (the device alone before the first one). A chosen group that the filters
  // removed resets to the device; true when it did, then the list on screen belongs to the old group and must be asked again.
  function refreshTree(ctx) {
    const { state } = ctx;
    state.tree = P.groupTree(state.model ? state.model.groups : [], state.deviceName);
    const gone = !P.hasGroup(state.tree, state.group);
    if (gone) {
      state.group = [];
      ctx.actions.setChannel([], []);
    }
    drawTree(ctx);
    return gone;
  }

  function drawAll(ctx) {
    if (refreshTree(ctx)) return runSearch(ctx);
    ctx.actions.setGroups(ctx.state.model.groups);
    drawResults(ctx);
  }

  // --- device view: loading and events ---

  function showFailure(ctx, answer) {
    const { chrome, state } = ctx;
    state.model = null;
    chrome.status.textContent = "";
    chrome.hiddenNote.replaceChildren();
    chrome.notes.replaceChildren();
    chrome.list.replaceChildren(stateBox("error", P.failureText(answer), () => runSearch(ctx)));
  }

  // Asks the server. A late answer (another key, filter or search meanwhile, or another view) is dropped.
  async function runSearch(ctx) {
    const token = ctx.searches.start();
    const { chrome, state } = ctx;
    chrome.list.setAttribute("aria-busy", "true");
    if (!state.model) chrome.list.replaceChildren(kit.loadingState(t("Parameters are being searched …")));
    const answer = await kit.api("parameters.search", { params: P.searchUrlParams(state) });
    if (!ctx.searches.isCurrent(token) || !ctx.context.isCurrent()) return;
    chrome.list.removeAttribute("aria-busy");
    if (!answer.ok) return showFailure(ctx, answer);
    state.model = P.parametersModel(answer.data);
    drawAll(ctx);
  }

  // "Weitere Geräte in <Raum>": links to the other devices of the room.
  function drawOthers(ctx, devices) {
    const found = P.sameRoomDevices(devices, ctx.state.deviceId);
    const items = found.items.map((item) => el("li", {}, el("a", { class: "sidebar-item", href: item.href, text: item.label })));
    ctx.chrome.others.replaceChildren(...(items.length ? [el("p", { class: "panel-title", text: t("More devices in {room}", { room: found.room }) }), el("ul", { class: "sidebar-list" }, ...items)] : []));
  }

  async function loadName(ctx) {
    const answer = await kit.api("devices.list");
    if (!ctx.context.isCurrent() || !answer.ok) return;
    const found = P.deviceChoices(answer.data, "").find((choice) => choice.id === ctx.state.deviceId);
    ctx.state.deviceName = found ? found.label : "";
    ctx.chrome.name.textContent = found ? found.label : t("unknown");
    drawOthers(ctx, answer.data);
    drawTitle(ctx);
    if (ctx.state.model) drawAll(ctx);
    else refreshTree(ctx);
  }

  // A key overtakes the pending answer (cancel), the new search starts after the pause.
  function onInput(ctx, value) {
    ctx.state.q = value;
    ctx.searches.cancel();
    clearTimeout(ctx.timer);
    ctx.timer = setTimeout(() => { if (ctx.context.isCurrent()) runSearch(ctx); }, DEBOUNCE_MS);
  }

  function searchNow(ctx) {
    clearTimeout(ctx.timer);
    runSearch(ctx);
  }

  function onToggle(ctx, change) {
    Object.assign(ctx.state, change);
    searchNow(ctx);
  }

  // "Trotzdem anzeigen" = the filter "Nur relevante" off. The button disappears with the answer: the focus moves to the checkbox.
  function showAll(ctx) {
    ctx.chrome.relevant.setAttribute("aria-pressed", "false");
    ctx.chrome.relevant.focus();
    onToggle(ctx, { onlyRelevant: false });
  }

  function createContext(deviceId, context) {
    const state = { deviceId, deviceName: "", q: "", onlyChanged: false, onlyRelevant: true, group: [], model: null, tree: null, reading: null, refocus: null };
    const ctx = { context, state, searches: M.createSequence(), saves: M.createSequence(), helps: M.createSequence(), timer: null, chrome: null };
    ctx.actions = root.ParameterActions.create({ deviceId, isCurrent: () => context.isCurrent(), onSaved: () => searchNow(ctx) });
    ctx.reader = root.ReadingView.create({ deviceId, isCurrent: () => context.isCurrent(), onRead: () => searchNow(ctx),
      onReading: (view) => { ctx.state.reading = view; if (ctx.state.model) drawResults(ctx); } });
    ctx.chrome = buildChrome({ input: (value) => onInput(ctx, value), toggle: (change) => onToggle(ctx, change), submit: () => searchNow(ctx) }, ctx.actions, ctx.reader);
    return ctx;
  }

  async function renderDevice(deviceId, context) {
    const ctx = createContext(deviceId, context);
    kit.renderWorkspace({ sidebar: ctx.chrome.sidebar, main: ctx.chrome.main, aside: ctx.chrome.aside, sidebarLabel: t("Device and channels"), asideLabel: t("Edit channel") });
    refreshTree(ctx);
    await Promise.all([loadName(ctx), runSearch(ctx), ctx.reader.refresh()]);
  }

  const render = (arg, context) => (arg ? renderDevice(arg, context) : renderChooser(context));

  root.ParametersView = { render };
  if (typeof Views !== "undefined") Views.register("parameters", render);
}
