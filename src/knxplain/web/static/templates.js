"use strict";

// Pure part of the room template view of KNXplain (#templates) and of the duplicate panel of the focus view. No DOM, no server
// call: the view models of the template list (templatesModel) and of the function catalog (catalogModel), the table rows of a
// template (functionRows), the room checklist (roomOptions, filterRooms, roomChoices, otherRooms), the size limit (selectionLimit),
// the preview texts (previewSummary) and the request bodies (previewBody, applyBody, duplicateBody, createBody, updateBody).
// Every function never throws and the file also loads in Node (`require`). The DOM part is templates-view.js. The stale-answer guard
// (createSequence) and the room path labels come from matrix.js, which loads before this file.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const M = typeof module === "object" && module.exports ? require("./matrix.js") : globalThis.Matrix;
  const { t, tPlural, locale } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const MAX_PLANS = 60; // the server refuses more planned entries at once (each plan validates the whole project)
  const NAME_MAX = 60; // longest template name the server accepts (room_templates.MAX_NAME)
  const FUNCTION_NAME_MAX = 120; // longest name of a template function (TemplateFunction.name)
  const LIMIT_CODE = "too_many_functions"; // the code of the 422 when more than MAX_PLANS entries are planned
  const limitHint = () => t("Apply the template in smaller groups (right column, at most {max} functions at once).", { max: MAX_PLANS });
  const ROOM_TYPES = new Set(["Room", "Corridor", "Stairway"]); // the space types the server accepts as rooms
  const emptyText = () => t("No room template yet");
  const brokenList = () => t("The room templates could not be read.");
  const brokenCatalog = () => t("The function kinds could not be read.");
  const noKinds = () => t("No function kinds are available.");
  const brokenPreview = () => t("The preview could not be read.");
  const noToken = () => t("The preview contains no approval. Please reload.");
  const nothing = () => t("There is nothing to apply.");
  const staleText = () => t("The project status has changed. Please reload.");
  const failedText = () => t("The request failed.");
  const unnamedFunction = () => t("Unnamed function");
  // The words of the fields a function can deviate in, by the field ids of the server.
  const fieldNames = () => ({ name: t("Name"), room: t("Room"), dpts: t("Data types"), addresses: t("Addresses") });
  const actionNames = () => ({ add: t("create"), remove: t("remove") });

  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const textOr = (value, fallback) => (isText(value) ? value.trim() : fallback);
  const list = (value) => (Array.isArray(value) ? value : []);
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const own = (object, key) => (isObject(object) && Object.prototype.hasOwnProperty.call(object, key) ? object[key] : undefined);
  const textList = (value) => list(value).filter(isText).map((text) => text.trim());
  const count = (value, fallback) => (Number.isInteger(value) && value >= 0 ? value : fallback);
  const whole = (value) => (Number.isFinite(value) && value > 0 ? Math.floor(value) : 0);
  const functionsText = (number) => tPlural("{count} function", "{count} functions", number);
  const unique = (values) => [...new Set(values)];

  // --- template list ---

  function dptList(value) {
    if (!isObject(value)) return [];
    return Object.entries(value).filter(([role, dpt]) => isText(role) && isText(dpt)).map(([role, dpt]) => ({ role, dpt: dpt.trim() }));
  }

  function functionOf(item) {
    return { id: item.id, name: textOr(item.name, unnamedFunction()), templateId: textOr(item.template_id, ""), templateName: textOr(item.template_name, ""),
      trade: Number.isInteger(item.trade) ? item.trade : null, dpts: dptList(item.dpts) };
  }

  // "Abweichung: Name, Datentypen". A known field has its word, any other text stays visible and says it is unknown.
  function overrideText(fields) {
    const names = fieldNames();
    const known = fields.filter((field) => own(names, field)).map((field) => names[field]);
    const odd = fields.filter((field) => !own(names, field)).map((field) => t("“{field}” (unknown)", { field }));
    return known.length || odd.length ? t("Deviation: {fields}", { fields: [...known, ...odd].join(", ") }) : "";
  }

  function appliedOf(item) {
    const overrides = textList(item.overrides);
    return { functionId: textOr(item.function_id, ""), templateFunctionId: textOr(item.template_function_id, ""), function: textOr(item.function, unnamedFunction()), roomId: textOr(item.room_id, ""),
      room: textOr(item.room, textOr(item.room_id, "")), overrides, overrideText: overrideText(overrides) };
  }

  function applicationText(rooms) {
    return rooms.length ? tPlural("applied in {count} room", "applied in {count} rooms", rooms.length) : t("not applied to any room yet");
  }

  function templateOf(item) {
    const functions = list(item.functions).filter((entry) => isObject(entry) && isText(entry.id)).map(functionOf);
    const applied = list(item.applied).filter(isObject).map(appliedOf).filter((entry) => entry.roomId);
    const named = unique(textList(item.rooms));
    const rooms = named.length ? named : unique(applied.map((entry) => entry.roomId)); // `rooms` is the server's list, `applied` the fallback
    return { id: item.id, name: textOr(item.name, t("Unnamed template")), version: Number.isInteger(item.version) && item.version > 0 ? item.version : 1,
      functions, functionCount: functions.length, functionText: functionsText(functions.length),
      applications: count(item.applications, applied.length), rooms, applied, applicationText: applicationText(rooms) };
  }

  function readTemplates(payload) {
    if (!Array.isArray(payload)) return { state: "error", message: brokenList(), templates: [] };
    if (!payload.length) return { state: "empty", message: emptyText(), templates: [] };
    const templates = payload.filter((item) => isObject(item) && isText(item.id)).map(templateOf);
    return templates.length ? { state: "ready", message: "", templates } : { state: "error", message: brokenList(), templates: [] };
  }

  // View model of the answer of GET /api/room-templates. state: "ready" | "empty" (no template yet) | "error".
  function templatesModel(payload) {
    try { return readTemplates(payload); } catch { return { state: "error", message: brokenList(), templates: [] }; }
  }

  // Applied functions with a deviation per room: {roomId: number}, only rooms that have at least one.
  function deviationCounts(template) {
    const counts = new Map();
    for (const entry of list(isObject(template) ? template.applied : [])) {
      if (isObject(entry) && isText(entry.roomId) && list(entry.overrides).length) counts.set(entry.roomId, (counts.get(entry.roomId) || 0) + 1);
    }
    return Object.fromEntries(counts);
  }

  // --- function catalog ---

  function kindOf(item) {
    const roles = list(item.roles).filter((role) => isObject(role) && isText(role.id)).map((role) => ({ id: role.id, label: textOr(role.label, role.id) }));
    return { id: item.id, name: textOr(item.name, item.id), roles };
  }

  const tradeOf = (item) => ({ id: item.id, name: textOr(item.name, t("Trade {id}", { id: item.id })) });

  const unitOf = (item) => ({ id: item.id, name: textOr(item.name, unnamedFunction()), roomId: textOr(item.room_id, ""), templateId: textOr(item.template_id, "") });

  function readCatalog(payload) {
    if (!isObject(payload) || !Array.isArray(payload.templates)) return { state: "error", message: brokenCatalog(), kinds: [], trades: [], units: [] };
    const kinds = payload.templates.filter((item) => isObject(item) && isText(item.id)).map(kindOf);
    const trades = list(payload.trades).filter((item) => isObject(item) && Number.isInteger(item.id)).map(tradeOf);
    const units = list(payload.functions).filter((item) => isObject(item) && isText(item.id)).map(unitOf);
    return { state: kinds.length ? "ready" : "empty", message: kinds.length ? "" : noKinds(), kinds, trades, units };
  }

  // View model of the answer of GET /api/functions/catalog: the function kinds with their roles, the trades and the stored units.
  function catalogModel(payload) {
    try { return readCatalog(payload); } catch { return { state: "error", message: brokenCatalog(), kinds: [], trades: [], units: [] }; }
  }

  const kindById = (catalog, id) => list(isObject(catalog) ? catalog.kinds : []).find((kind) => kind.id === id) || null;

  function tradeText(trade, catalog) {
    if (trade === null) return t("Default trade of the function kind");
    const found = list(isObject(catalog) ? catalog.trades : []).find((item) => item.id === trade);
    return found ? found.name : t("Trade {id}", { id: trade });
  }

  function dptText(dpts, kind) {
    if (!dpts.length) return t("Default data types");
    const roles = kind ? kind.roles : [];
    return dpts.map((entry) => `${(roles.find((role) => role.id === entry.role) || { label: entry.role }).label}: ${entry.dpt}`).join(", ");
  }

  function rowOf(item, catalog) {
    const kind = kindById(catalog, item.templateId);
    return { id: item.id, name: item.name, kindId: item.templateId, kind: (kind && kind.name) || item.templateName || item.templateId || t("Unknown function kind"),
      trade: tradeText(item.trade, catalog), dpts: dptText(item.dpts, kind), objects: kind ? list(kind.roles).map((role) => role.label).filter(Boolean).join(", ") : "" };
  }

  // Table rows of the functions of a template (a model of templatesModel). The readable kind comes from the catalog, else from the
  // list itself, else it is the template id. Trade and data types are named as far as the answers give them.
  function functionRows(template, catalog) {
    try { return list(isObject(template) ? template.functions : []).filter(isObject).map((item) => rowOf(item, catalog)); } catch { return []; }
  }

  const unitInfo = (catalog, id) => list(isObject(catalog) ? catalog.units : []).find((unit) => unit.id === id) || null;

  // Finds the readable label of a role of a plan. templateIdFor(plan) names the function kind of the plan; "" when unknown.
  function roleFinder(catalog, templateIdFor) {
    return (roleId, plan) => {
      const kind = kindById(catalog, typeof templateIdFor === "function" ? templateIdFor(plan) : "");
      const role = kind ? kind.roles.find((item) => item.id === roleId) : null;
      return role ? role.label : "";
    };
  }

  // The role finder for the plans of a template: a plan names its function, the template function of that name gives the kind. Two
  // template functions with the same name are no safe match: the plain role id stays.
  function templateRoleFinder(template, catalog) {
    const functions = list(isObject(template) ? template.functions : []).filter(isObject);
    return roleFinder(catalog, (plan) => {
      const found = isObject(plan) ? functions.filter((item) => item.name === plan.function) : [];
      return found.length === 1 ? found[0].templateId : "";
    });
  }

  // --- rooms ---

  // Only the space types the server accepts as a room (Room, Corridor, Stairway), flat, labelled with the path.
  const roomOptions = (tree) => M.roomOptions(tree).filter((option) => ROOM_TYPES.has(option.type));

  function filterRooms(options, text) {
    const needle = typeof text === "string" ? text.trim().toLocaleLowerCase(locale()) : "";
    return list(options).filter((option) => !needle || option.label.toLocaleLowerCase(locale()).includes(needle));
  }

  const roomLabels = (options) => Object.fromEntries(list(options).filter(isObject).map((option) => [option.id, option.label]));

  // Status line of the room checklist: "3 von 12 Räumen gewählt, 5 sichtbar".
  function selectionStatus(chosen, total, shown) {
    const all = whole(total);
    if (!all) return t("The project has no rooms yet.");
    const visible = whole(shown) || t("none of them");
    return tPlural("{chosen} of {count} room chosen, {visible} visible", "{chosen} of {count} rooms chosen, {visible} visible", all, { chosen: whole(chosen), visible });
  }

  const otherRooms = (options, ownRoomId) => list(options).filter((option) => !isText(ownRoomId) || option.id !== ownRoomId);

  function roomHint(entries) {
    if (!entries.length) return "";
    const deviating = entries.filter((entry) => entry.overrides.length).length;
    const functions = functionsText(entries.length);
    return deviating ? t("already applied: {functions}, {deviating} with deviation", { functions, deviating }) : t("already applied: {functions}", { functions });
  }

  // The rows of the room checklist (after the text filter) with what a room already has from this template.
  function roomChoices(options, template, filter) {
    const applied = list(isObject(template) ? template.applied : []);
    return filterRooms(options, filter).map((option) => ({ id: option.id, label: option.label, hint: roomHint(applied.filter((entry) => entry.roomId === option.id)) }));
  }

  // The template functions a room still lacks, from the applied entries the list brings (`templateFunctionId`). An entry without that id
  // (older server) counts as one present function. A retired function (removed from the template) hides nothing.
  function pendingForRoom(template, entries) {
    const present = new Set(entries.map((entry) => entry.templateFunctionId).filter(Boolean));
    const unknown = entries.filter((entry) => !entry.templateFunctionId).length;
    const missing = list(template.functions).filter((item) => isObject(item) && !present.has(item.id)).length;
    return Math.max(0, missing - unknown);
  }

  // Room x function pairs the preview would still create for the chosen rooms (a model of templatesModel). Pairs that exist count 0.
  // Removals are unknown here: the server plans them.
  function pendingPairs(template, rooms) {
    try {
      if (!isObject(template)) return 0;
      const applied = list(template.applied).filter(isObject);
      return roomIds(rooms).reduce((sum, id) => sum + pendingForRoom(template, applied.filter((entry) => entry.roomId === id)), 0);
    } catch { return 0; }
  }

  // The estimate of the functions still to be created against the maximum of the server. It only stops the obvious case before a
  // request (over the maximum); below it the server counts the planned entries (adds and removals) and decides. Exactly the maximum is allowed.
  function selectionLimit(roomCount, pending, max) {
    const rooms = whole(roomCount);
    const todo = whole(pending);
    const limit = whole(max) || MAX_PLANS;
    const over = todo > limit;
    const roomsText = tPlural("{count} room", "{count} rooms", rooms);
    const todoText = tPlural("{count} function still to create", "{count} functions still to create", todo);
    const text = rooms === 0 ? t("No room chosen yet.")
      : over ? t("{rooms}, {todo}: at most {max} functions at once.", { rooms: roomsText, todo: todoText, max: limit })
        : t("{todo} of at most {max} at once.", { todo: todoText, max: limit });
    return { rooms, pending: todo, max: limit, over, allowed: rooms > 0 && !over, text };
  }

  // --- preview ---

  const failedSummary = (message) => ({ state: "error", message, canApply: false, counts: { functions: 0, addresses: 0, removals: 0, conflicts: 0 }, countsText: "",
    conflicts: [], notes: [], rooms: [], planCount: 0, token: "", bindings: {}, emptyText: "" });

  function objectText(id, objects) {
    const info = own(objects, id);
    return (isObject(info) && [info.device, info.name].filter(isText).map((text) => text.trim()).join(" · ")) || id;
  }

  function roleLabelOf(options, role, plan) {
    try { return (typeof options.roleLabel === "function" && options.roleLabel(role, plan)) || role; } catch { return role; }
  }

  function bindingLines(plan, objects, options) {
    const bindings = isObject(plan.bindings) ? plan.bindings : {};
    return Object.entries(bindings).map(([role, ids]) => ({ role, label: roleLabelOf(options, role, plan),
      objects: textList(ids).map((id) => objectText(id, objects)) }));
  }

  function addressText(addresses) {
    if (!addresses.length) return "";
    return tPlural("Group address {addresses}", "Group addresses {addresses}", addresses.length, { addresses: addresses.join(", ") });
  }

  function actionText(action) {
    const known = typeof action === "string" ? own(actionNames(), action) : undefined;
    return known || (isText(action) ? t("Action “{action}” unknown", { action: action.trim() }) : t("Action unknown"));
  }

  function entryOf(plan, objects, options) {
    return { action: textOr(plan.action, ""), actionText: actionText(plan.action), function: textOr(plan.function, unnamedFunction()),
      addressText: addressText(textList(plan.addresses)), warnings: textList(plan.warnings), errors: textList(plan.errors), bindings: bindingLines(plan, objects, options) };
  }

  function deviationText(number) {
    if (!number) return "";
    return tPlural("{count} deviation in this room remains", "{count} deviations in this room remain", number);
  }

  // The plans grouped per room in the order of the answer, each room with its name (the path when the caller knows it).
  function roomGroups(plans, objects, options) {
    const groups = new Map();
    for (const plan of plans) {
      const roomId = textOr(plan.room_id, "");
      if (!groups.has(roomId)) {
        const label = textOr(own(options.roomLabels, roomId), textOr(plan.room, roomId || t("Unknown room")));
        groups.set(roomId, { roomId, room: label, entries: [], deviationText: deviationText(count(own(options.deviations, roomId), 0)) });
      }
      groups.get(roomId).entries.push(entryOf(plan, objects, options));
    }
    return [...groups.values()];
  }

  function countsOf(raw, plans, conflicts) {
    const adds = plans.filter((plan) => plan.action === "add").length;
    const removes = plans.filter((plan) => plan.action === "remove").length;
    const addresses = plans.reduce((sum, plan) => sum + textList(plan.addresses).length, 0);
    return { functions: count(raw.functions, adds), addresses: count(raw.addresses, addresses), removals: count(raw.removals, removes), conflicts: conflicts.length };
  }

  function countsText(counts) {
    const base = [functionsText(counts.functions), tPlural("{count} group address", "{count} group addresses", counts.addresses),
      tPlural("{count} conflict", "{count} conflicts", counts.conflicts)].join(", ");
    return counts.removals ? t("{base}, {count} to remove", { base, count: counts.removals }) : base;
  }

  function readSummary(raw, options) {
    if (!isObject(raw)) return failedSummary(brokenPreview());
    const token = textOr(raw.preview_token, "");
    if (!token) return failedSummary(noToken());
    const plans = list(raw.plans).filter(isObject);
    const objects = isObject(raw.objects) ? raw.objects : {};
    const conflicts = textList(raw.conflicts);
    const counts = countsOf(raw, plans, conflicts);
    return { state: "ready", message: "", canApply: plans.length > 0, counts, countsText: countsText(counts), conflicts, notes: textList(raw.notes),
      rooms: roomGroups(plans, objects, options), planCount: plans.length, token, bindings: isObject(raw.bindings) ? raw.bindings : {}, emptyText: plans.length ? "" : nothing() };
  }

  // Texts of the answer of a preview (room-templates.preview or functions.duplicate.preview): counts, conflicts, notes and the
  // plans per room with the suggested objects by their display names. options: {roomLabels: {id: path}, deviations: {roomId: n},
  // roleLabel(roleId, plan)}, all optional. state: "ready" | "error".
  function previewSummary(raw, options) {
    try { return readSummary(raw, isObject(options) ? options : {}); } catch { return failedSummary(brokenPreview()); }
  }

  const canApply = (summary) => isObject(summary) && summary.state === "ready" && summary.canApply === true && isText(summary.token);

  // "20 Funktionen vorgemerkt" after a commit, with the removals when there were some.
  function commitText(summary) {
    const counts = isObject(summary) && isObject(summary.counts) ? summary.counts : null;
    if (!counts) return t("Change planned");
    const added = count(counts.functions, 0);
    const removed = count(counts.removals, 0);
    if (!removed) return t("{functions} planned", { functions: functionsText(added) });
    if (!added) return t("{functions} planned for removal", { functions: functionsText(removed) });
    return t("{functions} planned, {removed} planned for removal", { functions: functionsText(added), removed });
  }

  // --- request bodies ---

  const roomIds = (rooms) => unique((rooms instanceof Set ? [...rooms] : list(rooms)).filter(isText));
  const clone = (value) => JSON.parse(JSON.stringify(value));

  const previewBody = (rooms) => ({ room_ids: roomIds(rooms) });

  // The commit sends exactly what the preview showed: the rooms, its objects (bindings) and its token. Nothing without a usable
  // preview, and the objects are a copy so later changes never alter what was previewed.
  function applyBody(templateId, rooms, summary) {
    const ids = roomIds(rooms);
    if (!isText(templateId) || !ids.length || !canApply(summary)) return null;
    return { template_id: templateId, room_ids: ids, bindings: clone(summary.bindings), preview_token: summary.token };
  }

  function duplicateBody(functionId, rooms, summary) {
    const ids = roomIds(rooms);
    if (!isText(functionId) || !ids.length || !canApply(summary)) return null;
    return { function_id: functionId, room_ids: ids, bindings: clone(summary.bindings), preview_token: summary.token };
  }

  function createBody(name) {
    return isText(name) ? { name: name.trim(), functions: [] } : null;
  }

  // The stored function again with its trade and data types: an update replaces the whole list, a field left out would be lost.
  const keepFunction = (item) => ({ id: item.id, template_id: item.templateId, name: item.name, trade: item.trade,
    dpts: Object.fromEntries(list(item.dpts).map((entry) => [entry.role, entry.dpt])) });

  function changedFunctions(template, change) {
    let functions = list(template.functions).filter(isObject).map(keepFunction);
    if (isText(change.removeId)) functions = functions.filter((item) => item.id !== change.removeId);
    if (!isObject(change.add)) return functions;
    if (!isText(change.add.template_id) || !isText(change.add.name)) return null;
    const added = { template_id: change.add.template_id.trim(), name: change.add.name.trim() };
    if (Number.isInteger(change.add.trade)) added.trade = change.add.trade; // a Gewerk of the project; without it the kind's own is used
    return [...functions, added];
  }

  // Body of room-templates.update for a change {name?, add?: {template_id, name, trade?}, removeId?}. null when the change is unusable.
  function updateBody(template, change) {
    if (!isObject(template) || !isText(template.id) || !isObject(change)) return null;
    const name = change.name === undefined ? template.name : change.name;
    const functions = isText(name) ? changedFunctions(template, change) : null;
    return functions ? { name: name.trim(), functions, version: template.version } : null;
  }

  // Text of a failed call (the answer of Kit.api, errors already through Api.normalizeError). 409 (stale) and 422 (the server
  // refused the preview) mean the page shows old data: reload. Anything that is no text falls back to `fallback`.
  function failureNotice(result, fallback) {
    const status = isObject(result) && Number.isInteger(result.status) ? result.status : 0;
    const message = isObject(result) && isObject(result.error) ? textOr(result.error.message, "") : "";
    const code = isObject(result) && isObject(result.error) ? result.error.code : "";
    const hint = status === 422 && code === LIMIT_CODE ? limitHint() : "";
    return { text: message || (status === 409 ? staleText() : textOr(fallback, failedText())), reload: status === 409 || status === 422, hint };
  }

  const templates = { templatesModel, catalogModel, functionRows, roomOptions, roomChoices, roomLabels, filterRooms, otherRooms, unitInfo, roleFinder,
    templateRoleFinder, pendingPairs, selectionLimit, selectionStatus, previewBody, previewSummary, applyBody, duplicateBody, canApply, commitText, createBody, updateBody,
    failureNotice, deviationCounts, MAX_PLANS, NAME_MAX, FUNCTION_NAME_MAX };
  if (typeof module === "object" && module.exports) module.exports = templates;
  else globalThis.Templates = templates;
}
