"use strict";

// DOM part of the device list (#devices, Räume → Geräte): a filter field and a table of all devices with name (link to the parameters),
// address, product, room (link to the room) and the age of the reading as text. Only reads (devices.list). The pure part is devices.js.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const D = root.DeviceList;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { stateBox } = root.PanelView;
  const intro = () => t("All devices of the project. The name opens the parameters. The room opens the room view.");
  const heads = () => [t("Device"), t("Device address"), t("Product"), t("Room"), t("Reading")];

  function tableRow(item) {
    return el("tr", {}, el("th", { scope: "row" }, el("a", { href: item.href, text: item.name })), el("td", { text: item.address || "–" }),
      el("td", { text: item.product }), el("td", {}, el("a", { href: item.roomHref, text: item.room })),
      el("td", { class: `dl-reading dl-${item.reading || "unknown"}`, text: item.readingText }));
  }

  function drawRows(s) {
    const rows = D.filterRows(s.model.rows, s.parts.filter.value);
    s.parts.body.replaceChildren(...rows.map(tableRow));
    const total = s.model.rows.length;
    // "of N devices" is dative in German, so the pair has its own keys.
    s.parts.count.textContent = rows.length === total ? tPlural("{count} device", "{count} devices", total)
      : tPlural("{shown} of {count} device", "{shown} of {count} devices", total, { shown: rows.length });
  }

  function paint(s) {
    s.parts.filter = el("input", { id: "dl-filter", type: "search", autocomplete: "off" });
    s.parts.filter.addEventListener("input", () => drawRows(s));
    s.parts.count = el("p", { class: "hint", "aria-live": "polite" });
    s.parts.body = el("tbody");
    const table = el("table", { class: "tpl-table dl-table" }, el("caption", { class: "visually-hidden", text: t("Devices of the project") }),
      el("thead", {}, el("tr", {}, ...heads().map((head) => el("th", { scope: "col", text: head })))), s.parts.body);
    kit.renderMain(el("section", { class: "devices-view" }, el("div", { class: "view-title" }, el("h1", { text: t("Devices") })), el("p", { class: "view-intro", text: intro() }),
      el("div", { class: "fn-field" }, el("label", { for: "dl-filter", text: t("Filter by name, address, product or room") }), s.parts.filter), s.parts.count,
      el("div", { class: "tpl-table-wrap" }, table)));
    drawRows(s);
  }

  async function render(_arg, context) {
    kit.renderMain(kit.loadingState(t("The devices are loading …")));
    const model = D.deviceListModel(await kit.api("devices.list"));
    if (!context.isCurrent()) return;
    if (model.state === "error") return kit.renderMain(stateBox("error", model.message, () => render(_arg, context)));
    if (model.state === "empty") return kit.renderMain(stateBox("info", t("The project has no devices yet. The bus search finds them.")));
    paint({ model, parts: {} });
  }

  root.DevicesView = { render };
  if (typeof Views !== "undefined") Views.register("devices", render);
}
