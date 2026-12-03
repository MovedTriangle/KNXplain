"use strict";

// DOM part of the room template view (#templates, #templates/<template id>). The pure part is templates.js, the shared pieces
// (action button, state box, room checklist, preview block, draft watcher) are in panel-view.js, the stale-answer guard
// (createSequence) is in matrix.js; all load before this file. Loads after app.js and registers the view with Views.register.
// State lives in one object (ctx.state), every function at module level gets ctx as first parameter. All server calls go through
// kit.api. Async actions are guarded by sequence counters: ctx.loads (reading the lists), ctx.roomLoads (the room tree), ctx.edits
// (create, update, delete) and ctx.flows.apply / ctx.flows.propagate (preview and commit of the two preview panels). Every state
// change that overtakes a pending action starts or cancels one, so a late answer never overwrites a newer state.
// Three columns: the templates (left), the selected template with its functions (middle), the rooms to apply it to (right).
// "Funktion hinzufügen" and "Entfernen" save the template at once (PATCH) and then preview the change for the rooms it was
// already applied to: nothing reaches the draft before the user presses "Übernehmen".
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const M = root.Matrix;
  const T = root.Templates;
  const P = root.PanelView;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox, setEnabled } = P;
  const intro = () => t("Define once, apply to many rooms. Functions that you add or remove also apply to rooms where the template is already applied. Deviations remain.");
  const needName = () => t("Please type in a name.");
  const needFunction = () => t("Please choose a function kind and type in a name.");
  const suggestionNote = () => t("The objects are only suggested and cannot be changed here. “Adopt” puts exactly the suggestion of the preview into the draft.");
  const deleteText = () => t("The functions that were already created remain as functions of their own (manual). Deleting the template cannot be undone.");
  const saveNote = () => t("The template is saved at once; this is not part of the draft and cannot be reversed with “Undo”.");
  const laterNote = () => t("The rooms stay unchanged. A later preview for these rooms shows the difference.");
  const IDLE = { kind: "idle" };

  const say = (text) => { if (text && typeof App !== "undefined") App.announce(text); };
  const field = (id, label, control) => el("div", { class: "matrix-field tpl-field" }, el("label", { for: id, text: label }), control);
  const withId = (node, id) => { node.id = id; return node; };
  const failedList = (message) => ({ state: "error", message, templates: [] });

  function selectedTemplate(ctx) {
    const { model, selectedId } = ctx.state;
    if (!model || model.state !== "ready") return null;
    return model.templates.find((item) => item.id === selectedId) || null;
  }

  // Focus goes where the user continues: set before a redraw, taken by the first draw that finds the element.
  function applyFocus(ctx, column) {
    const selector = ctx.state.focusAfter;
    const target = selector ? column.querySelector(selector) : null; // only this column was redrawn: another column may still hold the old element
    if (!target) return;
    ctx.state.focusAfter = "";
    target.focus();
  }

  // --- left column: the templates and "Neue Vorlage" ---

  function listItem(item, selectedId) {
    const link = el("a", { href: `#templates/${encodeURIComponent(item.id)}`, "aria-current": item.id === selectedId ? "page" : null },
      el("strong", { text: item.name }), el("span", { class: "tpl-meta", text: `${item.functionText} · ${item.applicationText}` }));
    return el("li", {}, link);
  }

  function createForm(ctx, edit) {
    const input = el("input", { type: "text", id: "tpl-create-name", maxlength: String(T.NAME_MAX), autocomplete: "off" });
    input.value = edit.value || "";
    const cancel = actionButton(t("Cancel"), () => setEdit(ctx, IDLE, "#tpl-new"));
    const form = el("form", { class: "tpl-form", "aria-label": t("New room template") }, field("tpl-create-name", t("Name of the template"), input),
      edit.error ? stateBox("error", edit.error) : null,
      el("div", { class: "tpl-form-actions" }, el("button", { type: "submit", class: "button button-primary", text: t("Create") }), cancel));
    form.addEventListener("submit", (event) => { event.preventDefault(); submitCreate(ctx, input.value); });
    return form;
  }

  function createArea(ctx) {
    const edit = ctx.state.edit;
    if (edit.kind === "create") return createForm(ctx, edit);
    return withId(actionButton(t("New template"), () => setEdit(ctx, { kind: "create", value: "" }, "#tpl-create-name")), "tpl-new");
  }

  function drawList(ctx) {
    const { model, selectedId } = ctx.state;
    const items = model && model.state === "ready" ? model.templates.map((item) => listItem(item, selectedId)) : [];
    const empty = model && model.state === "empty" ? el("p", { class: "hint", role: "status", text: model.message }) : null;
    const title = el("h2", { id: "tpl-list-title", tabindex: "-1", text: t("Room templates") });
    // replaceChildren(null) would add the text "null": only real nodes go in
    ctx.chrome.list.replaceChildren(...[title, items.length ? el("ul", { class: "template-list" }, ...items) : null, empty, createArea(ctx)].filter(Boolean));
    applyFocus(ctx, ctx.chrome.list);
  }

  function setEdit(ctx, edit, focus = "") {
    ctx.state.edit = edit;
    ctx.state.focusAfter = focus;
    drawList(ctx);
    drawMain(ctx);
    ctx.state.focusAfter = "";
  }

  // --- middle column: the selected template ---

  const mainTitle = (text) => el("h1", { id: "tpl-main-title", tabindex: "-1", text });

  function removeButton(ctx, row) {
    const button = el("button", { type: "button", class: "button", "aria-label": t("Remove function “{name}”", { name: row.name }), "data-function": row.id }, t("Remove"));
    button.addEventListener("click", () => setEdit(ctx, { kind: "remove", id: row.id, name: row.name }, "#tpl-remove-no"));
    return button;
  }

  function tableRow(ctx, row) {
    return el("tr", {}, el("th", { scope: "row", text: row.name }), el("td", { text: row.kind }), el("td", { text: row.objects || "–" }), el("td", { text: row.trade }), el("td", { text: row.dpts }),
      el("td", {}, removeButton(ctx, row)));
  }

  function functionTable(ctx, template) {
    const rows = T.functionRows(template, ctx.state.catalog);
    if (!rows.length) return el("p", { class: "hint", text: t("This template has no function yet.") });
    const head = el("tr", {}, ...[t("Function"), t("Function kind"), t("Included objects"), t("Trade"), t("Data types")].map((text) => el("th", { scope: "col", text })),
      el("th", { scope: "col" }, el("span", { class: "visually-hidden", text: t("Action") })));
    const table = el("table", { class: "tpl-table" }, el("caption", { class: "visually-hidden", text: t("Functions of the template {name}", { name: template.name }) }),
      el("thead", {}, head), el("tbody", {}, ...rows.map((row) => tableRow(ctx, row))));
    return el("div", { class: "tpl-table-wrap", role: "region", tabindex: "0", "aria-label": t("Functions of the template") }, table);
  }

  // A confirmation step in words (not by colour): the question, the consequence, "Ja, …" and "Abbrechen" (the cancel button gets the focus).
  function confirmBox(config) {
    return el("div", { class: "tpl-confirm", role: "group", "aria-labelledby": `${config.id}-question` },
      el("p", { id: `${config.id}-question` }, el("strong", { text: t("Please confirm: ") }), config.question), config.detail ? el("p", { text: config.detail }) : null,
      config.error ? stateBox("error", config.error) : null,
      el("div", { class: "tpl-form-actions" }, actionButton(config.yes, config.onYes, "button button-primary"), withId(actionButton(t("Cancel"), config.onNo), `${config.id}-no`)));
  }

  function removeConfirm(ctx, template, edit) {
    const applied = template.rooms.length ? t("In rooms where it is already applied, it is removed only after a preview with “Adopt”. Functions with a deviation remain there.") : "";
    const detail = [saveNote(), applied].filter(Boolean).join(" ");
    const back = `[data-function="${root.CSS.escape(edit.id)}"]`;
    return confirmBox({ id: "tpl-remove", question: t("Remove the function “{name}” from the template?", { name: edit.name }), detail, error: edit.error, yes: t("Yes, remove"),
      onYes: () => runUpdate(ctx, { removeId: edit.id }, edit, t("Function removed.")), onNo: () => setEdit(ctx, IDLE, back) });
  }

  function addForm(ctx) {
    const catalog = ctx.state.catalog;
    const kinds = catalog ? catalog.kinds : [];
    if (!kinds.length) return el("p", { class: "hint", text: t("Functions cannot be added right now: {reason}", { reason: catalog ? catalog.message : t("Function kinds not loaded.") }) });
    const select = el("select", { id: "tpl-add-kind" }, ...kinds.map((kind) => el("option", { value: kind.id, text: kind.name })));
    const name = el("input", { type: "text", id: "tpl-add-name", maxlength: String(T.FUNCTION_NAME_MAX), autocomplete: "off" });
    const trade = el("select", { id: "tpl-add-trade" }, el("option", { value: "", text: t("Default trade of the function kind") }), ...catalog.trades.map((item) => el("option", { value: String(item.id), text: `${item.id} · ${item.name}` })));
    const edit = ctx.state.edit;
    const form = el("form", { class: "tpl-form", "aria-labelledby": "tpl-add-title" }, el("h3", { id: "tpl-add-title", text: t("Add function") }),
      el("p", { class: "hint", text: saveNote() }), field("tpl-add-kind", t("Function kind"), select), field("tpl-add-trade", t("Trade"), trade), field("tpl-add-name", t("Name of the function"), name),
      edit.kind === "add" && edit.error ? stateBox("error", edit.error) : null,
      el("button", { type: "submit", class: "button button-primary", text: t("Add") }));
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      runUpdate(ctx, { add: { template_id: select.value, name: name.value, ...(trade.value === "" ? {} : { trade: Number(trade.value) }) } }, { kind: "add", invalid: needFunction() }, t("Function added."));
    });
    return form;
  }

  function renameForm(ctx, template, edit) {
    const input = el("input", { type: "text", id: "tpl-rename-name", maxlength: String(T.NAME_MAX), autocomplete: "off" });
    input.value = edit.value;
    const cancel = actionButton(t("Cancel"), () => setEdit(ctx, IDLE, "#tpl-rename"));
    const form = el("form", { class: "tpl-form", "aria-label": t("Rename template") }, field("tpl-rename-name", t("New name"), input), edit.error ? stateBox("error", edit.error) : null,
      el("div", { class: "tpl-form-actions" }, el("button", { type: "submit", class: "button button-primary", text: t("Rename") }), cancel));
    form.addEventListener("submit", (event) => { event.preventDefault(); runUpdate(ctx, { name: input.value }, { ...edit, value: input.value }, t("Template renamed.")); });
    return form;
  }

  function actionsArea(ctx, template) {
    const edit = ctx.state.edit;
    if (edit.kind === "rename") return renameForm(ctx, template, edit);
    if (edit.kind === "delete") {
      return confirmBox({ id: "tpl-delete", question: t("Delete the template “{name}”?", { name: template.name }), detail: deleteText(), error: edit.error, yes: t("Yes, delete template"),
        onYes: () => deleteTemplate(ctx, template, edit), onNo: () => setEdit(ctx, IDLE, "#tpl-delete") });
    }
    return el("div", { class: "tpl-actions" },
      withId(actionButton(t("Rename template"), () => setEdit(ctx, { kind: "rename", value: template.name, invalid: needName() }, "#tpl-rename-name")), "tpl-rename"),
      withId(actionButton(t("Delete template"), () => setEdit(ctx, { kind: "delete" }, "#tpl-delete-no")), "tpl-delete"));
  }

  function propagatePanel(ctx) {
    const flow = ctx.state.propagate;
    if (flow.kind === "idle") return null;
    const close = actionButton(flow.kind === "ready" ? t("Later") : t("Close"), () => dismissPropagation(ctx));
    const nodes = flowNodes(ctx, "propagate", { commit: () => t("Adopt") });
    return el("section", { class: "tpl-propagate", "aria-labelledby": "tpl-prop-title" }, el("h3", { id: "tpl-prop-title", text: t("Change for rooms where it is already applied") }),
      el("p", { text: t("The template is saved. The following is suggested for the rooms where it was already applied. Only “Adopt” puts it into the draft.") }),
      ...nodes, flow.kind === "ready" ? el("p", { class: "hint", text: laterNote() }) : null, flow.kind === "loading" ? null : close);
  }

  function mainNodes(ctx, template) {
    const { model, edit } = ctx.state;
    if (!model) return [mainTitle(t("Template")), kit.loadingState(t("The room templates are loading …"))];
    if (model.state === "error") return [mainTitle(t("Template")), stateBox("error", model.message, () => loadAll(ctx))];
    if (model.state === "empty") return [mainTitle(t("Template")), el("p", { text: t("Create the first room template with “New template”.") }), el("p", { class: "hint", text: intro() })];
    if (!template) return [mainTitle(t("Template")), stateBox("info", t("This room template does not exist (any more). Choose another one on the left."))];
    return [mainTitle(t("Template: {name}", { name: template.name })), el("p", { text: intro() }),
      el("p", { class: "tpl-meta", text: `${template.functionText} · ${template.applicationText} · ${t("Version {version}", { version: template.version })}` }), functionTable(ctx, template),
      edit.kind === "remove" ? removeConfirm(ctx, template, edit) : null, addForm(ctx), actionsArea(ctx, template), propagatePanel(ctx)];
  }

  function drawMain(ctx) {
    ctx.chrome.main.replaceChildren(...mainNodes(ctx, selectedTemplate(ctx)).filter(Boolean));
    applyFocus(ctx, ctx.chrome.main);
  }

  // --- the two preview panels (right column and "Änderung für schon angewandte Räume") ---

  function readyNodes(ctx, key, config, flow) {
    const commit = actionButton(config.commit(flow.summary), () => commitFlow(ctx, key), "button button-primary");
    setEnabled(commit, T.canApply(flow.summary));
    return [P.previewBlock(flow.summary), el("div", { class: "tpl-form-actions" }, commit)];
  }

  // The error box of a preview or commit. A hint (the over-limit 422) sits inside the alert, so it is announced with the server text.
  function errorBox(flow) {
    const box = stateBox("error", flow.message, flow.retry);
    if (flow.hint) box.querySelector("p").after(el("div", { class: "state-hint", text: flow.hint }));
    return box;
  }

  function flowNodes(ctx, key, config) {
    const flow = ctx.state[key];
    if (flow.kind === "loading") return [kit.loadingState(t("Preview is loading..."))];
    if (flow.kind === "error") return [errorBox(flow)];
    if (flow.kind === "done") return [stateBox("ok", flow.text)];
    return flow.kind === "ready" ? readyNodes(ctx, key, config, flow) : [];
  }

  const applyLabel = (summary) => tPlural("Apply to {count} room", "Apply to {count} rooms", summary.rooms.length);

  function drawApplyFlow(ctx) {
    if (ctx.panel) ctx.panel.flowHost.replaceChildren(...flowNodes(ctx, "apply", { commit: applyLabel }));
  }

  function flowAnnouncement(flow) {
    if (flow.kind === "ready") return t("Preview ready: {counts}", { counts: flow.summary.countsText });
    return flow.kind === "done" ? flow.text : "";
  }

  function setFlow(ctx, key, flow) {
    ctx.state[key] = flow;
    if (key === "apply") drawApplyFlow(ctx);
    else drawMain(ctx);
    say(flowAnnouncement(flow));
  }

  function summaryOptions(ctx) {
    const template = selectedTemplate(ctx);
    return { roomLabels: T.roomLabels(ctx.state.rooms), deviations: T.deviationCounts(template), roleLabel: T.templateRoleFinder(template, ctx.state.catalog) };
  }

  function previewFlow(ctx, answer, rooms, retry) {
    if (!answer.ok) {
      const notice = T.failureNotice(answer, t("The preview could not be loaded."));
      return { kind: "error", message: notice.text, hint: notice.hint, retry };
    }
    const summary = T.previewSummary(answer.data, summaryOptions(ctx));
    return summary.state === "ready" ? { kind: "ready", rooms, summary } : { kind: "error", message: summary.message, retry };
  }

  async function runPreview(ctx, key, rooms) {
    const template = selectedTemplate(ctx);
    if (!template) return;
    const token = ctx.flows[key].start();
    setFlow(ctx, key, { kind: "loading", rooms });
    const answer = await kit.api("room-templates.preview", { params: { template_id: template.id }, body: T.previewBody(rooms) });
    if (!ctx.flows[key].isCurrent(token) || !ctx.context.isCurrent()) return;
    setFlow(ctx, key, previewFlow(ctx, answer, rooms, () => runPreview(ctx, key, rooms)));
  }

  async function committed(ctx, key, flow, shown) {
    const text = T.commitText(flow.summary);
    kit.toast(text, "ok");
    if (shown) setFlow(ctx, key, { kind: "done", text: t("{text}. The change is in the draft.", { text }) });
    await reloadAfter(ctx);
  }

  // Sends exactly the previewed rooms, objects and token (T.applyBody). A 409 or 422 drops the preview: "Erneut laden" previews again.
  async function commitFlow(ctx, key) {
    const template = selectedTemplate(ctx);
    const flow = ctx.state[key];
    const body = template && flow.kind === "ready" ? T.applyBody(template.id, flow.rooms, flow.summary) : null;
    if (!body || ctx.state.busy) return;
    ctx.state.busy = true;
    const token = ctx.flows[key].start();
    const answer = await kit.api("draft.room-templates.add", { body });
    ctx.state.busy = false;
    if (!ctx.context.isCurrent()) return;
    const shown = ctx.flows[key].isCurrent(token); // the user may have moved on while the commit was running
    if (answer.ok) return committed(ctx, key, flow, shown);
    const notice = T.failureNotice(answer, t("The room template could not be adopted."));
    if (shown) setFlow(ctx, key, { kind: "error", message: notice.text, hint: notice.hint, retry: () => runPreview(ctx, key, flow.rooms) });
    if (notice.reload) await reloadAfter(ctx);
  }

  function dismissPropagation(ctx) {
    ctx.flows.propagate.cancel();
    ctx.state.propagate = IDLE;
    ctx.state.focusAfter = "#tpl-main-title";
    drawMain(ctx);
  }

  // --- right column: rooms ---

  // Estimate of the functions still to be created in the chosen rooms (pairs that exist count 0). Only above the maximum the
  // preview is blocked here; below it the server counts the planned entries (adds and removals) and decides.
  function limitInfo(ctx) {
    const rooms = [...ctx.state.selected];
    return T.selectionLimit(rooms.length, T.pendingPairs(selectedTemplate(ctx), rooms), T.MAX_PLANS);
  }

  const previewAllowed = (ctx) => Boolean(selectedTemplate(ctx)) && limitInfo(ctx).allowed;

  // The limit text says why "Vorschau" is not available; it is an alert only when the limit is exceeded.
  function syncApplyControls(ctx) {
    const { limit, preview } = ctx.panel;
    const info = limitInfo(ctx);
    limit.textContent = info.text;
    if (info.over) limit.setAttribute("role", "alert");
    else limit.removeAttribute("role");
    setEnabled(preview, previewAllowed(ctx));
  }

  // A changed selection makes the preview obsolete: it is dropped, a pending answer is cancelled.
  function onSelection(ctx) {
    ctx.flows.apply.cancel();
    ctx.state.apply = IDLE;
    syncApplyControls(ctx);
    drawApplyFlow(ctx);
  }

  function startApplyPreview(ctx) {
    if (previewAllowed(ctx)) runPreview(ctx, "apply", [...ctx.state.selected]);
  }

  function applyControls(ctx, template) {
    const choices = (filter) => T.roomChoices(ctx.state.rooms, selectedTemplate(ctx), filter);
    const checklist = P.roomChecklist({ id: "tpl-rooms", legend: t("Rooms"), choices, selected: ctx.state.selected, onChange: () => onSelection(ctx) });
    const limit = el("p", { class: "tpl-limit" });
    const preview = actionButton(t("Preview"), () => startApplyPreview(ctx), "button button-primary");
    ctx.panel = { templateId: template.id, version: template.version, limit, preview, flowHost: el("div", { class: "tpl-flow" }) };
    ctx.checklist = checklist;
    syncApplyControls(ctx);
    drawApplyFlow(ctx);
    return [el("p", { class: "hint", text: suggestionNote() }), checklist.node, limit, el("div", { class: "tpl-form-actions" }, preview), ctx.panel.flowHost];
  }

  function applyNodes(ctx, template) {
    const { model, rooms, roomsError } = ctx.state;
    if (!model) return [];
    if (!template) return [el("p", { class: "hint", text: t("First create or choose a template.") })];
    if (roomsError) return [stateBox("error", t("Room list not available: {error}", { error: roomsError }), () => reloadRooms(ctx))];
    return rooms.length ? applyControls(ctx, template) : [el("p", { text: t("The project has no rooms yet.") })];
  }

  function drawApply(ctx) {
    ctx.panel = null;
    ctx.checklist = null;
    ctx.chrome.apply.replaceChildren(el("h2", { id: "tpl-apply-title", tabindex: "-1", text: t("Apply to rooms") }), ...applyNodes(ctx, selectedTemplate(ctx)));
  }

  // After a reload the room list stays as the user left it (filter text, scroll): only the hints and the limit are updated.
  function refreshApply(ctx) {
    const template = selectedTemplate(ctx);
    if (!ctx.panel || !template || ctx.panel.templateId !== template.id) return drawApply(ctx);
    if (ctx.panel.version !== template.version) { // the template changed since the preview: it no longer describes it
      ctx.flows.apply.cancel();
      ctx.state.apply = IDLE;
      ctx.panel.version = template.version;
      drawApplyFlow(ctx);
    }
    ctx.checklist.redraw();
    syncApplyControls(ctx);
  }

  // --- loading ---

  function readRooms(state, answer) {
    state.rooms = answer.ok ? T.roomOptions(answer.data && answer.data.tree) : [];
    state.roomsError = answer.ok ? "" : answer.error.message;
  }

  async function loadAll(ctx) {
    const token = ctx.loads.start();
    const { state } = ctx;
    state.model = null;
    drawAll(ctx);
    const [list, catalog, project] = await Promise.all([kit.api("room-templates.list"), kit.api("functions.catalog"), kit.api("project.get")]);
    if (!ctx.loads.isCurrent(token) || !ctx.context.isCurrent()) return;
    state.model = list.ok ? T.templatesModel(list.data) : failedList(list.error.message);
    state.catalog = catalog.ok ? T.catalogModel(catalog.data) : { state: "error", message: catalog.error.message, kinds: [], trades: [], units: [] };
    readRooms(state, project);
    if (!state.selectedId && state.model.state === "ready") state.selectedId = state.model.templates[0].id;
    drawAll(ctx);
  }

  async function reloadTemplates(ctx) {
    const token = ctx.loads.start();
    const answer = await kit.api("room-templates.list");
    if (!ctx.loads.isCurrent(token) || !ctx.context.isCurrent()) return;
    ctx.state.model = answer.ok ? T.templatesModel(answer.data) : failedList(answer.error.message);
    drawList(ctx);
    drawMain(ctx);
    refreshApply(ctx);
  }

  async function reloadRooms(ctx) {
    const token = ctx.roomLoads.start();
    const answer = await kit.api("project.get");
    if (!ctx.roomLoads.isCurrent(token) || !ctx.context.isCurrent()) return;
    readRooms(ctx.state, answer);
    drawApply(ctx);
  }

  function drawAll(ctx) {
    drawList(ctx);
    drawMain(ctx);
    drawApply(ctx);
  }

  // The draft changed (own commit, stale token): bar and list read it again, once. The draftchange of the bar refresh is ours.
  async function reloadAfter(ctx) {
    ctx.state.ownChange = true;
    try { await Promise.all([kit.refreshChangeBar(), reloadTemplates(ctx)]); } finally { ctx.state.ownChange = false; }
  }

  // Undo in the change bar or another tab: the previews are obsolete, the list is read again.
  function externalChange(ctx) {
    for (const key of ["apply", "propagate"]) { ctx.flows[key].cancel(); ctx.state[key] = IDLE; }
    drawApplyFlow(ctx);
    reloadTemplates(ctx);
  }

  // --- create, update, delete ---

  // One mutation at a time. null when the answer is late (another action or view meanwhile): the caller does nothing then.
  // `call` is a function that makes the kit.api call, so every endpoint name stays a literal at its call site (the contract scan reads them).
  async function act(ctx, call) {
    const token = ctx.edits.start();
    ctx.state.busy = true;
    const answer = await call();
    ctx.state.busy = false;
    return ctx.edits.isCurrent(token) && ctx.context.isCurrent() ? answer : null;
  }

  // Opens a template without a reload of the page: the address changes, the data is read again.
  function openTemplate(ctx, id) {
    history.pushState(null, "", `#templates/${encodeURIComponent(id)}`);
    for (const key of ["apply", "propagate"]) { ctx.flows[key].cancel(); ctx.state[key] = IDLE; }
    ctx.state.selectedId = id;
    ctx.state.selected.clear();
    ctx.state.edit = IDLE;
    return loadAll(ctx);
  }

  async function submitCreate(ctx, value) {
    const body = T.createBody(value);
    if (!body) return setEdit(ctx, { kind: "create", value, error: needName() }, "#tpl-create-name");
    if (ctx.state.busy) return;
    const answer = await act(ctx, () => kit.api("room-templates.create", { body }));
    if (!answer) return;
    if (!answer.ok) return setEdit(ctx, { kind: "create", value, error: T.failureNotice(answer, t("The template could not be created.")).text });
    kit.toast(t("Room template “{name}” created.", { name: body.name }), "ok");
    await openTemplate(ctx, answer.data.template.id);
    const title = ctx.chrome.main.querySelector("#tpl-main-title"); // the form that had the focus is gone: continue at the new template
    if (title && ctx.context.isCurrent()) title.focus();
  }

  async function failUpdate(ctx, answer, edit) {
    const notice = T.failureNotice(answer, t("The template could not be saved."));
    setEdit(ctx, { ...edit, error: notice.text });
    if (notice.reload) await reloadTemplates(ctx); // the version is stale: the next try uses the current one
  }

  // Saves the template (rename, add or remove a function). A change of the functions of a template that was applied before is
  // previewed for those rooms right away.
  async function runUpdate(ctx, change, edit, doneText) {
    const template = selectedTemplate(ctx);
    const body = T.updateBody(template, change);
    if (!body) return setEdit(ctx, { ...edit, error: edit.invalid || t("This change is not possible. Please reload the page.") });
    if (ctx.state.busy) return;
    const answer = await act(ctx, () => kit.api("room-templates.update", { params: { template_id: template.id }, body }));
    if (!answer) return;
    if (!answer.ok) return failUpdate(ctx, answer, edit);
    kit.toast(doneText, "ok");
    ctx.state.edit = IDLE;
    ctx.state.focusAfter = edit.kind === "add" ? "#tpl-add-name" : "#tpl-main-title";
    await reloadTemplates(ctx);
    if ((change.add || change.removeId) && answer.data.rooms.length) await runPreview(ctx, "propagate", answer.data.rooms);
  }

  async function deleteTemplate(ctx, template, edit) {
    if (ctx.state.busy) return;
    const answer = await act(ctx, () => kit.api("room-templates.delete", { params: { template_id: template.id }, body: { version: template.version } }));
    if (!answer) return;
    if (!answer.ok) {
      const notice = T.failureNotice(answer, t("The template could not be deleted."));
      setEdit(ctx, { ...edit, error: notice.text });
      if (notice.reload) await reloadTemplates(ctx);
      return;
    }
    kit.toast(answer.data.messages[0] || t("Room template “{name}” deleted.", { name: template.name }), "ok");
    history.replaceState(null, "", "#templates");
    ctx.state.selectedId = "";
    ctx.state.selected.clear();
    ctx.state.edit = IDLE;
    await loadAll(ctx);
    const title = ctx.chrome.list.querySelector("#tpl-list-title"); // the focused button is gone: continue at the list
    if (title && ctx.context.isCurrent()) title.focus();
  }

  // --- start ---

  function buildChrome() {
    const list = el("section", { class: "templates-list", "aria-labelledby": "tpl-list-title" });
    const main = el("section", { class: "templates-main", "aria-labelledby": "tpl-main-title" });
    const apply = el("section", { class: "templates-apply", "aria-labelledby": "tpl-apply-title" });
    return { list, main, apply };
  }

  function createContext(context, selectedId) {
    const state = { model: null, catalog: null, rooms: [], roomsError: "", selectedId, selected: new Set(), edit: IDLE, apply: IDLE, propagate: IDLE,
      busy: false, ownChange: false, lastCount: undefined, focusAfter: "" };
    return { context, state, loads: M.createSequence(), roomLoads: M.createSequence(), edits: M.createSequence(),
      flows: { apply: M.createSequence(), propagate: M.createSequence() }, chrome: buildChrome(), panel: null, checklist: null };
  }

  async function render(arg, context) {
    const ctx = createContext(context, typeof arg === "string" ? arg.trim() : "");
    P.watchDraft(ctx, () => externalChange(ctx));
    kit.renderWorkspace({ sidebar: ctx.chrome.list, main: ctx.chrome.main, aside: ctx.chrome.apply, sidebarLabel: t("Room templates"), asideLabel: t("Apply to rooms") });
    await loadAll(ctx);
  }

  root.TemplatesView = { render };
  if (typeof Views !== "undefined") Views.register("templates", render);
}
