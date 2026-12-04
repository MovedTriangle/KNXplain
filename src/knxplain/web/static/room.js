"use strict";

// Pure part of the room view (#rooms), the start of a project: the room tree on the left and, for one room, its functions, the functions
// KNXplain proposes for the links it found in the devices, the devices and the open changes. No DOM, no server call. Every function never
// throws and the file also loads in Node (`require`). The DOM part is room-view.js. The server stays the judge of every rule.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const NO_ROOM = "";
  const SEPARATOR = " › ";

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const textOr = (value, fallback) => (isText(value) ? value.trim() : fallback);
  const list = (value) => (Array.isArray(value) ? value : []);
  const objects = (value) => list(value).filter(isObject);
  const oneLine = (value) => (typeof value === "string" ? value.split(/\s+/).filter(Boolean).join(" ") : "");
  const spaceOf = (value) => (isText(value) ? value : NO_ROOM);

  // --- the tree ---

  // `ancestors` are the ids of the spaces above (a space without id has none and hides nothing).
  function walk(nodes, depth, parents, ancestors, out) {
    for (const node of objects(nodes)) {
      const path = [...parents, textOr(node.name, t("No name"))];
      const own = isText(node.id);
      if (own) out.push({ id: node.id, name: path[path.length - 1], type: textOr(node.type, ""), depth, path, ancestors });
      walk(node.spaces, depth + 1, path, own ? [...ancestors, node.id] : ancestors, out);
    }
    return out;
  }

  const spaces = (project) => (isObject(project) && Array.isArray(project.tree) ? walk(project.tree, 0, [], [], []) : null);
  const countBy = (items, key) => items.reduce((counts, item) => counts.set(key(item), (counts.get(key(item)) || 0) + 1), new Map());

  // The spaces of project.get as flat rows (depth first) with what lies in each, and a last row "Ohne Raum" (id ""). `devices` is
  // devices.list, `functions` functions.list, `adoption` functions.adoption. Never throws; an odd project gives no rows.
  function roomTree(project, devices, functions, adoption) {
    const rows = spaces(project);
    if (!rows) return [];
    const known = new Set(rows.map((row) => row.id));
    const place = (id) => (known.has(spaceOf(id)) ? spaceOf(id) : NO_ROOM);
    const deviceCount = countBy(objects(devices), (d) => place(d.space_id));
    const functionCount = countBy(objects(functions), (f) => place(f.room_id));
    const proposalCount = countBy(objects(isObject(adoption) ? adoption.proposals : null), (p) => place(p.room_id));
    const counts = (id) => ({ deviceCount: deviceCount.get(id) || 0, functionCount: functionCount.get(id) || 0, proposalCount: proposalCount.get(id) || 0 });
    const parents = new Set(rows.flatMap((row) => row.ancestors.slice(-1)));
    return [...rows.map((row) => ({ id: row.id, name: row.name, type: row.type, depth: row.depth, ancestors: row.ancestors, hasChildren: parents.has(row.id), ...counts(row.id) })),
      { id: NO_ROOM, name: t("No room"), type: "", depth: 0, ancestors: [], hasChildren: false, ...counts(NO_ROOM) }];
  }

  // The rows a reader sees when the spaces in `collapsed` (a Set of ids) are closed: nothing below a closed space. Each row says whether it
  // is open (`expanded`, null without children) and, when closed, how many proposals lie hidden below it (`hiddenProposals`). Never throws.
  function visibleRows(rows, collapsed) {
    const closed = collapsed instanceof Set ? collapsed : new Set();
    const all = objects(rows);
    const below = (id) => all.filter((row) => list(row.ancestors).includes(id)).reduce((sum, row) => sum + (Number(row.proposalCount) || 0), 0);
    return all.filter((row) => !list(row.ancestors).some((id) => closed.has(id))).map((row) => ({ ...row,
      expanded: row.hasChildren === true ? !closed.has(row.id) : null, hiddenProposals: row.hasChildren === true && closed.has(row.id) ? below(row.id) : 0 }));
  }

  // The closed spaces without the ones above `spaceId`: the chosen room is always visible.
  function openTo(collapsed, rows, spaceId) {
    const row = objects(rows).find((item) => item.id === spaceId);
    const next = new Set(collapsed instanceof Set ? collapsed : []);
    for (const id of row ? list(row.ancestors) : []) next.delete(id);
    return next;
  }

  // First visit (nothing stored yet): every space below the top level with children starts closed, so the building shows its floors only.
  function firstCollapsed(rows) {
    return new Set(objects(rows).filter((row) => row.hasChildren === true && row.depth >= 1).map((row) => row.id));
  }

  // The space a visit without a room opens: the last one seen (`saved`) when it still exists, else the building. Never throws.
  function startSpace(rows, saved) {
    const all = objects(rows);
    if (typeof saved === "string" && all.some((row) => row.id === saved)) return saved;
    return (all.find((row) => row.type === "Building") || all[0] || { id: NO_ROOM }).id;
  }

  // --- one room ---

  const inRoom = (spaceId, known) => (id) => (known.has(spaceOf(id)) ? spaceOf(id) : NO_ROOM) === spaceId;

  function functionItems(functions, here) {
    return objects(functions).filter((f) => isText(f.id) && here(f.room_id)).map((f) => ({ id: f.id, name: textOr(f.name, t("Function")),
      href: `#functions/${encodeURIComponent(f.id)}`, origin: f.origin === "adopted" ? "adopted" : "planned", pending: f.planned === true }));
  }

  function proposalItems(adoption, here) {
    const roles = (proposal) => Object.entries(isObject(proposal.roles) ? proposal.roles : {}).filter(([, b]) => isObject(b) && isText(b.address)).map(([role, b]) => ({ role, address: b.address }));
    return objects(isObject(adoption) ? adoption.proposals : null).filter((p) => isText(p.key) && here(p.room_id))
      .map((p) => ({ key: p.key, name: textOr(p.name, "Funktion"), roomId: isText(p.room_id) ? p.room_id : null, roles: roles(p) }));
  }

  function editsByDevice(configurations) {
    return new Map(objects(configurations).filter((c) => isText(c.device)).map((c) => [c.device, Number.isInteger(c.edits) && c.edits > 0 ? c.edits : 0]));
  }

  function deviceItems(devices, here, edits) {
    return objects(devices).filter((d) => isText(d.id) && here(d.space_id)).map((d) => ({ id: d.id, name: textOr(d.name, textOr(d.address, t("Device"))),
      address: textOr(d.address, ""), href: `#parameters/${encodeURIComponent(d.id)}`, changed: edits.has(d.id) }));
  }

  function linkItems(adoption, here, names) {
    return objects(isObject(adoption) ? adoption.existing_links : null).filter((link) => isText(link.address) && here(link.space_id))
      .map((link) => ({ address: link.address, devices: list(link.participants).filter(isText).map((id) => names.get(id) || id) }));
  }

  function changeCounts(plans, configurations, deviceIds, spaceId) {
    const planCount = objects(plans).filter((plan) => isObject(plan.function) && spaceOf(plan.function.room_id) === spaceId && spaceId !== NO_ROOM).length;
    const parameters = [...editsByDevice(configurations)].filter(([device]) => deviceIds.has(device)).reduce((sum, [, count]) => sum + count, 0);
    return { plans: planCount, parameters };
  }

  // What the room `spaceId` ("" = without room) holds. `data` is {project, functions, devices, adoption, plans, configurations}, the
  // answers of project.get, functions.list, devices.list, functions.adoption, draft.list and configuration-draft.summary. Never throws.
  function roomModel(spaceId, data) {
    const d = isObject(data) ? data : {};
    const rows = spaces(d.project);
    const id = spaceOf(spaceId);
    const empty = { functions: [], proposals: [], devices: [], existingLinks: [], changes: { plans: 0, parameters: 0 }, newFunctionHref: "#functions/new" };
    if (!rows) return { state: "error", title: t("No room"), message: t("The rooms could not be read."), ...empty };
    const row = rows.find((item) => item.id === id);
    if (id !== NO_ROOM && !row) return { state: "error", title: t("No room"), message: t("This room no longer exists."), ...empty };
    const here = inRoom(id, new Set(rows.map((item) => item.id)));
    const devices = deviceItems(d.devices, here, editsByDevice(d.configurations));
    const names = new Map(objects(d.devices).filter((x) => isText(x.id)).map((x) => [x.id, textOr(x.name, x.id)]));
    const model = { functions: functionItems(d.functions, here), proposals: proposalItems(d.adoption, here), devices,
      existingLinks: linkItems(d.adoption, here, names), changes: changeCounts(d.plans, d.configurations, new Set(devices.map((x) => x.id)), id),
      newFunctionHref: id ? `#functions/new/${encodeURIComponent(id)}` : "#functions/new" };
    const filled = model.functions.length || model.proposals.length || model.devices.length || model.existingLinks.length;
    return { state: filled ? "ready" : "empty", title: row ? row.path.join(SEPARATOR) : t("No room"), message: "", ...model };
  }

  // --- choices: the room of a proposal, the place of a device ---

  const ROOM_TYPES = new Set(["Room", "Corridor", "Stairway"]);

  // [{id, label}] with the path as label: only rooms (`roomsOnly`, for a function) or every space with an id (for a device).
  function placeOptions(project, roomsOnly) {
    return (spaces(project) || []).filter((row) => !roomsOnly || ROOM_TYPES.has(row.type)).map((row) => ({ id: row.id, label: row.path.join(SEPARATOR) }));
  }

  const moveBody = (spaceId) => ({ space_id: isText(spaceId) ? spaceId : null });

  // --- adopt ---

  // The body of functions.adopt: only the picked proposals, each with its (edited) name and room. `picks` is [{key, name, roomId, picked}].
  function adoptBody(digest, picks) {
    const accepted = objects(picks).filter((pick) => pick.picked === true && isText(pick.key))
      .map((pick) => ({ key: pick.key, name: oneLine(pick.name), room_id: isText(pick.roomId) ? pick.roomId : null }));
    return { digest: isText(digest) ? digest : "", accepted };
  }

  // Why adoption cannot run, or "".
  function adoptProblem(picks) {
    const chosen = objects(picks).filter((pick) => pick.picked === true);
    if (!chosen.length) return t("Please select at least one proposal.");
    return chosen.some((pick) => !oneLine(pick.name)) ? t("Each selected proposal needs a name.") : "";
  }

  function failureText(result) {
    const message = isObject(result) && isObject(result.error) ? textOr(result.error.message, "") : "";
    if (message) return message;
    return isObject(result) && result.status === 409 ? t("The project is read-only or a job is running.") : t("The request failed.");
  }

  const room = { NO_ROOM, roomTree, visibleRows, openTo, firstCollapsed, startSpace, roomModel, placeOptions, moveBody, adoptBody, adoptProblem, failureText };
  if (typeof module === "object" && module.exports) module.exports = room;
  else globalThis.Room = room;
}
