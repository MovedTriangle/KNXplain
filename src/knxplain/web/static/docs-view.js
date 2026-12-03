"use strict";

// DOM part of the documents view (#docs and #docs/<name>, board "Raumbuch und Dokumentation"): the room book, the bill of materials, the
// terminal plan and the address list, read only. Each document is derived from the project on every load, so a change shows after the next
// load without another step. CSV is a plain download link; PDF comes from the print dialog of the browser with print.css (a page per
// room, the footer with project version and time on every page). The pure part is docs.js. State lives in one object `d`.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const D = root.Docs;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t } = kit;
  const { actionButton, stateBox } = root.PanelView;
  const intro = () => t("Room book, bill of materials, terminal plan and address list from the current project. Download as CSV or save as PDF with “Print”.");
  const DEFAULT_DOCUMENT = "room-book";
  const documentsTitle = () => t("Project documents");
  const exportTitle = () => t("Export");

  // --- chrome ---

  function sidebar(active) {
    const links = D.docTabs().map((tab) => el("li", {}, el("a", { class: "sidebar-item", href: `#docs/${tab.name}`, "aria-current": tab.name === active ? "page" : null, text: tab.label })));
    return [el("h2", { class: "panel-title", text: documentsTitle() }), el("ul", { class: "sidebar-list" }, ...links),
      el("p", { class: "note", text: t("All documents come from the project. Nothing needs to be maintained separately.") })];
  }

  function roomSelect(d) {
    const select = el("select", { id: "docs-space" }, el("option", { value: "", text: t("All rooms") }));
    select.addEventListener("change", () => { d.space = select.value; load(d); });
    d.parts.select = select;
    return el("div", { class: "matrix-field" }, el("label", { for: "docs-space", text: t("Room or area") }), select);
  }

  function aside(d) {
    const csv = el("a", { class: "button", href: D.csvUrl(d.name, d.space), download: "", text: t("Download as CSV") });
    d.parts.csv = csv;
    d.parts.stand = el("p", { class: "note" });
    return [el("h2", { class: "panel-title", text: exportTitle() }), el("div", { class: "docs-export" }, csv, el("a", { class: "button", href: D.archiveUrl(), download: "", text: t("Download all as ZIP") }),
      actionButton(t("Print / save as PDF"), () => root.print(), "button button-primary")), d.parts.stand];
  }

  function page(d) {
    const body = el("div", { class: "docs-body", "aria-live": "polite" });
    d.parts.body = body;
    d.parts.title = el("h1", { text: documentsTitle() });
    const main = [el("div", { class: "view-title no-print" }, d.parts.title, d.name === DEFAULT_DOCUMENT ? roomSelect(d) : null), el("p", { class: "view-intro no-print", text: intro() }), body];
    kit.renderWorkspace({ sidebar: sidebar(d.name), main, aside: aside(d), sidebarLabel: documentsTitle(), asideLabel: exportTitle() });
  }

  // --- drawing ---

  function list(title, items, empty) {
    return [el("h3", { text: title }), items.length ? el("ul", {}, ...items.map((text) => el("li", { text }))) : el("p", { class: "hint", text: empty })];
  }

  function roomSection(room) {
    return el("section", { class: "doc-room", "aria-labelledby": `doc-room-${room.id}` }, el("h2", { id: `doc-room-${room.id}`, text: room.name }), el("p", { class: "hint", text: room.pathText }),
      ...list(t("Devices"), room.devices, room.emptyDevices), ...list(t("Functions"), room.functions, room.emptyFunctions), ...list(t("Rocker assignment"), room.rockers, room.emptyRockers));
  }

  function table(model) {
    const head = el("thead", {}, el("tr", {}, ...model.columns.map((column) => el("th", { scope: "col", text: column.label }))));
    const body = el("tbody", {}, ...model.rows.map((row) => el("tr", {}, ...row.map((cell) => el("td", { text: cell })))));
    return el("table", { class: "doc-table" }, el("caption", { class: "doc-caption", text: `${model.title} · ${model.countText}` }), head, body);
  }

  function draw(d, model) {
    const { body } = d.parts;
    d.parts.footer.textContent = model.footer;
    d.parts.stand.textContent = model.footer ? t("{footer}. This status is printed in the footer of every page.", { footer: model.footer }) : t("The status is printed in the footer of every page.");
    d.parts.title.textContent = model.title || documentsTitle();
    if (model.state !== "ready") return body.replaceChildren(stateBox(model.state === "error" ? "error" : "info", model.message));
    body.replaceChildren(model.kind === "rooms" ? el("div", {}, el("p", { class: "hint no-print", text: model.countText }), ...model.rooms.map(roomSection)) : table(model));
  }

  // --- loading ---

  async function load(d) {
    const token = d.loads.start();
    d.parts.csv.setAttribute("href", D.csvUrl(d.name, d.space));
    d.parts.body.replaceChildren(kit.loadingState(t("The document is being created …")));
    const answer = await kit.api("documents.get", { params: { name: d.name, ...(d.space ? { space: d.space } : {}) } });
    if (!d.loads.isCurrent(token) || !d.context.isCurrent()) return;
    if (!answer.ok) return d.parts.body.replaceChildren(stateBox("error", D.failureText(answer), () => load(d)));
    draw(d, D.docsModel(answer.data));
  }

  async function fillRooms(d) {
    const answer = await kit.api("project.get");
    if (!d.context.isCurrent() || !d.parts.select || !answer.ok) return;
    for (const room of M.roomOptions(answer.data && answer.data.tree)) d.parts.select.append(el("option", { value: room.id, text: room.label }));
  }

  function render(arg, context) {
    const name = D.docTabs().some((tab) => tab.name === arg) ? arg : DEFAULT_DOCUMENT;
    const d = { context, name, space: "", loads: M.createSequence(), parts: { footer: el("div", { class: "print-footer", "aria-hidden": "true" }) } };
    page(d);
    document.getElementById("main").append(d.parts.footer);
    return Promise.all([load(d), name === DEFAULT_DOCUMENT ? fillRooms(d) : null]);
  }

  root.DocsView = { render };
  if (typeof Views !== "undefined") Views.register("docs", render);
}
