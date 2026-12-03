"use strict";

// DOM part of the function view (#functions/new/<space id>, opened from a room): a form for a new function
// in the middle (kind, trade, name, room, the objects of every role) and the preview on the right (the addresses, the reserved block, the
// confirmations the server asks for). "Zur Änderungsliste hinzufügen" puts the function into the open plans of the change bar; nothing is
// sent to a device. The pure part is function-new.js. State lives in one object `s`. Every async action has its own sequence counter
// (s.previews, s.loads), so a late answer never overwrites a newer one.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const F = root.FunctionNew;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;
  const intro = () => t("A function is, for example, a ceiling light: It belongs to a room, gets a block of its own group addresses and connects the objects of buttons and actuators.");

  // --- the form ---

  const kindOf = (s) => (s.model ? s.model.kinds.find((kind) => kind.id === s.form.kindId) || null : null);

  function field(id, label, control, hint) {
    return el("div", { class: "fn-field" }, el("label", { for: id, text: label }), control, hint ? el("p", { class: "hint", text: hint }) : null);
  }

  function select(id, options, value, onChange) {
    const node = el("select", { id }, ...options.map(([val, text]) => el("option", { value: String(val), text })));
    node.value = String(value);
    node.addEventListener("change", () => onChange(node.value));
    return node;
  }

  function changed(s) {
    s.previews.cancel();
    s.preview = null;
    s.confirmed.clear();
    s.moveConfirmed = false;
    drawPreview(s);
    drawReason(s);
  }

  function drawReason(s) {
    const reason = s.problem();
    s.parts.reason.textContent = reason;
    if (s.parts.reasonTop) s.parts.reasonTop.textContent = reason ? t("Still to do: {reason}", { reason }) : t("Everything is filled in: You can calculate the preview.");
    setEnabled(s.parts.preview, reason === "");
  }

  // --- the objects of one role: the needed side (Empfänger of a command, Sender of a status) and the optional other side ---

  const roomPathOf = (s) => { const room = s.model.rooms.find((item) => item.id === s.form.roomId); return room ? room.path : []; };

  // The side is part of the id: an object that sends and receives stands on both sides, and each checkbox needs its own label.
  function objectRow(s, role, item, dir) {
    const id = `fn-${role.id}-${dir}-${item.id.replace(/[^\w-]/g, "_")}`;
    const box = el("input", { type: "checkbox", id });
    box.checked = item.selected;
    box.addEventListener("change", () => {
      const chosen = new Set(s.form.bindings[role.id] || []);
      if (box.checked) chosen.add(item.id);
      else chosen.delete(item.id);
      s.form.bindings[role.id] = [...chosen];
      changed(s);
      drawRole(s, role);
    });
    return el("div", { class: "matrix-check fn-object" }, box, el("label", { for: id }, el("span", { text: item.label }),
      el("span", { class: "room-hint", text: item.inRoom ? t("{hint} · in the chosen room", { hint: item.hint }) : item.hint })));
  }

  function drawSide(s, role, side) {
    const part = s.roles.get(`${role.id}:${side.dir}`);
    if (!part) return;
    const chosen = s.form.bindings[role.id] || [];
    const found = F.objectChoices(s.objects, role, s.queries[`${role.id}:${side.dir}`] || "", chosen, undefined, { direction: side.dir, roomPath: roomPathOf(s) });
    const mine = found.items.filter((item) => item.selected).length;
    part.count.textContent = t("{count} selected", { count: mine });
    part.list.replaceChildren(...[...found.items.map((item) => objectRow(s, role, item, side.dir)),
      found.items.length ? null : el("p", { class: "hint", text: t("No matching objects found.") }),
      found.total > found.items.length ? el("p", { class: "hint", text: t("{shown} of {total} are shown. Narrow the search.", { shown: found.items.length, total: found.total }) }) : null].filter(Boolean));
  }

  function drawRole(s, role) {
    for (const side of F.sidesOf(role)) drawSide(s, role, side);
  }

  function sideBox(s, role, side) {
    const key = `${role.id}:${side.dir}`;
    const searchId = `fn-search-${role.id}-${side.dir}`;
    const search = el("input", { id: searchId, type: "search", autocomplete: "off", maxlength: "80" });
    const part = { list: el("div", { class: "fn-objects" }), count: el("p", { class: "hint", "aria-live": "polite" }) };
    s.roles.set(key, part);
    search.addEventListener("input", () => { s.queries[key] = search.value; drawSide(s, role, side); });
    const need = side.needed ? t("required") : t("optional");
    return el("div", { class: "fn-side" }, el("h3", { class: "fn-side-title", text: `${side.label} (${side.hint}) · ${need}` }),
      field(searchId, t("Search {label} (device or object)", { label: side.label }), search), part.count, part.list);
  }


  function rolePicker(s, role) {
    const sides = F.sidesOf(role).map((side) => sideBox(s, role, side));
    const body = el("fieldset", { class: "params-filter fn-role" }, el("legend", { text: role.label }), el("p", { class: "hint", text: role.dpt ? t("Data type {dpt}.", { dpt: role.dpt }) : t("Data type from the sending object.") }), ...sides);
    drawRole(s, role);
    return role.required ? body : el("details", { class: "fn-optional-role" }, el("summary", { text: t("Optional: {role}", { role: role.label }) }), body);
  }

  function drawRoles(s) {
    s.roles.clear();
    const kind = kindOf(s);
    s.parts.roles.replaceChildren(...(kind ? kind.roles.map((role) => rolePicker(s, role)) : []));
  }

  function chooseKind(s, id) {
    s.form.kindId = id;
    s.form.bindings = {};
    s.queries = {};
    const kind = kindOf(s);
    s.form.trade = F.defaultTrade(kind, s.model.trades);
    drawTrade(s);
    drawRoles(s);
    changed(s);
  }

  function drawTrade(s) {
    const kind = kindOf(s);
    const trades = F.tradesOf(kind, s.model.trades);
    const node = select("fn-trade", trades.map((trade) => [trade.id, `${trade.id} · ${trade.name}`]), s.form.trade === null ? "" : s.form.trade, (value) => { s.form.trade = Number(value); changed(s); });
    node.disabled = trades.length < 2;
    s.parts.trade.replaceChildren(field("fn-trade", t("Trade"), node, trades.length < 2 ? t("This function kind has only one trade.")
      : t("The trade is the main group of the group addresses. You create trades under Project → Trades.")));
  }

  function buildForm(s) {
    const { kinds, rooms } = s.model;
    const kind = el("div", {}, field("fn-kind", t("Function kind"), select("fn-kind", kinds.map((item) => [item.id, item.name]), s.form.kindId, (value) => chooseKind(s, value))));
    const name = el("input", { id: "fn-name", type: "text", maxlength: String(F.NAME_MAX), autocomplete: "off" });
    name.addEventListener("input", () => { s.form.name = name.value; changed(s); });
    const room = select("fn-room", [["", t("Choose a room")], ...rooms.map((item) => [item.id, item.label])], s.form.roomId, (value) => { s.form.roomId = value; for (const role of kindOf(s).roles) drawRole(s, role); changed(s); });
    s.parts.trade = el("div", {});
    s.parts.roles = el("div", { class: "fn-roles" });
    s.parts.reason = el("p", { class: "hint", role: "status" });
    s.parts.reasonTop = el("p", { class: "note fn-todo", "aria-hidden": "true" });
    s.parts.preview = actionButton(t("Calculate preview"), () => showPreview(s), "button button-primary");
    const form = el("form", { class: "fn-form", "aria-label": t("New function") }, kind, s.parts.trade, field("fn-name", t("Name of the function"), name, t("For example, kitchen ceiling light.")),
      field("fn-room", t("Room"), room, t("The room of the load (lamp, blind, heating) decides the address. The actuator may be elsewhere.")),
      el("h2", { class: "panel-title", text: t("Which devices belong to it?") }),
      el("p", { class: "hint", text: t("First choose the receiver: the channel on the actuator that runs the function. Optionally add the sender, the button or sensor that triggers it. Objects in the chosen room are at the top.") }),
      s.parts.reasonTop, s.parts.roles, s.parts.reason, s.parts.preview);
    form.addEventListener("submit", (event) => { event.preventDefault(); showPreview(s); });
    drawTrade(s);
    drawRoles(s);
    return form;
  }

  // --- the preview ---

  async function showPreview(s) {
    drawReason(s);
    if (s.parts.preview.hasAttribute("aria-disabled")) return;
    const token = s.previews.start();
    s.parts.aside.replaceChildren(kit.loadingState(t("The preview is being calculated …")));
    const answer = await s.ask();
    if (!s.previews.isCurrent(token) || !s.context.isCurrent()) return;
    s.preview = F.previewModel(answer);
    s.confirmed.clear();
    s.moveConfirmed = false;
    drawPreview(s);
  }

  function reservationBox(s, item) {
    const box = el("input", { type: "checkbox", id: `fn-reservation-${item.id}` });
    box.checked = s.confirmed.has(item.id);
    box.addEventListener("change", () => { if (box.checked) s.confirmed.add(item.id); else s.confirmed.delete(item.id); syncCommit(s); });
    return el("fieldset", { class: "matrix-reservation" }, el("legend", { text: item.message }), el("div", { class: "matrix-check" }, box, el("label", { for: box.id, text: t("Confirm exception") })));
  }

  function syncCommit(s) {
    const button = s.parts.aside.querySelector(".fn-commit");
    if (button) setEnabled(button, F.canCommit(s.preview, [...s.confirmed], s.moveConfirmed === true));
  }

  // An edit into another address area: the warning with every old and new address and the first of two confirmations.
  function moveBox(s, move) {
    const rows = move.roles.map((row) => el("tr", {}, el("th", { scope: "row", text: row.label }), el("td", {}, el("code", { text: row.old })), el("td", {}, el("code", { text: row.new }))));
    const table = el("table", { class: "doc-table fn-table" }, el("caption", { text: t("New addresses: {from} → {to}", { from: move.fromArea, to: move.toArea }) }),
      el("thead", {}, el("tr", {}, ...[t("Role"), t("Previously"), t("New")].map((text) => el("th", { scope: "col", text })))), el("tbody", {}, ...rows));
    const box = el("input", { type: "checkbox", id: "fn-move-confirm" });
    box.checked = s.moveConfirmed === true;
    box.addEventListener("change", () => { s.moveConfirmed = box.checked; syncCommit(s); });
    const count = move.roles.length;
    const effect = tPlural("The group address of this function changes.", "All {count} group addresses of this function change.", count);
    const understood = tPlural("I understand that the group address of this function changes.", "I understand that all {count} group addresses of this function change.", count);
    return el("div", { class: "state state-warn fn-move", role: "alert" },
      el("p", { text: `${t("The new room is in another address area.")} ${effect}` }),
      el("div", { class: "fn-table-wrap" }, table),
      el("p", { text: t("These devices must be reprogrammed afterwards: {devices}.", { devices: move.devices.join(", ") || t("none") }) }),
      el("p", { text: t("Third-party systems such as Home Assistant no longer find the old addresses.") }),
      el("div", { class: "matrix-check" }, box, el("label", { for: box.id, text: understood })));
  }

  function addressTable(rows) {
    const head = el("thead", {}, el("tr", {}, ...[t("Role"), t("Group address"), t("Data type"), t("Objects")].map((text) => el("th", { scope: "col", text }))));
    return el("table", { class: "doc-table fn-table" }, el("caption", { class: "visually-hidden", text: t("Group addresses of the function") }), head,
      el("tbody", {}, ...rows.map((row) => el("tr", {}, el("th", { scope: "row", text: row.label }), el("td", {}, el("code", { text: row.address })), el("td", { text: row.dpt }), el("td", { text: String(row.count) })))));
  }

  function drawReady(s, preview) {
    const commit = actionButton(s.commitLabel, () => s.commit(), "button button-primary fn-commit");
    const notes = preview.warnings.length ? el("ul", {}, ...preview.warnings.map((text) => el("li", { text: t("Hint: {text}", { text }) }))) : null;
    s.parts.aside.replaceChildren(...[el("h2", { class: "panel-title", text: t("Preview") }), el("p", { class: "fn-status", role: "status", text: s.readyText }),
      preview.addressMove ? moveBox(s, preview.addressMove) : null,
      el("div", { class: "fn-table-wrap" }, addressTable(preview.rows)), preview.block ? el("p", { class: "note", text: preview.block }) : null, notes,
      ...preview.reservations.map((item) => reservationBox(s, item)), el("div", { class: "fn-commit-step" }, commit)].filter(Boolean));
    syncCommit(s);
  }

  function drawPreview(s) {
    const preview = s.preview;
    if (!preview) return s.parts.aside.replaceChildren(el("h2", { class: "panel-title", text: t("Preview") }), el("p", { class: "hint", text: t("Fill in the form and calculate the preview. It shows the group addresses before anything is saved.") }));
    if (preview.kind === "ready") return drawReady(s, preview);
    const lines = preview.kind === "blocked" ? preview.errors : [preview.message];
    s.parts.aside.replaceChildren(el("h2", { class: "panel-title", text: t("Preview") }), el("div", { class: "state state-error", role: "alert" },
      preview.kind === "blocked" ? el("p", { text: t("This function is not possible like this:") }) : null, el("ul", {}, ...lines.map((text) => el("li", { text })))));
  }

  async function commitNow(s) {
    if (!F.canCommit(s.preview, [...s.confirmed])) return;
    const body = F.commitBody(s.form, kindOf(s), s.preview, [...s.confirmed]);
    const answer = await kit.api("draft.functions.add", { body });
    if (!s.context.isCurrent()) return;
    if (!answer.ok) {
      s.preview = null;
      drawPreview(s);
      return kit.toast(F.failureText(answer), "error");
    }
    kit.toast(t("The function “{name}” was added to the change list.", { name: body.name }), "ok");
    await kit.refreshChangeBar();
    root.location.hash = s.form.roomId ? `#rooms/${encodeURIComponent(s.form.roomId)}` : "#rooms"; // back to the room, the function stands there
  }

  // --- the route ---

  // The functions of a room are listed in the room view (#rooms): here only the form and its preview.
  function paint(s, main) {
    s.parts.aside = el("div", { class: "fn-aside" });
    kit.renderWorkspace({ main, aside: s.parts.aside, asideLabel: t("Preview") });
  }

  const backLink = (roomId) => el("p", {}, el("a", { href: roomId ? `#rooms/${encodeURIComponent(roomId)}` : "#rooms", text: t("Back to the room") }));

  const title = () => el("div", { class: "view-title" }, el("h1", { text: t("New function") }));

  function newMode(s) {
    s.problem = () => F.formProblem(s.form, kindOf(s), s.objects);
    s.ask = () => kit.api("functions.preview", { body: F.requestBody(s.form, kindOf(s)) });
    s.commit = () => commitNow(s);
    s.commitLabel = t("Add to the change list");
    s.readyText = t("The preview is ready. Adding puts the function in the change list.");
  }

  // "new" or "new/<space id>" opens the form (from a room: with that room chosen), any other text edits the function with that id.
  const presetRoom = (arg) => (typeof arg === "string" && /^new(\/|$)/.test(arg) ? arg.slice(4) : null);

  async function render(arg, context) {
    const preset = presetRoom(arg);
    const s = { context, arg: preset === null ? arg || "" : "", model: null, objects: [], units: [], form: { kindId: "", name: "", roomId: "", trade: null, bindings: {} }, queries: {}, roles: new Map(), preview: null, confirmed: new Set(),
      parts: {}, previews: M.createSequence(), loads: M.createSequence() };
    newMode(s);
    paint(s, [title(), kit.loadingState(t("The function kinds are loading …"))]);
    const [catalog, objects, units] = await Promise.all([kit.api("functions.catalog"), kit.api("objects.list"), kit.api("functions.list")]);
    s.units = units.ok && Array.isArray(units.data) ? units.data : [];
    if (!context.isCurrent()) return;
    s.model = F.catalogModel(catalog.ok ? catalog.data : null);
    s.objects = objects.ok && Array.isArray(objects.data) ? objects.data : [];
    if (s.model.state !== "ready") {
      return paint(s, [title(), backLink(preset), stateBox(s.model.state === "error" ? "error" : "info", catalog.ok ? s.model.message : F.failureText(catalog))]);
    }
    if (s.arg) return root.FunctionEditView.draw(s);
    s.form.kindId = s.model.kinds[0].id;
    s.form.trade = F.defaultTrade(s.model.kinds[0], s.model.trades);
    if (preset && s.model.rooms.some((room) => room.id === preset)) s.form.roomId = preset;
    paint(s, [title(), backLink(s.form.roomId), el("p", { class: "view-intro", text: intro() }), buildForm(s)]);
    drawPreview(s);
    drawReason(s);
  }

  root.FunctionNewView = { render, shared: { field, select, addressTable, reservationBox, drawPreview, changed, drawReason, paint, title, backLink, showPreview, syncCommit, rolePicker, drawRole } };
  if (typeof Views !== "undefined") Views.register("functions", render);
}
