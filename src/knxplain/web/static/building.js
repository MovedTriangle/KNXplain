"use strict";

// Pure part of the building view (#building: floors, rooms and so on, add, rename, remove) of KNXplain. No DOM, no server call. Every
// function never throws and the file also loads in Node (`require`). The DOM part is building-view.js (the room view with its devices is
// room.js and room-view.js). The server stays the judge of every rule (what may lie in what,
// no empty names, no duplicates, only an empty space can go); here only what is obviously wrong is caught before the call.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t, tPlural } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const NAME_MAX = 120; // editing.MAX_NAME_LENGTH
  const SEPARATOR = " › ";

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const textOr = (value, fallback) => (isText(value) ? value.trim() : fallback);
  const list = (value) => (Array.isArray(value) ? value : []);
  const oneLine = (value) => (typeof value === "string" ? value.split(/\s+/).filter(Boolean).join(" ") : "");
  const plural = (count, one, many) => `${count} ${count === 1 ? one : many}`;

  // --- the types ---

  // The answer of space-types.get as {labels, top, children}. Never throws; an odd answer gives empty rules (nothing can be added).
  function typesModel(payload) {
    const data = isObject(payload) ? payload : {};
    const labels = isObject(data.labels) ? data.labels : {};
    const children = isObject(data.children) ? data.children : {};
    return { labels, top: list(data.top_level).filter(isText), children: Object.fromEntries(Object.entries(children).map(([type, kinds]) => [type, list(kinds).filter(isText)])) };
  }

  const labelOf = (types, type) => textOr(types.labels[type], textOr(type, t("Entry")));
  const choices = (types, kinds) => kinds.map((type) => ({ type, label: labelOf(types, type) }));

  // --- the tree ---

  function walk(nodes, depth, parents, types, out) {
    for (const node of list(nodes)) {
      if (!isObject(node)) continue;
      const path = [...parents, textOr(node.name, t("No name"))];
      const ownDevices = list(node.devices).filter(isText);
      const inner = list(node.spaces).filter(isObject);
      out.push({ id: isText(node.id) ? node.id : null, name: path[path.length - 1], type: textOr(node.type, ""), typeLabel: labelOf(types, node.type), depth, path, pathText: path.join(SEPARATOR),
        deviceIds: ownDevices, children: inner.length, editable: isText(node.id), childTypes: choices(types, types.children[node.type] || []) });
      walk(inner, depth + 1, path, types, out);
    }
    return out;
  }

  // The tree of project.get as flat rows (depth first, with depth for the indent). Never throws.
  function treeRows(project, typesPayload) {
    const types = typesModel(typesPayload);
    if (!isObject(project) || !Array.isArray(project.tree)) return { state: "error", message: t("The building could not be read."), rows: [], topTypes: choices(types, types.top) };
    const rows = walk(project.tree, 0, [], types, []);
    return { state: rows.length ? "ready" : "empty", message: rows.length ? "" : t("No building created yet."), rows, topTypes: choices(types, types.top) };
  }

  // --- add, rename, remove ---

  const nameProblem = (name) => (!oneLine(name) ? t("Please enter a name.") : oneLine(name).length > NAME_MAX ? t("The name may be at most {max} characters long.", { max: NAME_MAX }) : "");

  const createProblem = (name, type) => (!isText(type) ? t("Please choose a type.") : nameProblem(name));
  const createBody = (parentId, name, type) => ({ parent_id: isText(parentId) ? parentId : null, name: oneLine(name), type });
  const renameProblem = (name, current) => nameProblem(name) || (oneLine(name) === oneLine(current) ? t("There is nothing to change.") : "");
  const renameBody = (name) => ({ name: oneLine(name) });

  // Why a space cannot be removed right now, or "" (the server also refuses a space that functions use).
  function removeBlocker(row) {
    if (!row || !row.editable) return t("This entry has no ID and cannot be changed here.");
    const parts = [row.deviceIds.length ? tPlural("{count} device", "{count} devices", row.deviceIds.length) : "", row.children ? tPlural("{count} subelement", "{count} subelements", row.children) : ""].filter(Boolean);
    return parts.length ? t("Not empty: {items}. Move or remove first.", { items: parts.join(" and ") }) : "";
  }

  // Where a row may move (spaces.rename with parent_id): every editable row whose type takes it, never the row itself, never below
  // itself, never where it already lies. [{id, label}] with the full path as the label. The server checks the same.
  function moveTargets(rows, row) {
    if (!Array.isArray(rows) || !isObject(row) || !isText(row.id) || !Array.isArray(row.path)) return [];
    const below = (target) => target.path.length > row.path.length && row.path.every((part, index) => target.path[index] === part);
    const here = row.path.slice(0, -1).join(SEPARATOR);
    return rows.filter((target) => isObject(target) && target.editable && target.id !== row.id && Array.isArray(target.path) && !below(target)
      && target.pathText !== here && Array.isArray(target.childTypes) && target.childTypes.some((choice) => choice.type === row.type))
      .map((target) => ({ id: target.id, label: target.pathText }));
  }

  const moveBody = (parentId) => ({ parent_id: isText(parentId) ? parentId : "" });

  // Drag and drop: may the dragged row (sourceId) drop on the row targetId? The same rule as moveTargets, so both ways agree.
  function canDrop(rows, sourceId, targetId) {
    const source = Array.isArray(rows) ? rows.find((row) => isObject(row) && row.id === sourceId) : null;
    return Boolean(source) && moveTargets(rows, source).some((target) => target.id === targetId);
  }

  // Dropping anywhere inside an open space: the row under the pointer (overId) or, when it cannot take the dragged row, the nearest
  // space above it that can (a room dropped on another room lands in their floor). The id of that space, or null.
  function dropTargetFor(rows, sourceId, overId) {
    if (!Array.isArray(rows)) return null;
    const over = rows.find((row) => isObject(row) && row.id === overId);
    if (!over || !Array.isArray(over.path)) return null;
    const above = rows.filter((row) => isObject(row) && Array.isArray(row.path) && row.path.length <= over.path.length
      && row.path.every((part, index) => over.path[index] === part)).sort((a, b) => b.path.length - a.path.length);
    const fitting = above.find((row) => canDrop(rows, sourceId, row.id));
    return fitting ? fitting.id : null;
  }

  // The rows of a space and everything inside it: the area the drop marks while dragging.
  function areaOf(rows, id) {
    const space = Array.isArray(rows) ? rows.find((row) => isObject(row) && row.id === id) : null;
    if (!space || !Array.isArray(space.path)) return [];
    return rows.filter((row) => isObject(row) && Array.isArray(row.path) && row.path.length >= space.path.length
      && space.path.every((part, index) => row.path[index] === part)).map((row) => row.id).filter(isText);
  }

  // The count line under the tree: "2 Etagen" style is not needed, only the number of spaces and the devices without a room.
  const summary = (rows) => tPlural("{count} entry", "{count} entries", rows.length);

  function failureText(result) {
    const message = isObject(result) && isObject(result.error) ? textOr(result.error.message, "") : "";
    if (message) return message;
    return isObject(result) && result.status === 409 ? t("The project is read-only or a job is running.") : t("The request failed.");
  }

  const building = { typesModel, treeRows, createProblem, createBody, renameProblem, renameBody, moveTargets, moveBody, canDrop, dropTargetFor, areaOf, removeBlocker, summary, failureText, NAME_MAX };
  if (typeof module === "object" && module.exports) module.exports = building;
  else globalThis.Building = building;
}
