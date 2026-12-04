"use strict";

// DOM part of the building view (#building): the tree of buildings, floors, rooms and so on with add, rename and remove. Every change is saved
// in the project file at once (it is no plan of the change bar and nothing reaches a device). The server judges the rules; an empty-space
// check and the name check run here first so that an obvious mistake needs no call. The pure part is building.js.
// State lives in one object `s`; the open form is `s.edit` ({kind, id}) and sits right below its row.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const B = root.Building;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox } = root.PanelView;
  const TOP = "__top";
  const intro = () => t("Create buildings, floors, rooms and control cabinets. The changes apply to the project at once, not on the bus. You assign devices in the Rooms view. To move a room or a floor, drag it by the handle into the new area. With the keyboard, the handle opens a selection.");
  const cancelLabel = () => t("Cancel");

  // --- forms ---

  function openForm(s, kind, id) {
    s.edit = { kind, id };
    draw(s);
    const form = s.parts.list.querySelector(".bd-form");
    const first = form && form.querySelector("input, select, button");
    if (first) first.focus();
  }

  function closeForm(s, restore) {
    s.edit = null;
    draw(s);
    const button = restore ? s.parts.list.querySelector(`[data-row="${restore.id}"][data-action="${restore.kind}"]`) : null;
    if (button) button.focus();
  }

  function addForm(s, row, choices) {
    const name = el("input", { id: "bd-name", type: "text", maxlength: String(B.NAME_MAX), autocomplete: "off" });
    const kind = choices.length > 1 ? el("select", { id: "bd-type" }, ...choices.map((choice) => el("option", { value: choice.type, text: choice.label }))) : null;
    const reason = el("p", { class: "hint", role: "status" });
    const submit = async () => {
      const type = kind ? kind.value : choices[0].type;
      const problem = B.createProblem(name.value, type);
      reason.textContent = problem;
      if (!problem) await run(s, () => kit.api("spaces.create", { body: B.createBody(row.id === TOP ? null : row.id, name.value, type) }), t("The entry was created."));
    };
    const form = el("form", { class: "bd-form", "aria-label": t("Create under {name}", { name: row.name }) }, kind ? el("label", { for: "bd-type", text: t("Type") }) : el("p", { text: t("Type: {label}", { label: choices[0].label }) }), kind,
      el("label", { for: "bd-name", text: t("Name") }), name, reason, actionButton(t("Create"), submit, "button button-primary"), actionButton(cancelLabel(), () => closeForm(s, { id: row.id, kind: "add" })));
    form.addEventListener("submit", (event) => { event.preventDefault(); submit(); });
    return form;
  }

  function renameForm(s, row) {
    const name = el("input", { id: "bd-name", type: "text", maxlength: String(B.NAME_MAX), autocomplete: "off", value: row.name });
    const reason = el("p", { class: "hint", role: "status" });
    const submit = async () => {
      const problem = B.renameProblem(name.value, row.name);
      reason.textContent = problem;
      if (!problem) await run(s, () => kit.api("spaces.rename", { params: { space_id: row.id }, body: B.renameBody(name.value) }), t("The entry was renamed."));
    };
    const form = el("form", { class: "bd-form", "aria-label": t("Rename {name}", { name: row.name }) }, el("label", { for: "bd-name", text: t("New name") }), name, reason,
      actionButton(t("Rename"), submit, "button button-primary"), actionButton(cancelLabel(), () => closeForm(s, { id: row.id, kind: "rename" })));
    form.addEventListener("submit", (event) => { event.preventDefault(); submit(); });
    return form;
  }

  // Move a room, floor or area with its devices and inner spaces (spaces.rename with parent_id). A select, so the keyboard moves too.
  function moveForm(s, row) {
    const targets = B.moveTargets(s.model.rows, row);
    const cancel = actionButton(cancelLabel(), () => closeForm(s, { id: row.id, kind: "move" }));
    if (!targets.length) return el("div", { class: "bd-form" }, el("p", { class: "hint", role: "status", text: t("There is no other suitable place for {type} “{name}”.", { type: row.typeLabel, name: row.name }) }), cancel);
    const target = el("select", { id: "bd-target" }, ...targets.map((choice) => el("option", { value: choice.id, text: choice.label })));
    const submit = () => run(s, () => kit.api("spaces.rename", { params: { space_id: row.id }, body: B.moveBody(target.value) }), t("The entry was moved."));
    const form = el("form", { class: "bd-form", "aria-label": t("Move {name}", { name: row.name }) }, el("label", { for: "bd-target", text: t("Move to") }), target,
      el("p", { class: "hint", text: t("Devices and sub-areas move along. Nothing changes on the bus.") }), actionButton(t("Move"), submit, "button button-primary"), cancel);
    form.addEventListener("submit", (event) => { event.preventDefault(); submit(); });
    return form;
  }

  function removeForm(s, row) {
    const blocker = B.removeBlocker(row);
    const cancel = actionButton(cancelLabel(), () => closeForm(s, { id: row.id, kind: "remove" }));
    const yes = blocker ? null : actionButton(t("Yes, remove"), () => run(s, () => kit.api("spaces.delete", { params: { space_id: row.id } }), t("The entry was removed.")), "button button-primary");
    return el("fieldset", { class: "matrix-reservation bd-form", role: "alert" }, el("legend", { text: t("Remove “{name}”?", { name: row.name }) }),
      el("p", { text: blocker || t("{type} “{name}” is removed from the project at once. Nothing changes on the bus.", { type: row.typeLabel, name: row.name }) }), yes, cancel);
  }

  // --- the tree ---

  // An icon only: the label is the tooltip and the accessible name.
  function iconButton(name, label, onClick) {
    const button = el("button", { type: "button", class: "icon-button", title: label, "aria-label": label }, kit.icon(name));
    button.addEventListener("click", onClick);
    return button;
  }

  function rowButton(s, row, action, label, iconName) {
    const button = iconButton(iconName, `${label}: ${row.name}`, () => openForm(s, action, row.id));
    button.dataset.row = row.id;
    button.dataset.action = action;
    return button;
  }

  // Drag and drop: a room, floor or area is dragged by its grip onto the place it shall go. A drop anywhere inside an open space lands
  // in the nearest space that takes it (B.dropTargetFor); that space and everything in it is marked while dragging. The grip is also a
  // button: Enter or a click opens the select "Move to", the way without dragging (WCAG 2.2, 2.5.7). The server checks again.
  function clearDrop(s) {
    for (const node of s.parts.list.querySelectorAll(".bd-drop, .bd-drop-area, .bd-dragging")) node.classList.remove("bd-drop", "bd-drop-area", "bd-dragging");
  }

  function markArea(s, targetId) {
    clearDrop(s);
    const area = new Set(B.areaOf(s.model.rows, targetId));
    for (const card of s.parts.list.querySelectorAll(".bd-card[data-row-id]")) {
      if (card.dataset.rowId === targetId) card.classList.add("bd-drop");
      else if (area.has(card.dataset.rowId)) card.classList.add("bd-drop-area");
    }
  }

  function grip(s, row) {
    const button = el("button", { type: "button", class: "bd-grip", title: t("Drag to move, or click"), "aria-label": t("Move: {name}", { name: row.name }) },
      kit.icon("grip"));
    button.dataset.row = row.id;
    button.dataset.action = "move";
    button.addEventListener("click", () => openForm(s, "move", row.id));
    return button;
  }

  function dragSource(s, row, card) {
    card.setAttribute("draggable", "true");
    card.addEventListener("dragstart", (event) => {
      s.dragging = row.id;
      event.dataTransfer.setData("text/plain", row.id);
      event.dataTransfer.effectAllowed = "move";
      card.classList.add("bd-dragging");
    });
    card.addEventListener("dragend", () => { s.dragging = null; s.marked = null; clearDrop(s); });
  }

  function dropTarget(s, row, card) {
    const target = () => (s.dragging ? B.dropTargetFor(s.model.rows, s.dragging, row.id) : null);
    card.addEventListener("dragover", (event) => {
      const id = target();
      if (!id) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
      if (s.marked !== id) { s.marked = id; markArea(s, id); }
    });
    card.addEventListener("drop", (event) => {
      const id = target();
      if (!id) return;
      event.preventDefault();
      const source = s.model.rows.find((item) => item.id === s.dragging);
      const place = s.model.rows.find((item) => item.id === id);
      s.dragging = null;
      s.marked = null;
      clearDrop(s);
      run(s, () => kit.api("spaces.rename", { params: { space_id: source.id }, body: B.moveBody(id) }), t("“{source}” moved to “{place}”.", { source: source.name, place: place.name }));
    });
  }

  function rowNode(s, row) {
    const count = row.deviceIds.length ? ` · ${tPlural("{count} device", "{count} devices", row.deviceIds.length)}` : "";
    const actions = row.editable ? [row.childTypes.length ? rowButton(s, row, "add", t("Create …"), "plus-circle") : null, rowButton(s, row, "rename", t("Rename"), "edit"),
      rowButton(s, row, "remove", t("Remove"), "trash-2")]
      : [el("span", { class: "hint", text: t("No ID, cannot be changed") })];
    const forms = { add: () => addForm(s, row, row.childTypes), rename: () => renameForm(s, row), move: () => moveForm(s, row), remove: () => removeForm(s, row) };
    const form = s.edit && s.edit.id === row.id && forms[s.edit.kind] ? forms[s.edit.kind]() : null;
    const movable = row.editable && row.depth > 0;
    const card = el("div", { class: "card bd-card", "data-row-id": row.id || "" },
      el("span", { class: "bd-name" }, movable ? grip(s, row) : el("span", { class: "bd-grip-space", "aria-hidden": "true" }), el("strong", { text: row.name }), " ",
        el("span", { class: "badge", text: row.typeLabel }), el("span", { class: "hint", text: count })), el("span", { class: "bd-actions" }, ...actions.filter(Boolean)));
    if (movable) dragSource(s, row, card);
    dropTarget(s, row, card); // every row, also one that cannot take the space itself: the drop lands in the nearest one above
    return el("li", { class: "bd-row", style: `margin-inline-start: ${row.depth * 24}px` }, card, form);
  }

  // The button and, to its right, the number of entries; the open form sits below.
  function topNode(s, topTypes, rows) {
    const count = rows.length ? el("p", { class: "hint bd-count", role: "status", text: B.summary(rows) }) : null;
    if (!topTypes.length) return count;
    const open = s.edit && s.edit.id === TOP;
    const row = { id: TOP, name: t("top level") };
    const trigger = el("button", { type: "button", class: "button" }, kit.icon("home"), t("Create building …"));
    trigger.addEventListener("click", () => openForm(s, "add", TOP));
    trigger.dataset.row = TOP;
    trigger.dataset.action = "add";
    return el("div", { class: "bd-top" }, el("div", { class: "bd-top-bar" }, trigger, count), open ? addForm(s, row, topTypes) : null);
  }

  function draw(s) {
    const model = s.model;
    if (!model) return;
    const body = model.state === "error" ? stateBox("error", model.message, () => load(s.context))
      : [model.state === "empty" ? el("p", { class: "hint", role: "status", text: model.message }) : null, el("ul", { class: "bd-tree" }, ...model.rows.map((row) => rowNode(s, row)))];
    s.parts.list.replaceChildren(...[topNode(s, model.topTypes, model.rows), ...[body].flat()].filter(Boolean));
  }

  async function run(s, call, doneText) {
    const answer = await call();
    if (!s.context.isCurrent()) return;
    if (!answer.ok) return kit.toast(B.failureText(answer), "error");
    kit.toast(doneText, "ok");
    s.edit = null;
    await kit.refreshChangeBar();
    await reload(s);
  }

  async function reload(s) {
    const token = s.loads.start();
    const [project, types] = await Promise.all([kit.api("project.get"), kit.api("space-types.get")]);
    if (!s.loads.isCurrent(token) || !s.context.isCurrent()) return;
    s.model = project.ok ? B.treeRows(project.data, types.ok ? types.data : null) : { state: "error", message: B.failureText(project), rows: [], topTypes: [] };
    draw(s);
  }

  function load(context) {
    const s = { context, model: null, edit: null, parts: { list: el("div", { class: "bd-list" }) }, loads: M.createSequence() };
    kit.renderMain(el("section", { class: "building-view" }, el("div", { class: "view-title" }, el("h1", { text: t("Building") })), el("p", { class: "view-intro", text: intro() }), s.parts.list));
    s.parts.list.replaceChildren(kit.loadingState(t("The building is loading …")));
    return reload(s);
  }

  root.BuildingView = { render: (_arg, context) => load(context) };
  if (typeof Views !== "undefined") Views.register("building", root.BuildingView.render);
}
