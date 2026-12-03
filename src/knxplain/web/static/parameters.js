"use strict";

// Pure part of the device parameter view of KNXplain (#parameters, board 2, read only). No DOM, no server call: the view model of
// the answer of GET /api/devices/{address}/parameters/search (parametersModel, hitView), the status and note texts, the group tree
// of the left column (groupTree, hasGroup; the server filters by group), the request parameters (searchUrlParams), the device chooser
// (deviceChoices) and the failure text (failureText). Every function never throws and the file also loads in Node (`require`).
// The DOM part is parameters-view.js. The folding of text for filters comes from palette.js, the stale-answer guard from matrix.js.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const P = typeof module === "object" && module.exports ? require("./palette.js") : globalThis.Palette;
  const { t, tPlural, locale } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const QUERY_MAX = 80; // longest search text the server accepts (parameter_search.MAX_QUERY)
  const PATH_SEPARATOR = " › ";
  const defaultPath = () => t("General"); // the display text of the server's group id "general" of a parameter the manufacturer never places
  const unnamed = () => t("Unnamed parameter");
  // The source words are ids of the server (keys); only their display is translated.
  const sourceNames = () => ({ gerät: t("Read from the device"), abgeleitet: t("Derived from read values"), standard: t("Manufacturer default"), // i18n-ok: server ids
    ohne_wirkung: t("Manufacturer default, no effect on the device"), inaktiv: t("Inactive in the device"), entwurf: t("Draft") });
  const unknownSource = () => t("Source unknown");
  const broken = () => t("The parameters could not be read.");
  const failed = () => t("The parameters could not be loaded.");
  const staleText = () => t("The project status has changed. Please reload.");
  const noStandard = () => t("none given");
  const localText = () => t("Local: saved only in the project");
  const emptyValue = () => t("empty");
  const hasOwn = (object, key) => Object.prototype.hasOwnProperty.call(object, key);

  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const textOr = (value, fallback) => (isText(value) ? value.trim() : fallback);
  const list = (value) => (Array.isArray(value) ? value : []);
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const whole = (value, fallback = 0) => (Number.isInteger(value) && value >= 0 ? value : fallback);
  const textList = (value) => list(value).filter(isText).map((text) => text.trim());
  const fold = (value) => (P && typeof P.foldText === "function" ? P.foldText(value) : String(value || "").toLowerCase());
  const pathOf = (value) => { const parts = textList(value); return parts.length ? parts : [defaultPath()]; };
  const sameKey = (path) => JSON.stringify(path);

  // --- hits ---

  function sourceText(source) {
    const names = sourceNames();
    return typeof source === "string" && hasOwn(names, source) ? names[source] : unknownSource();
  }

  function knownSource(source) {
    return typeof source === "string" && hasOwn(sourceNames(), source) ? source : "unknown";
  }

  const CONTROLS = { enum: "select", integer: "number", float: "number", duration: "number", text: "text" };

  // How a hit is edited (the field `edit` of the answer): a select for an enum with options, a number field for numbers, a text field for text.
  // null for a hit that cannot be edited or whose description is incomplete: the view shows it without a field.
  function editView(edit) {
    if (!isObject(edit) || typeof edit.raw !== "string" || !Object.prototype.hasOwnProperty.call(CONTROLS, edit.kind)) return null;
    const control = CONTROLS[edit.kind];
    const options = list(edit.options).filter((o) => isObject(o) && typeof o.value === "string").map((o) => ({ value: o.value, text: textOr(o.text, o.value) }));
    if (control === "select" && !options.length) return null;
    const [min, max] = [textOr(edit.min, ""), textOr(edit.max, "")];
    return { control, kind: edit.kind, raw: edit.raw, options: control === "select" ? options : [], min, max, hint: control === "number" && min && max ? t("from {min} to {max}", { min, max }) : "" };
  }

  // View of one hit. Odd input still gives a printable view (no "undefined", no "[object Object]").
  function hitView(item) {
    const hit = isObject(item) ? item : {};
    const path = pathOf(hit.path);
    const std = typeof hit.std === "string" ? hit.std : "";
    const value = typeof hit.value === "string" ? hit.value : "";
    const visible = hit.visible !== false;
    const local = hit.local === true;
    const edit = editView(hit.edit);
    const defaultRaw = typeof hit.default_raw === "string" ? hit.default_raw : "";
    return { defaultRaw, resettable: hit.changed === true && Boolean(edit) && defaultRaw !== "", local, localText: local ? localText() : "", discardable: knownSource(hit.source) === "entwurf", id: textOr(hit.id, ""), path, pathText: path.join(PATH_SEPARATOR), label: textOr(hit.label, unnamed()),
      stdText: t("Default: {value}", { value: std.trim() ? std : noStandard() }), valueText: t("Value: {value}", { value: value.trim() ? value : emptyValue() }),
      changed: hit.changed === true, changedText: hit.changed === true ? t("changed") : "", source: knownSource(hit.source),
      sourceText: sourceText(hit.source), visible, hiddenText: visible ? "" : t("Not relevant for the current selection"), edit };
  }

  // The number of distinct path depths among the hits: the "M Ebenen" of the status text.
  function levelCount(hits) {
    return new Set(list(hits).filter((hit) => isObject(hit) && Array.isArray(hit.path)).map((hit) => hit.path.length)).size;
  }

  function statusText(total, levels, hidden, truncated, scope) {
    const count = whole(total);
    const depth = Math.max(whole(levels), 1);
    const levelsText = tPlural("{count} level", "{count} levels", depth);
    const base = count ? tPlural("{count} hit in {levels}", "{count} hits in {levels}", count, { levels: levelsText }) : t("No hits");
    const parts = [isText(scope) ? t("{base} in “{scope}”", { base, scope: scope.trim() }) : base];
    if (whole(hidden)) parts.push(t("{count} hidden", { count: whole(hidden) }));
    if (truncated === true) parts.push(t("List shortened"));
    return parts.join(" · ");
  }

  function truncationText(shown, total) {
    const [few, all] = [whole(shown, -1), whole(total, -1)];
    return few >= 0 && all > few ? t("Showing {shown} of {total}. Narrow the search.", { shown: few, total: all }) : "";
  }

  function hiddenNote(hidden) {
    if (!hidden) return "";
    return tPlural("{count} more parameter hidden because the current selection does not need it.",
      "{count} more parameters hidden because the current selection does not need them.", hidden);
  }

  // --- groups of the tree ---

  // A group of the answer: `ids` (path_ids) are the key, `path` the texts shown. Without ids it is no group; texts that do not fit
  // the ids are replaced by the ids, so a node always has a label. Reads its own result again too (the view passes model.groups).
  function readGroups(groups) {
    return list(groups).filter(isObject).map((group) => {
      const ids = textList(Array.isArray(group.path_ids) ? group.path_ids : group.ids);
      const labels = textList(group.path);
      return { path: labels.length === ids.length ? labels : ids, ids, count: whole(group.count), changed: whole(group.changed) };
    }).filter((group) => group.ids.length > 0);
  }

  function node(label, path, count, changed, children) {
    const changedText = changed ? t("{count} changed", { count: changed }) : "";
    const facts = [label, tPlural("{count} parameter", "{count} parameters", count), ...(changed ? [changedText] : [])];
    return { label, path, count, changed, badge: changedText, ariaLabel: facts.join(", "), children };
  }

  function addToLevel(levels, group) {
    const first = group.ids[0];
    const top = levels.get(first) || { label: group.path[0], count: 0, changed: 0, kids: [] };
    top.count += group.count;
    top.changed += group.changed;
    if (group.ids.length > 1) top.kids.push(group);
    levels.set(first, top);
  }

  // The tree: the device as root, below it the first path level (summed over its second levels) and below that the second level.
  // A node's `path` holds ids (what the server is asked with), its `label` the text. Two groups with the same text stay two nodes.
  function groupTree(groups, deviceName) {
    const levels = new Map();
    const all = readGroups(groups);
    for (const group of all) addToLevel(levels, group);
    const children = [...levels].map(([first, top]) => node(top.label, [first], top.count, top.changed,
      top.kids.map((kid) => node(kid.path[1], kid.ids.slice(0, 2), kid.count, kid.changed, []))));
    const sum = (key) => all.reduce((total, group) => total + group[key], 0);
    return node(textOr(deviceName, t("Device")), [], sum("count"), sum("changed"), children);
  }

  function hasGroup(tree, path) {
    if (!isObject(tree)) return false;
    const ids = textList(path);
    return ids.reduce((found, _, depth) => (found ? list(found.children).find((child) => sameKey(child.path) === sameKey(ids.slice(0, depth + 1))) : found), tree) !== undefined;
  }

  // The texts of a path of ids, read from the groups of the answer: for titles and the status. Unknown ids stay as they are.
  function groupLabels(groups, path) {
    const ids = textList(path);
    const group = readGroups(groups).find((g) => sameKey(g.ids.slice(0, ids.length)) === sameKey(ids));
    return group ? group.path.slice(0, ids.length) : ids;
  }

  // --- the answer ---

  function readAnswer(payload) {
    const hits = list(payload.hits).filter(isObject).map(hitView);
    const hidden = whole(payload.hidden);
    const total = whole(payload.total, hits.length);
    const levels = whole(payload.levels, levelCount(hits));
    const truncated = payload.truncated === true;
    const empty = hidden ? t("Only hidden parameters exist. They appear with “Show anyway”.") : t("No parameters found.");
    return { state: hits.length ? "ready" : "empty", message: hits.length ? "" : empty, hits, hidden, hiddenText: hiddenNote(hidden), total, levels,
      truncated, truncatedText: truncated ? truncationText(hits.length, total) : "", notes: textList(payload.notes),
      groups: readGroups(payload.groups), status: statusText(total, levels, hidden, truncated) };
  }

  const brokenModel = () => ({ state: "error", message: broken(), hits: [], hidden: 0, hiddenText: "", total: 0, levels: 0, truncated: false, truncatedText: "",
    notes: [], groups: [], status: "" });

  // View model of the answer of GET /api/devices/{address}/parameters/search. state: "ready" | "empty" | "error". Never throws.
  function parametersModel(payload) {
    try { return isObject(payload) && Array.isArray(payload.hits) ? readAnswer(payload) : brokenModel(); } catch { return brokenModel(); }
  }

  // --- request and failures ---

  // Parameters of Kit.api("parameters.search"): `address` is the device id. A blank q is left out, both filters are always sent.
  // `group` is the chosen tree node as a list of path ids (the server repeats it as group=A&group=B), no node = no parameter.
  function searchUrlParams(state) {
    const current = isObject(state) ? state : {};
    const q = typeof current.q === "string" ? current.q.trim().replace(/\s+/g, " ") : "";
    const group = textList(current.group);
    return { address: textOr(current.deviceId, ""), ...(q ? { q } : {}), ...(group.length ? { group } : {}), changed: String(current.onlyChanged === true),
      relevant: String(current.onlyRelevant !== false) };
  }

  // Text of a failed call (the answer of Kit.api: errors already went through Api.normalizeError, so 409 and 422 have their text).
  function failureText(result) {
    const status = isObject(result) && Number.isInteger(result.status) ? result.status : 0;
    const message = isObject(result) && isObject(result.error) ? textOr(result.error.message, "") : "";
    return message || (status === 409 ? staleText() : failed());
  }

  // --- device chooser ---

  function choiceOf(device) {
    const name = textOr(device.name, "");
    const hardware = textOr(device.hardware, "");
    const place = textList(device.location).join(PATH_SEPARATOR);
    const label = name || hardware || t("Unnamed device");
    return { id: device.id, label, hint: [place, name ? hardware : ""].filter(Boolean).join(" · "), href: `#parameters/${encodeURIComponent(device.id)}`,
      haystack: fold(`${label} ${place} ${hardware}`) };
  }

  // The devices of devices.list as chooser entries, sorted by name; the filter needs every word (case and umlaut insensitive). The
  // individual address is not searched: devices are identified by their id.
  function deviceChoices(devices, filter) {
    const terms = fold(typeof filter === "string" ? filter : "").split(/\s+/).filter(Boolean);
    return list(devices).filter((device) => isObject(device) && isText(device.id)).map(choiceOf)
      .filter((choice) => terms.every((term) => choice.haystack.includes(term)))
      .sort((a, b) => a.label.localeCompare(b.label, locale()) || a.id.localeCompare(b.id))
      .map(({ haystack, ...choice }) => choice);
  }

  // --- intents of a channel (GET .../parameters/intents) ---

  const intentLegend = () => t("What should this channel do?");
  const noIntent = () => t("The product file offers no intent for this channel.");
  const brokenIntents = () => t("The intents could not be read.");

  function intentOption(option, current) {
    const value = option.value;
    return { value, label: textOr(option.label, value), checked: value === current };
  }

  // View model of the intents answer: a radio group of the driver's options (manufacturer texts), the current value checked.
  // state: "ready" | "empty" (no intent, with text) | "error" (broken answer). Options of another parameter are left out.
  function intentView(payload) {
    if (!isObject(payload) || !Array.isArray(payload.options)) return { state: "error", message: brokenIntents(), legend: intentLegend(), options: [], parameterId: "", hint: "", notes: [] };
    const valid = payload.options.filter((o) => isObject(o) && isText(o.parameter_id) && typeof o.value === "string");
    const parameterId = valid.length ? valid[0].parameter_id : "";
    const current = typeof payload.current === "string" ? payload.current : null;
    const options = valid.filter((o) => o.parameter_id === parameterId).map((o) => intentOption(o, current));
    const label = isObject(payload.parameter) ? textOr(payload.parameter.label, "") : "";
    return { state: options.length ? "ready" : "empty", message: options.length ? "" : noIntent(), legend: intentLegend(), options, parameterId,
      hint: label ? t("Choice of the manufacturer parameter “{label}”", { label }) : "", notes: textList(payload.notes) };
  }

  // --- proposals (POST .../parameters/intent and .../parameters/copy) ---

  const keptNote = () => t("Own changes are kept and marked.");
  const keptMark = () => t("own change, is kept");
  const noChange = () => t("The proposal changes no parameter.");
  const brokenProposalText = () => t("The proposal could not be read.");
  const unknownValue = () => t("unknown");
  const removedHidden = () => t("is removed from the draft because the parameter is then hidden.");
  const dataChanged = () => t("The data has changed. Please calculate the proposal again.");
  const pendingDraft = () => t("A retained configuration draft exists for this device (after an address change or for review). Check it first, then adopt.");
  const inputChanged = () => t("Selection changed. Please calculate the proposal again.");
  const shownValue = (value) => (typeof value !== "string" ? unknownValue() : value.trim() ? value : emptyValue());
  const countText = (count) => tPlural("{count} parameter", "{count} parameters", count);
  const entries = (value) => list(value).filter(isObject);

  function changeLine(entry) {
    const [label, from, to] = [textOr(entry.label, unnamed()), shownValue(entry.from), shownValue(entry.to)];
    return { id: textOr(entry.id, ""), text: from === to && typeof entry.to === "string" ? t("{label}: {to} (manufacturer default applied)", { label, to }) : `${label}: ${from} → ${to}` };
  }

  function stringValues(value) {
    return isObject(value) ? Object.fromEntries(Object.entries(value).filter(([, v]) => typeof v === "string")) : {};
  }

  const brokenProposal = () => ({ state: "error", message: brokenProposalText(), count: 0, countText: "", heading: "", changes: [], kept: [], keptNote: keptNote(),
    removed: [], removedIds: [], skipped: [], notes: [], values: {}, canTake: false });

  function readProposal(payload) {
    const changes = entries(payload.changes).map(changeLine);
    const values = stringValues(payload.values);
    const removed = entries(payload.removed).filter((r) => isText(r.id));
    return { state: changes.length ? "ready" : "empty", message: changes.length ? "" : noChange(), count: changes.length, countText: countText(changes.length),
      heading: t("Proposal: {parameters}", { parameters: countText(changes.length) }), changes, keptNote: keptNote(),
      kept: entries(payload.kept).map((k) => ({ text: `${textOr(k.label, unnamed())}: ${shownValue(k.value)}`, mark: keptMark() })),
      removed: removed.map((r) => ({ text: `${textOr(r.label, unnamed())}: ${textOr(r.reason, removedHidden())}` })),
      removedIds: removed.map((r) => r.id.trim()), skipped: entries(payload.skipped).map((s) => ({ text: `${textOr(s.label, unnamed())}: ${textOr(s.reason, unknownValue())}` })),
      notes: textList(payload.notes), values, canTake: Object.keys(values).length > 0 || removed.length > 0 };
  }

  // View model of a proposal: the readable list "<Parameter>: <alt> → <neu>", the count from that list (never a constant), kept own
  // changes with their mark, draft values that leave the draft, skipped parameters with their reason. Never throws.
  function proposalView(payload) {
    try { return isObject(payload) && Array.isArray(payload.changes) ? readProposal(payload) : brokenProposal(); } catch { return brokenProposal(); }
  }

  // --- the objects of a channel (GET .../parameters/objects) ---

  const brokenObjects = () => t("The objects could not be read.");
  const noObjects = () => t("The product file shows no objects for this channel.");
  const objectsHeading = () => t("Objects (automatic)");

  function objectLine(item) {
    const label = textOr(item.label, t("Object {number}", { number: item.number }));
    const addresses = list(item.addresses).filter((a) => isObject(a) && isText(a.address)).map((a) => a.address.trim());
    const addressText = item.present !== true ? t("not yet created in the project") : addresses.length ? addresses.join(", ") : t("not yet linked");
    return { number: item.number, label, title: t("{label} (object {number})", { label, number: item.number }), functionText: textOr(item.function, ""), addressText, present: item.present === true };
  }

  // View model of the answer of parameters.objects: the objects of the channel with their addresses, sorted by number.
  // state: "ready" | "empty" (with text) | "error". Never throws.
  function objectsView(payload) {
    if (!isObject(payload) || !Array.isArray(payload.objects)) return { state: "error", message: brokenObjects(), heading: objectsHeading(), items: [], notes: [], countText: "" };
    const items = payload.objects.filter((item) => isObject(item) && Number.isInteger(item.number)).map(objectLine).sort((a, b) => a.number - b.number);
    return { state: items.length ? "ready" : "empty", message: items.length ? "" : noObjects(), heading: objectsHeading(), items, notes: textList(payload.notes),
      countText: tPlural("{count} object", "{count} objects", items.length) };
  }

  // --- the other devices of the room ---

  // The other devices of the room of `deviceId` (devices.list): {room: last name of the location, items: [{id, label, href}]} sorted by name.
  // No device, no location or an unknown id give no entries.
  function sameRoomDevices(devices, deviceId) {
    const all = list(devices).filter((device) => isObject(device) && isText(device.id));
    const own = all.find((device) => device.id === deviceId);
    const place = own ? textList(own.location) : [];
    if (!place.length) return { room: "", items: [] };
    const items = all.filter((device) => device.id !== deviceId && sameKey(textList(device.location)) === sameKey(place))
      .map((device) => ({ id: device.id, label: textOr(device.name, "") || textOr(device.hardware, "") || t("Unnamed device"), href: `#parameters/${encodeURIComponent(device.id)}` }))
      .sort((a, b) => a.label.localeCompare(b.label, locale()) || a.id.localeCompare(b.id));
    return { room: place[place.length - 1], items };
  }

  // --- copy targets and the configuration draft ---

  // The other tree groups at the depth of the source (ids), below the same parent: the "Kanäle der gleichen Art". `path` holds the
  // ids for the request, `label` and `pathText` the texts.
  function channelTargets(groups, source) {
    const from = textList(source);
    if (!from.length) return [];
    const parent = sameKey(from.slice(0, -1));
    const found = new Map();
    for (const group of readGroups(groups)) {
      const ids = group.ids.slice(0, from.length);
      if (ids.length === from.length && sameKey(ids.slice(0, -1)) === parent && sameKey(ids) !== sameKey(from) && !found.has(sameKey(ids))) {
        found.set(sameKey(ids), { ids, labels: group.path.slice(0, from.length) });
      }
    }
    return [...found.values()].map(({ ids, labels }) => ({ path: ids, label: labels[labels.length - 1], pathText: labels.join(PATH_SEPARATOR), key: sameKey(ids) }));
  }

  // The new configuration draft: the saved draft without the values the proposal removes, then the proposal's values.
  function mergeDraft(existing, proposal) {
    const view = isObject(proposal) ? proposal : {};
    const removed = new Set(entries(view.removed).map((r) => r.id));
    const kept = Object.entries(stringValues(existing)).filter(([key]) => !removed.has(key));
    return { ...Object.fromEntries(kept), ...stringValues(view.values) };
  }

  const intentsUrlParams = (deviceId, channel) => ({ address: textOr(deviceId, ""), channel: textList(channel) });

  function intentRequest(channel, option) {
    const chosen = isObject(option) ? option : {};
    return { channel: textList(channel), parameter_id: typeof chosen.parameter_id === "string" ? chosen.parameter_id : "", value: typeof chosen.value === "string" ? chosen.value : "" };
  }

  function copyRequest(source, targets, includeDelays) {
    return { source: textList(source), targets: list(targets).map(textList).filter((path) => path.length), include_delays: includeDelays === true };
  }

  // PUT replaces the whole draft entry: the saved download options are always passed on.
  const draftRequest = (fingerprint, parameters, downloadOptions) => ({ fingerprint: typeof fingerprint === "string" ? fingerprint : "",
    parameters: stringValues(parameters), download_options: stringValues(downloadOptions) });

  const draftFailureText = (result) => t("Not saved in the draft: {reason}", { reason: failureText(result) });

  function sameValues(first, second) {
    const [a, b] = [stringValues(first), stringValues(second)];
    return Object.keys(a).length === Object.keys(b).length && Object.entries(a).every(([key, value]) => b[key] === value);
  }

  // Whether the configuration state (configuration.get now) is still the one the proposal was computed on: same fingerprint,
  // same saved draft parameters and download options.
  function sameBasis(current, proposal) {
    const draft = isObject(proposal.draft) ? proposal.draft : null;
    return draft !== null && isText(proposal.fingerprint) && proposal.fingerprint === current.fingerprint
      && sameValues(current.proposals, draft.parameters) && sameValues(current.download_options, draft.download_options);
  }

  // The body for configuration.put, or why not: a retained (pending) draft is never saved over, a changed basis asks to compute
  // again (clear: the proposal is stale). The body carries the proposal's fingerprint, never a fresh one.
  function takePlan(current, proposal) {
    if (!isObject(current) || !isObject(proposal)) return { ok: false, message: dataChanged(), clear: true };
    if (current.pending_address_proposal) return { ok: false, message: pendingDraft(), clear: false };
    if (!sameBasis(current, proposal)) return { ok: false, message: dataChanged(), clear: true };
    return { ok: true, body: draftRequest(proposal.fingerprint, mergeDraft(current.proposals, proposal), current.download_options) };
  }

  // A change of the radio, the target boxes or the delay box makes a computed proposal stale: it must not stay takeable.
  // Saving one value of a hit into the configuration draft: the saved draft (configuration.get) plus the new value, the saved download options
  // passed on. {ok: true, same: true} when the value is the one shown, {ok: false, message, clear} otherwise (clear: ask the server again).
  function editPlan(current, hit, value) {
    if (!isObject(current) || !isText(current.fingerprint) || !isObject(hit) || !isText(hit.id) || !isObject(hit.edit)) return { ok: false, message: dataChanged(), clear: true };
    if (current.pending_address_proposal) return { ok: false, message: pendingDraft(), clear: false };
    const next = typeof value === "string" ? value.trim() : "";
    if (!next && hit.edit.kind !== "text") return { ok: false, message: t("Please type a value."), clear: false };
    if (next === hit.edit.raw) return { ok: true, same: true };
    return { ok: true, body: draftRequest(current.fingerprint, { ...stringValues(current.proposals), [hit.id]: next }, current.download_options) };
  }

  // The help of one parameter (parameters.help): the hints of the product near it and the passages of its manuals, each with a link that
  // opens the PDF at its page. A passage is a text match: matchNote says so. emptyText says why there is nothing.
  function helpView(answer) {
    const data = isObject(answer) ? answer : {};
    const passages = (Array.isArray(data.passages) ? data.passages : []).filter((p) => isObject(p) && isText(p.manual_id) && Number.isInteger(p.page))
      .map((p) => ({ label: t("{manual}, page {page}", { manual: textOr(p.manual, t("User manual")), page: p.page }), href: `/api/project/manuals/${encodeURIComponent(p.manual_id)}/file#page=${p.page}`, text: textOr(p.text, "") }));
    const infoTexts = (Array.isArray(data.info_texts) ? data.info_texts : []).filter(isText).map((text) => text.trim());
    const manuals = Number.isInteger(data.manuals) ? data.manuals : 0;
    const emptyText = infoTexts.length || passages.length ? ""
      : manuals ? tPlural("The parameter text does not appear in the manual of this product, and the product data contain no hints about it.",
        "The parameter text does not appear in the {count} manuals of this product, and the product data contain no hints about it.", manuals)
        : t("No hints in the product data. A manual (PDF) of the manufacturer can be added under Project → Product data.");
    return { title: t("Help: {text}", { text: textOr(data.text, t("Parameter")) }), infoTexts, passages, emptyText,
      matchNote: passages.length ? t("Passages where the parameter text appears in the manual. Please check in the manual.") : "" };
  }

  // "Auf Standard": the default of the manufacturer as the draft value of one hit, like any other value (editPlan).
  function defaultPlan(current, hit) {
    if (!isObject(hit) || !isText(hit.defaultRaw)) return { ok: false, message: dataChanged(), clear: true };
    return editPlan(current, hit, hit.defaultRaw);
  }

  // Removing the draft change of one hit: the saved draft without its value, the saved download options passed on.
  function discardPlan(current, hit) {
    if (!isObject(current) || !isText(current.fingerprint)) return { ok: false, message: dataChanged(), clear: true };
    if (!isObject(hit) || !isText(hit.id)) return { ok: false, message: dataChanged(), clear: true };
    if (current.pending_address_proposal) return { ok: false, message: pendingDraft(), clear: false };
    const { [hit.id]: dropped, ...rest } = stringValues(current.proposals);
    if (dropped === undefined) return { ok: true, same: true };
    return { ok: true, body: draftRequest(current.fingerprint, rest, current.download_options) };
  }

  const savedText = () => t("Saved in the draft. Programming happens under “{jobs}”.", { jobs: t("Jobs") });
  const afterInputChange = (view) => (view ? { clear: true, status: inputChanged() } : { clear: false, status: "" });

  const parameters = { parametersModel, hitView, sourceText, statusText, levelCount, truncationText, groupTree, hasGroup, groupLabels,
    searchUrlParams, deviceChoices, failureText, intentView, proposalView, channelTargets, mergeDraft, intentsUrlParams, intentRequest,
    copyRequest, draftRequest, draftFailureText, takePlan, editPlan, defaultPlan, discardPlan, helpView, sameRoomDevices, objectsView, afterInputChange, QUERY_MAX, savedText };
  if (typeof module === "object" && module.exports) module.exports = parameters;
  else globalThis.Parameters = parameters;
}
