"use strict";

// Pure part of the function view of KNXplain (#functions): the form model for a new function (kind, name, room, objects per role), the
// request bodies of the preview and of the commit, the model of the preview answer and the list of the existing functions. No DOM, no
// server call. Every function never throws and the file also loads in Node (`require`). The DOM part is function-new-view.js. The server
// computes the addresses; here only the input is checked so that the preview is not asked for with an obviously incomplete form.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t, tPlural, locale } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const ROOM_TYPES = new Set(["Room", "Corridor", "Stairway"]);
  const NAME_MAX = 120; // FunctionUnit name limit of the server
  const QUERY_MAX_ROWS = 60; // objects shown at once: the list stays usable for a big project
  const brokenCatalog = () => t("The function kinds could not be read.");
  const brokenPreview = () => t("The preview could not be read.");
  const failed = () => t("The request failed.");
  const stale = () => t("The project status has changed. Please create a new preview.");

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const textOr = (value, fallback) => (isText(value) ? value.trim() : fallback);
  const list = (value) => (Array.isArray(value) ? value : []);
  const texts = (value) => list(value).filter(isText).map((text) => text.trim());
  const oneLine = (value) => (typeof value === "string" ? value.split(/\s+/).filter(Boolean).join(" ") : "");

  // --- the catalog ---

  function roleView(role) {
    return { id: textOr(role.id, ""), label: textOr(role.label, textOr(role.id, t("Role"))), dpt: textOr(role.dpt, ""), required: role.required === true, direction: role.direction === "status" ? "status" : "command" };
  }

  function kindView(template) {
    const roles = list(template.roles).filter((role) => isObject(role) && isText(role.id)).map(roleView);
    return { id: template.id.trim(), name: textOr(template.name, template.id), trade: Number.isInteger(template.trade) ? template.trade : null,
      allowedTrades: list(template.allowed_trades).filter(Number.isInteger), blockSize: Number.isInteger(template.block_size) ? template.block_size : 0, roles };
  }

  const roomLabel = (space) => (list(space.path).filter(isText).join(" › ") || textOr(space.name, textOr(space.id, t("Room"))));

  // View model of the answer of functions.catalog. state: "ready" | "empty" (no kinds or no room) | "error". Never throws.
  function catalogModel(payload) {
    if (!isObject(payload) || !Array.isArray(payload.templates)) return { state: "error", message: brokenCatalog(), kinds: [], trades: [], rooms: [] };
    const kinds = payload.templates.filter((template) => isObject(template) && isText(template.id)).map(kindView).filter((kind) => kind.roles.length);
    const trades = list(payload.trades).filter((trade) => isObject(trade) && Number.isInteger(trade.id)).map((trade) => ({ id: trade.id, name: textOr(trade.name, t("Trade {id}", { id: trade.id })) }));
    const rooms = list(payload.spaces).filter((space) => isObject(space) && ROOM_TYPES.has(space.type) && isText(space.id)).map((space) => ({ id: space.id, label: roomLabel(space), path: list(space.path).filter(isText), areaId: isText(space.area_id) ? space.area_id : null }));
    if (!kinds.length) return { state: "empty", message: t("No function kinds are available."), kinds, trades, rooms };
    if (!rooms.length) return { state: "empty", message: t("First create a room in the building: A function belongs to a room."), kinds, trades, rooms };
    return { state: "ready", message: "", kinds, trades, rooms };
  }

  // The Gewerke a kind may use, as [{id, name}] in the order of their numbers (the server lists every Gewerk of the project for every kind).
  function tradesOf(kind, trades) {
    const allowed = kind && kind.allowedTrades.length ? kind.allowedTrades : [];
    return list(trades).filter((trade) => allowed.includes(trade.id)).sort((a, b) => a.id - b.id);
  }

  // The Gewerk a new function starts with: the kind's own when the project still has it, else the first one the project has (or null).
  function defaultTrade(kind, trades) {
    const options = tradesOf(kind, trades);
    if (kind && options.some((trade) => trade.id === kind.trade)) return kind.trade;
    return options.length ? options[0].id : null;
  }

  // --- the objects of a role ---

  const normalizedDpt = (value) => {
    const cleaned = typeof value === "string" ? value.trim() : "";
    const match = cleaned.match(/^(\d{1,5})\.(\d{1,5})$/);
    return match ? `${Number(match[1])}.${String(Number(match[2])).padStart(3, "0")}` : cleaned;
  };

  // An object fits a role when it has no data point type yet, or one with the same number (or the same main number without a sub number).
  function dptFits(object, expected) {
    const dpts = texts(object.dpts);
    const canonical = normalizedDpt(expected);
    return !dpts.length || !canonical || dpts.some((dpt) => normalizedDpt(dpt) === canonical || (!dpt.includes(".") && dpt === canonical.split(".")[0]));
  }

  function objectView(object, selected) {
    const where = list(object.location).filter(isText).join(" › ") || t("No device room");
    const dpt = texts(object.dpts)[0] || t("DPT unknown");
    return { id: object.id, label: `${textOr(object.device_name, t("Device"))} – ${textOr(object.label, t("Object"))}`, hint: [where, dpt].filter(Boolean).join(" · "), selected: selected.has(object.id) };
  }

  // The two sides of a role. A command role (Schalten, Dimmen …) needs an actuator input that RECEIVES; the button that sends is optional. A
  // status role (Schaltstatus …) needs an actuator output that SENDS; a display that receives is optional. The server refuses a role without
  // its needed side ("benötigt mindestens einen Empfänger / Sender"), so the form asks for it by name and lists only matching objects.
  function sidesOf(role) {
    const status = role && role.direction === "status";
    const needed = status ? { dir: "sends", label: t("Sender"), hint: t("the feedback of the actuator") } : { dir: "receives", label: t("Receiver"), hint: t("the actuator channel that switches") };
    // A status role is read: a receiver is optional (spec Stufe 4, "nur auslesen"), for example a display
    const other = status ? { dir: "receives", label: t("Receiver"), hint: t("No receiver needed – only for reading. Optional, for example, a display") }
      : { dir: "sends", label: t("Sender"), hint: t("the button or sensor that triggers it") };
    return [{ ...needed, needed: true }, { ...other, needed: false }];
  }

  // The sentence for the needed side of a role that has no matching object yet. The side is chosen by its direction, not by its label.
  const missingSide = (role, side) => (side.dir === "sends" ? t("“{role}” still needs a sender ({hint}).", { role: role.label, hint: side.hint })
    : t("“{role}” still needs a receiver ({hint}).", { role: role.label, hint: side.hint }));

  const sameRoom = (object, roomPath) => {
    const where = list(object.location).filter(isText);
    const room = list(roomPath).filter(isText);
    return where.length > 0 && room.length >= where.length && room.slice(room.length - where.length).join("\u0000") === where.join("\u0000");
  };

  // The objects offered for one side of a role: they have the direction of the side, fit the role's data point type (or are chosen already)
  // and match the search text. Chosen objects come first, then those in the chosen room (`opts.roomPath`). `limit` cuts the list; `total` is
  // the number of matches.
  function objectChoices(objects, role, query, chosen, limit = QUERY_MAX_ROWS, opts = {}) {
    const selected = new Set(list(chosen));
    const needle = oneLine(query).toLocaleLowerCase(locale());
    const direction = opts.direction === "sends" || opts.direction === "receives" ? opts.direction : "";
    const fits = list(objects).filter((object) => isObject(object) && isText(object.id) && (direction ? object[direction] : object.sends || object.receives)
      && (selected.has(object.id) || dptFits(object, role && role.dpt)));
    const found = fits.filter((object) => !needle || `${list(object.location).join(" ")} ${object.device_name || ""} ${object.label || ""}`.toLocaleLowerCase(locale()).includes(needle));
    const rank = (view) => (view.selected ? 0 : view.inRoom ? 1 : 2);
    const views = found.map((object) => ({ ...objectView(object, selected), inRoom: sameRoom(object, opts.roomPath) })).sort((a, b) => rank(a) - rank(b));
    return { items: views.slice(0, Math.max(0, limit)), total: views.length };
  }

  // --- the form ---

  // Why the preview cannot be asked for yet, or "". `form`: {kindId, name, roomId, bindings: {roleId: [objectId]}}. `objects` (the answer of
  // objects.list) lets the check name the missing side of a role in the words of the server's rule before the server has to refuse it.
  function formProblem(form, kind, objects) {
    if (!kind) return t("Please choose a function kind.");
    const name = oneLine(form && form.name);
    if (!name) return t("Please enter a name.");
    if (name.length > NAME_MAX) return t("The name may be at most {max} characters long.", { max: NAME_MAX });
    if (!isText(form.roomId)) return t("Please choose a room.");
    const bindings = isObject(form.bindings) ? form.bindings : {};
    const byId = new Map(list(objects).filter((object) => isObject(object) && isText(object.id)).map((object) => [object.id, object]));
    for (const role of kind.roles) {
      const chosen = list(bindings[role.id]);
      if (!chosen.length && !role.required) continue;
      const side = sidesOf(role)[0];
      const known = chosen.map((id) => byId.get(id)).filter(Boolean);
      if (!chosen.length || (known.length && !known.some((object) => object[side.dir]))) return missingSide(role, side);
    }
    return "";
  }

  function requestBody(form, kind) {
    const bindings = {};
    for (const role of kind ? kind.roles : []) {
      const ids = texts(form.bindings && form.bindings[role.id]);
      if (ids.length) bindings[role.id] = ids;
    }
    const body = { template_id: kind ? kind.id : "", name: oneLine(form.name), room_id: isText(form.roomId) ? form.roomId : null, bindings };
    if (Number.isInteger(form.trade)) body.trade = form.trade;
    return body;
  }

  function commitBody(form, kind, preview, confirmed) {
    const asked = list(preview && preview.reservations).map((item) => item.id);
    return { ...requestBody(form, kind), preview_token: isObject(preview) && isText(preview.token) ? preview.token : "", confirmed_reservations: list(confirmed).filter((id) => asked.includes(id)) };
  }

  // --- the preview ---

  const messageOf = (error) => (isObject(error) && isText(error.message) ? error.message : failed());

  function addressRow(row) {
    return { label: textOr(row.label, textOr(row.role, t("Role"))), address: textOr(row.address, ""), dpt: textOr(row.dpt, ""), count: list(row.objects).length };
  }

  // An edit into another address area: every address changes. null when the preview keeps the area.
  function moveOf(move) {
    if (!isObject(move)) return null;
    return { fromArea: textOr(move.from_area, "?"), toArea: textOr(move.to_area, "?"),
      roles: list(move.roles).filter(isObject).map((row) => ({ label: textOr(row.label, textOr(row.role, t("Role"))), old: textOr(row.old, "–"), new: textOr(row.new, "–") })),
      devices: list(move.devices).filter(isObject).map((device) => textOr(device.name, textOr(device.id, t("Device")))) };
  }

  function readPreview(answer) {
    if (!isObject(answer)) return { kind: "error", message: brokenPreview() };
    if (answer.ok !== true) return { kind: "error", message: messageOf(answer.error) };
    const data = answer.data;
    if (!isObject(data)) return { kind: "error", message: brokenPreview() };
    const errors = texts(data.errors);
    if (data.ok !== true || errors.length) return { kind: "blocked", errors: errors.length ? errors : [t("This function is not possible like this.")], warnings: texts(data.warnings) };
    if (!isText(data.preview_token)) return { kind: "error", message: t("The preview contains no approval. Please reload.") };
    const block = isObject(data.reservation) ? data.reservation : null;
    return { kind: "ready", token: data.preview_token, addressMove: moveOf(data.address_move), rows: list(data.addresses).filter(isObject).map(addressRow), descriptions: texts(data.descriptions), warnings: texts(data.warnings),
      block: block ? blockText(block) : "",
      reservations: list(data.reservation_warnings).filter((item) => isObject(item) && isText(item.id)).map((item) => ({ id: item.id, message: textOr(item.message, t("Exception in a reserved block.")) })) };
  }

  // "Reserved block: 1/0/10 to 1/0/19 (10 addresses)." An unknown size shows "?".
  const blockText = (block) => tPlural("Reserved block: {start} to {end} ({count} address).", "Reserved block: {start} to {end} ({count} addresses).",
    Number.isInteger(block.size) ? block.size : "?", { start: textOr(block.start, "?"), end: textOr(block.end, "?") });

  // Model of an Api.request answer to functions.preview: "ready", "blocked" (the reasons of the server, no commit) or "error".
  function previewModel(answer) {
    try { return readPreview(answer); } catch { return { kind: "error", message: brokenPreview() }; }
  }

  // An area move also needs `moveConfirmed`, the first of its two confirmations (the second is a step of the view).
  function canCommit(preview, confirmed, moveConfirmed = false) {
    return isObject(preview) && preview.kind === "ready" && list(preview.reservations).every((item) => list(confirmed).includes(item.id))
      && (!preview.addressMove || moveConfirmed === true);
  }

  function failureText(result) {
    const message = isObject(result) && isObject(result.error) ? textOr(result.error.message, "") : "";
    if (message) return message;
    return isObject(result) && (result.status === 409 || result.status === 422) ? stale() : failed();
  }

  // --- the existing functions ---

  // A function without devices (from a list import): it has roles and none of them has objects.
  function unboundOf(unit) {
    const roles = isObject(unit) && isObject(unit.roles) ? Object.values(unit.roles) : [];
    return roles.length > 0 && roles.every((role) => !isObject(role) || !list(role.objects).length);
  }

  // --- changing and removing a function ---

  // View model of one function of functions.list for the edit form. `catalog` is the result of catalogModel (for the names of kind and roles).
  // `roles` are the stored roles (address and data point type), `pickRoles` every role of the kind with its objects. Never throws.
  function editModel(unit, catalog) {
    if (!isObject(unit) || !isText(unit.id)) return null;
    const kind = catalog && Array.isArray(catalog.kinds) ? catalog.kinds.find((item) => item.id === unit.template_id) : null;
    const stored = isObject(unit.roles) ? unit.roles : {};
    const ids = kind ? kind.roles.map((role) => role.id).filter((id) => id in stored) : Object.keys(stored);
    const label = (id) => (kind && kind.roles.find((role) => role.id === id) ? kind.roles.find((role) => role.id === id).label : id);
    const objectIds = (id) => list(isObject(stored[id]) ? stored[id].objects : []).filter(isText);
    const room = catalog && Array.isArray(catalog.rooms) ? catalog.rooms.find((item) => item.id === unit.room_id) : null;
    // An adopted function keeps the addresses and links found in the devices: only its name and room change, so no object picker.
    const adopted = unit.origin === "adopted";
    return { id: unit.id, name: textOr(unit.name, ""), planned: unit.planned === true, adopted, unbound: !adopted && unboundOf(unit), kindName: kind ? kind.name : textOr(unit.template_id, t("Function")), room: room ? room.label : "",
      roomId: isText(unit.room_id) ? unit.room_id : null, areaId: isText(unit.area_id) ? unit.area_id : null, scope: unit.scope === "central" ? "central" : "area",
      roles: ids.map((id) => ({ id, label: label(id), address: textOr(isObject(stored[id]) ? stored[id].address : "", ""), dpt: textOr(isObject(stored[id]) ? stored[id].dpt : "", ""), objects: objectIds(id).length, objectIds: objectIds(id) })),
      pickRoles: adopted ? [] : (kind ? kind.roles : []).map((role) => ({ ...role, objectIds: objectIds(role.id) })) };
  }

  // The form of an edit starts as {name, roomId, roles: {roleId: {address, dpt}}, bindings: {roleId: objectIds}} from the model.
  const editForm = (model) => ({ name: model.name, roomId: model.roomId, roles: Object.fromEntries(model.roles.map((role) => [role.id, { address: role.address, dpt: role.dpt }])),
    bindings: Object.fromEntries(list(model.pickRoles).map((role) => [role.id, [...role.objectIds]])) });

  const sameSet = (a, b) => a.length === b.length && a.every((item) => b.includes(item));

  // Only the roles whose objects changed, each with its whole new list (the server replaces the named roles).
  function changedBindings(form, model) {
    const now = isObject(form.bindings) ? form.bindings : {};
    const changed = list(model.pickRoles).filter((role) => Array.isArray(now[role.id]) && !sameSet(now[role.id].filter(isText), role.objectIds));
    return Object.fromEntries(changed.map((role) => [role.id, now[role.id].filter(isText)]));
  }

  function editBody(form, model) {
    const body = { name: oneLine(form.name) };
    if (isText(form.roomId) && form.roomId !== model.roomId) body.room_id = form.roomId;
    const bindings = changedBindings(form, model);
    if (Object.keys(bindings).length) body.bindings = bindings;
    const addresses = {};
    const dpts = {};
    for (const role of model.roles) {
      const now = isObject(form.roles) && isObject(form.roles[role.id]) ? form.roles[role.id] : {};
      if (isText(now.address) && now.address.trim() !== role.address) addresses[role.id] = now.address.trim();
      if (isText(now.dpt) && now.dpt.trim() !== role.dpt) dpts[role.id] = now.dpt.trim();
    }
    if (Object.keys(addresses).length) body.addresses = addresses;
    if (Object.keys(dpts).length) body.dpts = dpts;
    return body;
  }

  function editProblem(form, model) {
    const body = editBody(form, model);
    if (!body.name) return t("Please enter a name.");
    if (body.name.length > NAME_MAX) return t("The name may be at most {max} characters long.", { max: NAME_MAX });
    const empty = list(model.pickRoles).find((role) => role.required && isObject(form.bindings) && Array.isArray(form.bindings[role.id]) && !form.bindings[role.id].length);
    if (empty) return t("Please select communication objects for “{role}”.", { role: empty.label });
    return body.name === model.name && !body.addresses && !body.dpts && !body.room_id && !body.bindings ? t("There is nothing to change.") : "";
  }

  // The rooms a function may move to; `otherArea` marks a room whose area gets new addresses. None for a function without a room.
  function roomOptions(catalog, model) {
    if (!isObject(model) || model.scope === "central" || !isObject(catalog)) return [];
    return list(catalog.rooms).filter(isObject).map((room) => ({ id: room.id, label: room.label, otherArea: model.adopted !== true && room.areaId !== model.areaId }));
  }

  function editCommitBody(form, model, preview, confirmed, moveConfirmed = false) {
    const asked = list(preview && preview.reservations).map((item) => item.id);
    const body = { ...editBody(form, model), preview_token: isObject(preview) && isText(preview.token) ? preview.token : "", confirmed_reservations: list(confirmed).filter((id) => asked.includes(id)) };
    return isObject(preview) && preview.addressMove && moveConfirmed === true ? { ...body, confirmed_address_move: true } : body;
  }

  // The id of the open plan that holds the planned function (to take it back with draft.remove), or "".
  function planIdOf(drafts, functionId) {
    const found = list(drafts).find((plan) => isObject(plan) && plan.kind === "function" && isObject(plan.function) && plan.function.id === functionId);
    return found && isText(found.id) ? found.id : "";
  }

  // What removing says before it happens: a planned function is only taken back, a saved one leaves the project file at once.
  function removalText(model) {
    const values = { name: model.name };
    if (model.adopted) return t("“{name}” is no longer a function. Its group addresses and links remain, nothing changes on the bus.", values);
    return model.planned ? t("“{name}” is taken out of the change list. It was not in the project yet.", values)
      : t("“{name}” is removed from the project at once, with its group addresses and local links. Nothing changes on the bus.", values);
  }

  const fn = { catalogModel, tradesOf, defaultTrade, objectChoices, dptFits, sidesOf, formProblem, requestBody, commitBody, previewModel, canCommit, failureText, editModel, editForm, editBody, editProblem, editCommitBody, roomOptions, planIdOf, removalText, NAME_MAX };
  if (typeof module === "object" && module.exports) module.exports = fn;
  else globalThis.FunctionNew = fn;
}
