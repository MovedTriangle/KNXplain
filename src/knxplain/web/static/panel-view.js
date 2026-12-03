"use strict";

// Shared DOM pieces of the side panels of KNXplain (matrix, focus, room templates): the action button and the state box,
// the room checklist and the preview block of room template and duplicate previews, and the draft watcher.
// Loads after kit.js and templates.js and before the view files (matrix-view.js, focus-view.js, templates-view.js). No view
// state, no server call: callers own the selection and the answers. The texts come from templates.js (previewSummary, selectionStatus).
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const { el, t, tPlural } = root.Kit;
  const T = root.Templates;

  function actionButton(label, onClick, className = "button") {
    const node = el("button", { type: "button", class: className }, label);
    node.addEventListener("click", onClick);
    return node;
  }

  // Errors are role="alert" (announced at once), every other state role="status". `retry` adds the button "Reload".
  function stateBox(kind, text, retry) {
    const box = el("div", { class: `state state-${kind}`, role: kind === "error" ? "alert" : "status" }, el("p", { text }));
    if (retry) box.append(actionButton(t("Reload"), retry));
    return box;
  }

  // "aria-disabled" instead of `disabled`: a disabled button that has the focus would lose it, and the reason stays readable.
  function setEnabled(button, enabled) {
    if (enabled) button.removeAttribute("aria-disabled");
    else button.setAttribute("aria-disabled", "true");
  }

  // --- room checklist ---

  function roomRow(item, id, selected, onToggle) {
    const box = el("input", { type: "checkbox", id });
    box.checked = selected.has(item.id);
    box.addEventListener("change", () => onToggle(item.id, box.checked));
    const label = el("label", { for: id }, el("span", { text: item.label }), item.hint ? el("span", { class: "room-hint", text: item.hint }) : null);
    return el("li", { class: "room-row matrix-check" }, box, label);
  }

  function drawRooms(config, parts) {
    const { choices, selected, id } = config;
    const shown = choices(parts.search.value);
    const toggle = (roomId, on) => { if (on) selected.add(roomId); else selected.delete(roomId); parts.update(); config.onChange(); };
    const rows = shown.map((item, index) => roomRow(item, `${id}-room-${index}`, selected, toggle));
    parts.rows.replaceChildren(...(rows.length ? rows : [el("li", { class: "room-empty", text: t("No room matches the filter.") })]));
    parts.update();
  }

  function checklistParts(config) {
    const search = el("input", { type: "search", id: `${config.id}-filter`, autocomplete: "off" });
    const status = el("p", { class: "room-status", role: "status", "aria-live": "polite" });
    const rows = el("ul", { class: "room-list" });
    const update = () => { status.textContent = T.selectionStatus(config.selected.size, config.choices("").length, config.choices(search.value).length); };
    return { search, status, rows, update };
  }

  // A real checklist: <fieldset> with <legend>, one labelled checkbox per room, a text filter and the buttons "Select all
  // visible" / "None". config: {id, legend, choices(filter) -> [{id, label, hint}], selected: Set, onChange()}. The selection
  // lives in config.selected, so it survives a filter; onChange() runs after every change (the caller drops a preview then).
  function roomChecklist(config) {
    const parts = checklistParts(config);
    const redraw = () => drawRooms(config, parts);
    const all = actionButton(t("Select all visible"), () => { config.choices(parts.search.value).forEach((item) => config.selected.add(item.id)); redraw(); config.onChange(); });
    const none = actionButton(t("None"), () => { config.selected.clear(); redraw(); config.onChange(); });
    parts.search.addEventListener("input", redraw);
    const filter = el("div", { class: "matrix-field" }, el("label", { for: parts.search.id, text: t("Filter rooms") }), parts.search);
    const node = el("fieldset", { class: "room-checklist" }, el("legend", { text: config.legend }), filter, el("div", { class: "room-actions" }, all, none), parts.status, parts.rows);
    redraw();
    return { node, redraw };
  }

  // --- preview block ---

  function conflictBox(conflicts) {
    if (!conflicts.length) return null;
    const lead = tPlural("Conflict, these entries are not taken over:", "Conflicts, these entries are not taken over:", conflicts.length);
    return el("div", { class: "state state-error", role: "alert" }, el("p", { text: lead }), el("ul", {}, ...conflicts.map((text) => el("li", { text }))));
  }

  function bindingList(entry) {
    const lines = entry.bindings.map((binding) => el("li", { text: `${binding.label}: ${binding.objects.join("; ") || t("no object")}` }));
    return lines.length ? el("details", { class: "preview-objects" },
      el("summary", { text: tPlural("Suggested objects ({count} role)", "Suggested objects ({count} roles)", lines.length) }), el("ul", {}, ...lines)) : null;
  }

  function entryItem(entry) {
    const head = [entry.actionText, entry.addressText].filter(Boolean).join(" · ");
    const issues = [...entry.errors.map((text) => t("Error: {text}", { text })), ...entry.warnings.map((text) => t("Note: {text}", { text }))];
    return el("li", { class: "preview-entry" }, el("strong", { text: entry.function }), el("span", { class: "preview-head", text: head }),
      issues.length ? el("ul", { class: "matrix-warnings" }, ...issues.map((text) => el("li", { text }))) : null, bindingList(entry));
  }

  function roomSection(room) {
    return el("section", { class: "preview-room" }, el("h3", { text: room.room }), room.deviationText ? el("p", { class: "hint", text: room.deviationText }) : null,
      el("ul", { class: "preview-entries" }, ...room.entries.map(entryItem)));
  }

  // The body of a preview (a previewSummary with state "ready"): the counts, the conflicts as an alert, the notes of the server and
  // the plans per room with the suggested objects as collapsible <details>. Texts only (textContent), never markup.
  function previewBlock(summary) {
    const notes = summary.notes.length ? el("ul", { class: "preview-notes" }, ...summary.notes.map((text) => el("li", { text }))) : null;
    return el("div", { class: "preview-block" }, el("p", { class: "preview-counts", text: summary.countsText }), conflictBox(summary.conflicts), notes,
      summary.emptyText ? el("p", { text: summary.emptyText }) : null, ...summary.rooms.map(roomSection));
  }

  // --- draft watcher ---

  // The draft changed from outside (undo in the change bar, another tab): onExternal() runs. A change the view made itself
  // (ctx.state.ownChange) is skipped. The listener removes itself once the view is gone (ctx.context.isCurrent() is false).
  function watchDraft(ctx, onExternal) {
    const listener = (event) => {
      if (!ctx.context.isCurrent()) { document.removeEventListener("draftchange", listener); return; }
      const count = event.detail && event.detail.count;
      if (typeof count !== "number") return;
      const changed = ctx.state.lastCount !== undefined && count !== ctx.state.lastCount;
      ctx.state.lastCount = count;
      if (changed && !ctx.state.ownChange) onExternal();
    };
    document.addEventListener("draftchange", listener);
  }

  root.PanelView = { actionButton, stateBox, setEnabled, roomChecklist, previewBlock, watchDraft };
}
