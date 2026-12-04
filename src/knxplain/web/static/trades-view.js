"use strict";

// DOM part of the Gewerke view (#trades, #trades/<id>, #trades/new): the functional main groups (Beleuchtung, Beschattung, Heizung und Klima …)
// with their entries (name and data point type). The overview shows every Gewerk with its entries; a Gewerk is changed, removed or added in a
// form. A Gewerk is a definition only: saving or removing it creates no group address and changes no link or function. Every change is saved
// in the project file at once. The pure part is trades.js. State lives in one object `s`.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const T = root.Trades;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;
  const intro = () => t("A trade is the main group of the group addresses (for example lighting) with the entries that exist there and their data point type. It does not create an address and does not change a function.");
  const tradesTitle = () => t("Trades");
  const newTrade = () => t("New trade");
  const noEntries = () => t("No entries yet.");
  const entryLabel = () => t("Entry");
  const dptLabel = () => t("Data point type");
  const removeLabel = () => t("Remove");
  const yesRemove = () => t("Yes, remove");
  const cancelLabel = () => t("Cancel");
  let dptCache = null; // the data point types are a large answer: read once per page load

  // --- the overview ---

  function entryRows(group) {
    return group.entries.map((entry) => el("tr", {}, el("th", { scope: "row", text: entry.name }), el("td", {}, el("code", { text: entry.dpt }))));
  }

  function groupCard(group) {
    const table = group.entries.length ? el("table", { class: "doc-table trades-table" }, el("caption", { class: "visually-hidden", text: t("Entries of {name}", { name: group.name }) }),
      el("thead", {}, el("tr", {}, el("th", { scope: "col", text: entryLabel() }), el("th", { scope: "col", text: dptLabel() }))), el("tbody", {}, ...entryRows(group)))
      : el("p", { class: "hint", text: noEntries() });
    return el("section", { class: "card trades-card", "aria-label": group.name }, el("h2", { class: "trades-title" }, `${group.mainGroup} · ${group.name}`, " ",
      el("a", { class: "icon-button", href: `#trades/${encodeURIComponent(group.id)}`, title: t("Edit {name}", { name: group.name }), "aria-label": t("Edit {name}", { name: group.name }) }, kit.icon("edit"))), table);
  }

  function overview(s) {
    const model = s.model;
    return [el("div", { class: "view-title" }, el("h1", { text: tradesTitle() }), el("a", { class: "button button-primary", href: "#trades/new", text: newTrade() })), el("p", { class: "view-intro", text: intro() }),
      model.state === "empty" ? el("p", { class: "hint", role: "status", text: model.message }) : el("p", { class: "hint", role: "status", text: model.summary }), ...model.groups.map(groupCard)];
  }

  // --- the form ---

  function entryRow(s, index, form, redraw) {
    const entry = form.entries[index];
    const name = el("input", { id: `tr-name-${index}`, type: "text", maxlength: "120", autocomplete: "off", value: entry.name });
    name.addEventListener("input", () => { entry.name = name.value; sync(s); });
    const dpt = el("input", { id: `tr-dpt-${index}`, type: "text", list: "tr-dpts", maxlength: "12", autocomplete: "off", value: entry.dpt });
    dpt.addEventListener("input", () => { entry.dpt = dpt.value; sync(s); });
    const remove = actionButton(removeLabel(), () => { form.entries.splice(index, 1); redraw(true); });
    const number = index + 1;
    remove.setAttribute("aria-label", t("Remove entry {number}", { number }));
    return el("tr", {}, el("td", {}, el("label", { for: name.id, class: "visually-hidden", text: t("Name of entry {number}", { number }) }), name),
      el("td", {}, el("label", { for: dpt.id, class: "visually-hidden", text: t("Data point type of entry {number}", { number }) }), dpt), el("td", {}, remove));
  }

  function entriesTable(s, form) {
    const host = el("div", { class: "trades-entries" });
    const redraw = (focusLast) => {
      host.replaceChildren(form.entries.length ? el("table", { class: "doc-table trades-table" }, el("caption", { class: "visually-hidden", text: t("Entries of the trade") }),
        el("thead", {}, el("tr", {}, el("th", { scope: "col", text: t("Name") }), el("th", { scope: "col", text: t("Data point type (for example 1.001)") }), el("th", { scope: "col", text: "" }))),
        el("tbody", {}, ...form.entries.map((_, index) => entryRow(s, index, form, redraw)))) : el("p", { class: "hint", text: noEntries() }));
      sync(s);
      if (focusLast) { const inputs = host.querySelectorAll("input"); if (inputs.length) inputs[inputs.length - 2].focus(); }
    };
    s.parts.add = actionButton(t("Add entry"), () => { form.entries.push({ id: "", name: "", dpt: "" }); redraw(true); });
    redraw(false);
    return host;
  }

  function dptList(s) {
    const list = el("datalist", { id: "tr-dpts" });
    const fill = (answer) => { if (answer && answer.ok) { dptCache = T.dptChoices(answer.data); } for (const choice of dptCache || []) list.append(el("option", { value: choice.id, label: choice.label })); };
    if (dptCache) fill(null);
    else kit.api("datapoint-types.list").then((answer) => { if (s.context.isCurrent()) fill(answer); });
    return list;
  }

  function sync(s) {
    if (!s.parts.save) return;
    const reason = T.problem(s.form, s.model.groups, s.group);
    const unchanged = s.group && !T.changed(s.form, s.group);
    s.parts.reason.textContent = unchanged ? t("There is nothing to change.") : reason;
    setEnabled(s.parts.save, !reason && !unchanged);
  }

  async function save(s) {
    sync(s);
    if (s.parts.save.hasAttribute("aria-disabled")) return;
    setEnabled(s.parts.save, false);
    const answer = s.group
      ? await kit.api("function-groups.update", { params: { group_id: s.group.id }, body: T.updateBody(s.form, s.group) })
      : await kit.api("function-groups.create", { body: T.requestBody(s.form) });
    if (!s.context.isCurrent()) return;
    if (!answer.ok) {
      sync(s);
      return kit.toast(T.failureText(answer), "error");
    }
    kit.toast(s.group ? t("The trade was saved.") : t("The trade was created."), "ok");
    root.location.hash = "#trades";
  }

  async function remove(s) {
    const answer = await kit.api("function-groups.delete", { params: { group_id: s.group.id }, body: T.deleteBody(s.group) });
    if (!s.context.isCurrent()) return;
    if (!answer.ok) return kit.toast(T.failureText(answer), "error");
    kit.toast(t("The trade was removed."), "ok");
    root.location.hash = "#trades";
  }

  function removal(s) {
    const host = el("div", { class: "trades-remove" });
    const ask = actionButton(t("Remove trade …"), () => {
      host.replaceChildren(el("fieldset", { class: "matrix-reservation", role: "alert" }, el("legend", { text: t("Really remove?") }), el("p", { text: T.removalText(s.group) }),
        actionButton(yesRemove(), () => remove(s), "button button-primary"), actionButton(cancelLabel(), () => host.replaceChildren(ask))));
      host.querySelector("button").focus();
    });
    host.append(ask);
    return host;
  }

  function editor(s) {
    const name = el("input", { id: "tr-group-name", type: "text", maxlength: String(T.NAME_MAX), autocomplete: "off", value: s.form.name });
    name.addEventListener("input", () => { s.form.name = name.value; sync(s); });
    const number = el("input", { id: "tr-group-number", type: "number", min: "0", max: String(T.MAIN_MAX), step: "1", value: s.form.mainGroup, "aria-describedby": "tr-number-hint" });
    number.addEventListener("input", () => { s.form.mainGroup = number.value; sync(s); });
    s.parts.reason = el("p", { class: "hint", role: "status" });
    s.parts.save = actionButton(t("Save"), () => save(s), "button button-primary");
    const form = el("form", { class: "fn-form", "aria-label": s.group ? t("Edit {name}", { name: s.group.name }) : newTrade() },
      el("div", { class: "fn-field" }, el("label", { for: "tr-group-name", text: t("Name of the trade") }), name),
      el("div", { class: "fn-field" }, el("label", { for: "tr-group-number", text: t("Number (main group of the group address)") }), number, el("p", { class: "hint", id: "tr-number-hint", text: t("From 0 to 31, each number only once.") })),
      el("h2", { class: "panel-title", text: t("Entries") }), entriesTable(s, s.form), s.parts.add, dptList(s), s.parts.reason, s.parts.save, el("a", { class: "button", href: "#trades", text: t("Back to the list") }));
    form.addEventListener("submit", (event) => { event.preventDefault(); save(s); });
    return [el("div", { class: "view-title" }, el("h1", { text: s.group ? t("Trade: {name}", { name: s.group.name }) : newTrade() })), el("p", { class: "view-intro", text: intro() }), form, s.group ? removal(s) : null].filter(Boolean);
  }

  // --- the route ---

  function sidebar(s) {
    const links = s.model.groups.map((group) => el("li", {}, el("a", { class: "sidebar-item", href: `#trades/${encodeURIComponent(group.id)}`, "aria-current": group.id === s.arg ? "page" : null },
      el("span", { text: `${group.mainGroup} · ${group.name}` }), el("span", { class: "badge", text: String(group.entries.length) }))));
    return [el("h2", { class: "panel-title", text: tradesTitle() }), el("ul", { class: "sidebar-list" }, el("li", {}, el("a", { class: "sidebar-item", href: "#trades", "aria-current": s.arg ? null : "page", text: t("All trades") })),
      ...links, el("li", {}, el("a", { class: "sidebar-item", href: "#trades/new", "aria-current": s.arg === "new" ? "page" : null, text: newTrade() })))];
  }

  async function render(arg, context) {
    const s = { context, arg: arg || "", model: null, group: null, form: null, parts: {}, loads: M.createSequence() };
    kit.renderMain(kit.loadingState(t("The trades are loading …")));
    const answer = await kit.api("function-groups.list");
    if (!context.isCurrent()) return;
    if (!answer.ok) return kit.renderMain(stateBox("error", T.failureText(answer), () => render(arg, context)));
    s.model = T.groupsModel(answer.data);
    if (s.model.state === "error") return kit.renderMain(stateBox("error", s.model.message));
    s.group = s.arg && s.arg !== "new" ? s.model.groups.find((group) => group.id === s.arg) || null : null;
    if (s.arg && s.arg !== "new" && !s.group) return kit.renderWorkspace({ sidebar: sidebar(s), main: [el("div", { class: "view-title" }, el("h1", { text: tradesTitle() })), stateBox("info", t("This trade does not exist (any more). Choose another one on the left."))], sidebarLabel: tradesTitle() });
    s.form = s.group ? T.formOf(s.group) : T.emptyForm(s.model.groups);
    kit.renderWorkspace({ sidebar: sidebar(s), main: s.arg ? editor(s) : overview(s), sidebarLabel: tradesTitle() });
    sync(s);
  }

  root.TradesView = { render };
  if (typeof Views !== "undefined") Views.register("trades", render);
}
