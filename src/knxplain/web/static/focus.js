"use strict";

// Pure part of the focus view of KNXplain (#focus/<function unit id>): one function with its direct neighbours, senders
// left, receivers right. No DOM, no server call: the view model (focusModel) of the answer of GET /api/focus/{function_id}, the
// depth switch (depthOptions), the counter text (hiddenText), the connector lines (connectorLayout, coordinates from measured
// boxes), the options of the add panel (candidateOptions, addPanelModel) and the sender/receiver pair of the connection
// preview (connectionPair), and the rooms of the duplicate panel (duplicateSetup, built on templates.js, which loads first). The preview and commit bodies, failure texts and the stale-answer guard come from matrix.js
// (previewBody, previewModel, commitBody, canCommit, failureNotice, createSequence): a pair {rowId, colId} is all they need.
// Every function never throws, the file also loads in Node (`require`). The DOM part is focus-view.js (loads after this file
// and after matrix.js). Same layout as matrix.js: one block, strict mode keeps the names private, every function stays small.
{
  const M = typeof module === "object" && module.exports ? require("./matrix.js") : globalThis.Matrix;
  const T = typeof module === "object" && module.exports ? require("./templates.js") : globalThis.Templates;
  const { t, tPlural, locale } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const brokenFocus = () => t("The function could not be read.");
  const noData = () => t("There is no information about this function.");
  const noCandidates = () => t("No suitable free objects available.");
  const noMatch = () => t("No free object matches the filter.");
  const notLoaded = () => t("The function is not loaded yet.");
  const statusWarning = () => t("This address is the feedback address of the function.");
  const roleNote = () => t("Link more roles of this function in the matrix.");
  const FILTER_MAX = 80; // the server refuses a longer filter with a 422
  const FILTER_DELAY_MS = 250; // typing pauses this long before the candidates are asked for again
  const noHidden = () => t("No more connections in the project");

  // The words of the kinds the server knows (its ids sensor, actuator, function). Functions, so they follow the language.
  const kinds = () => ({ sensor: t("Sensor"), actuator: t("Actuator"), function: t("Function") });
  const blankNode = () => ({ kind: "unknown", kindLabel: t("Device") });
  const blankCenter = () => ({ kind: "function", kindLabel: t("Function") });
  // The two sides of the add panel. The ids of the lists and partners are the model's; the texts follow the language.
  const sides = () => ({
    sender: { side: "sender", title: t("Add sender"), label: t("New sender"), list: "senders", partner: "partnerOfSenders", opposite: "receivers" },
    receiver: { side: "receiver", title: t("Add receiver"), label: t("New receiver"), list: "receivers", partner: "partnerOfReceivers", opposite: "senders" },
  });

  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const textOr = (value, fallback) => (isText(value) ? value.trim() : fallback);
  const list = (value) => (Array.isArray(value) ? value : []);
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const count = (value, fallback) => (Number.isInteger(value) && value >= 0 ? value : fallback);
  const own = (object, key) => (isObject(object) && Object.prototype.hasOwnProperty.call(object, key) ? object[key] : undefined);
  const titleOf = (name, sub) => [name, sub].filter(Boolean).join(", ") || t("Unnamed object");
  const depthOf = (value) => (value === 2 ? 2 : 1);
  const routeId = (arg) => (typeof arg === "string" ? arg.trim() : "");

  // A known kind has its word. A missing one is the expected kind. Any other value is neutral and says so in the text.
  function kindInfo(value, blank, neutral) {
    const known = typeof value === "string" ? own(kinds(), value) : undefined;
    if (known) return { kind: value, kindLabel: known };
    const empty = value === undefined || value === null || (typeof value === "string" && value.trim() === "");
    if (empty) return { ...blank };
    return { kind: "unknown", kindLabel: t("{kind} (type “{value}” unknown)", { kind: neutral, value: String(value).trim() }) };
  }

  // The listed neighbours of a neighbour, each with a readable title ("Taster, Taste B (Objekt 2)").
  function nameList(value) {
    return list(value).filter((item) => isObject(item) && isText(item.id)).map((item) => {
      const name = textOr(item.name, "");
      const sub = textOr(item.sub, "");
      return { id: item.id, name, sub, title: titleOf(name, sub) };
    });
  }

  const moreText = (others) => tPlural("and {count} more object", "and {count} more objects", others);

  // `others` counts the objects left out of the name list. With names it reads "and 3 more", without names (an answer
  // that lists none) the line itself carries the count.
  function alsoLine(item) {
    const address = item.address.trim();
    const name = textOr(item.name, "");
    const functionName = textOr(item.function_name, "");
    const others = count(item.others, 0);
    const neighbours = nameList(item.neighbours);
    const parts = [name ? t("{address} “{name}”", { address, name }) : address];
    if (functionName) parts.push(t("Function “{name}”", { name: functionName }));
    if (others && !neighbours.length) parts.push(tPlural("{count} more object", "{count} more objects", others));
    return { address, name, functionId: textOr(item.function_id, ""), functionName, others, neighbours, moreText: others && neighbours.length ? moreText(others) : "",
      text: parts.join(" · ") };
  }

  const alsoList = (value) => list(value).filter((item) => isObject(item) && isText(item.address)).map(alsoLine);

  function neighbour(item) {
    const name = textOr(item.name, "");
    const sub = textOr(item.sub, "");
    const address = textOr(item.address, "");
    return { id: item.id, name, sub, title: titleOf(name, sub), address, addressText: address ? t("Address {address}", { address }) : t("no address"),
      role: textOr(item.role, ""), ...kindInfo(item.kind, blankNode(), t("Device")), also: alsoList(item.also) };
  }

  const neighbours = (value) => list(value).filter((item) => isObject(item) && isText(item.id)).map(neighbour);

  function addressLine(item) {
    const address = item.address.trim();
    const label = textOr(item.label, "");
    const direction = textOr(item.direction, "");
    return { address, label, direction, isStatus: direction === "status", text: label ? `${address} · ${label}` : address };
  }

  function centerOf(value) {
    if (!isObject(value) || !isText(value.id)) return null;
    const name = textOr(value.name, t("Unnamed function"));
    const addresses = list(value.addresses).filter((item) => isObject(item) && isText(item.address)).map(addressLine);
    return { id: value.id, name, title: name, sub: textOr(value.sub, ""), roomText: textOr(value.room, t("Across areas")), tradeText: textOr(value.trade, t("unknown")), addresses,
      ...kindInfo(value.kind, blankCenter(), t("Entry")) };
  }

  function candidateEntries(value) {
    return list(value).filter((item) => isObject(item) && isText(item.id)).map((item) => ({ id: item.id, name: textOr(item.name, ""),
      sub: textOr(item.sub, ""), tag: textOr(item.tag, ""), room: textOr(item.room, "") }));
  }

  function candidatesOf(value, totals) {
    const source = isObject(value) ? value : {};
    const given = isObject(totals) ? totals : {};
    const senders = candidateEntries(source.senders);
    const receivers = candidateEntries(source.receivers);
    return { candidates: { senders, receivers, partnerOfSenders: textOr(source.partner_of_senders, ""), partnerOfReceivers: textOr(source.partner_of_receivers, "") },
      candidateTotals: { senders: count(given.senders, senders.length), receivers: count(given.receivers, receivers.length) } };
  }

  // "47 more connections in the project are hidden": the counter of the connections the view does not show.
  function hiddenText(value) {
    const hidden = count(value, 0);
    if (hidden === 0) return noHidden();
    return tPlural("{count} more connection in the project is hidden", "{count} more connections in the project are hidden", hidden);
  }

  const failedModel = (message) => ({ state: "error", message, center: null, senders: [], receivers: [], hidden: 0, hiddenText: noHidden(), depth: 1,
    summary: "", senderEmptyText: "", receiverEmptyText: "", ...candidatesOf(null, null) });

  // "2 senders, 1 receiver": each count has its own plural.
  const summaryText = (senders, receivers) => [tPlural("{count} sender", "{count} senders", senders), tPlural("{count} receiver", "{count} receivers", receivers)].join(", ");

  function readFocus(payload) {
    if (!isObject(payload)) return failedModel(brokenFocus());
    const center = centerOf(payload.center);
    if (!center) return { ...failedModel(noData()), state: "empty" };
    const senders = neighbours(payload.senders);
    const receivers = neighbours(payload.receivers);
    const hidden = count(payload.hidden, 0);
    return { state: "ready", message: "", center, senders, receivers, hidden, hiddenText: hiddenText(hidden), depth: depthOf(payload.depth),
      summary: summaryText(senders.length, receivers.length), senderEmptyText: t("This function has no sender yet."),
      receiverEmptyText: t("This function has no receiver yet."), ...candidatesOf(payload.candidates, payload.candidates_total) };
  }

  // View model of the answer of GET /api/focus/{function_id}. state: "ready" | "empty" (no function in the answer) | "error".
  function focusModel(payload) {
    try { return readFocus(payload); } catch { return failedModel(brokenFocus()); }
  }

  // The radio group of the depth switch; any value but 2 counts as 1.
  function depthOptions(current) {
    const depth = depthOf(current);
    return [1, 2].map((value) => ({ value, label: value === 1 ? t("1 level") : t("2 levels"), checked: depth === value }));
  }

  // --- connector lines: coordinates from measured boxes (all relative to the stage) ---

  const num = (value) => (Number.isFinite(value) ? value : 0);
  const size = (value) => Math.max(0, num(value));
  const fixed = (value) => String(Math.round(value * 10) / 10);

  function curve(x1, y1, x2, y2) {
    const middle = (x1 + x2) / 2;
    return `M ${fixed(x1)} ${fixed(y1)} C ${fixed(middle)} ${fixed(y1)}, ${fixed(middle)} ${fixed(y2)}, ${fixed(x2)} ${fixed(y2)}`;
  }

  const line = (side, x1, y1, x2, y2) => ({ side, x1, y1, x2, y2, d: curve(x1, y1, x2, y2) });
  const middleOf = (box) => num(box.top) + size(box.height) / 2;

  // Lines from the right edge of every sender row to the left edge of the center card and from its right edge to every
  // receiver row. box: {width, height, center: {left, top, width, height}, left: [{right, top, height}], right: [{left, top, height}]}.
  function connectorLayout(box) {
    const input = isObject(box) ? box : {};
    const center = isObject(input.center) ? input.center : {};
    const from = middleOf(center);
    const centerLeft = num(center.left);
    const centerRight = centerLeft + size(center.width);
    const lefts = list(input.left).filter(isObject).map((row) => line("left", num(row.right), middleOf(row), centerLeft, from));
    const rights = list(input.right).filter(isObject).map((row) => line("right", centerRight, from, num(row.left), middleOf(row)));
    return { width: size(input.width), height: size(input.height), lines: [...lefts, ...rights] };
  }

  // --- add panel: candidates and the pair for the connection preview ---

  function candidateLabel(entry) {
    return [titleOf(entry.name, entry.sub), entry.tag ? `DPT ${entry.tag}` : "", entry.room].filter(Boolean).join(" · ");
  }

  const statusOf = (total, filtered) => (filtered ? tPlural("{count} object matches the filter", "{count} objects match the filter", total)
    : tPlural("{count} free object to choose from", "{count} free objects to choose from", total));

  // Options of the select of the add panel. The note says when the server cut the list (the filter or the matrix is the way on)
  // and when nothing fits. `filtered` says that a text filter is active: the texts name it.
  function candidateOptions(entries, total, filtered) {
    const options = candidateEntries(entries).map((entry) => ({ id: entry.id, label: candidateLabel(entry) }));
    const all = count(total, options.length);
    const none = filtered === true ? noMatch() : noCandidates();
    const cut = () => t("Showing {shown} of {total}. Narrow it with the filter or link in the matrix.", { shown: options.length, total: all });
    const note = !options.length ? none : all > options.length ? cut() : "";
    return { options, note, empty: options.length === 0, status: options.length ? statusOf(all, filtered === true) : "" };
  }

  // Why the preview has no partner. Only a function without a neighbour on the other side "needs" one: otherwise the
  // neighbours exist but none has the function address as its FIRST address, and the preview links to that first address.
  function unavailableText(model, info) {
    const others = list(model[info.opposite]).length;
    const forSender = info.opposite === "receivers"; // a new sender needs a receiver and the other way round
    if (!others) return forSender ? t("To connect, the function needs at least one receiver.") : t("To connect, the function needs at least one sender.");
    return forSender ? t("No receiver of this function has the function address as its first address. Link through the matrix.")
      : t("No sender of this function has the function address as its first address. Link through the matrix.");
  }

  // Everything the panel "Add sender" / "Add receiver" shows. Without a partner on the other side the preview
  // has nothing to link the new object with: `unavailable` says why. `filter` is the text filter the candidates were read with.
  function addPanelModel(model, side, filter) {
    const info = side === "receiver" ? sides().receiver : sides().sender;
    const loaded = isObject(model) && isObject(model.candidates);
    const filtered = isText(filter);
    const options = candidateOptions(loaded ? model.candidates[info.list] : [], loaded ? own(model.candidateTotals, info.list) : 0, filtered);
    const partner = loaded ? textOr(model.candidates[info.partner], "") : "";
    const unavailable = !loaded ? notLoaded() : partner ? "" : unavailableText(model, info);
    const several = loaded && isObject(model.center) && list(model.center.addresses).length > 1;
    return { side: info.side, title: info.title, label: info.label, partner, ...options, unavailable, roleNote: several ? roleNote() : "" };
  }

  // The group address of a preview with the role it has in the function ("1/0/10 (Schalten)"). The feedback address of the
  // function carries a warning: a new object joining it listens to or sends feedback, not the command.
  function addressFact(model, address) {
    const text = textOr(address, "");
    if (!text) return { text: t("Will be assigned"), warning: "" };
    const entries = isObject(model) && isObject(model.center) ? list(model.center.addresses) : [];
    const role = entries.find((entry) => isObject(entry) && entry.address === text);
    if (!role) return { text, warning: "" };
    return { text: role.label ? `${text} (${role.label})` : text, warning: role.isStatus === true ? statusWarning() : "" };
  }

  // True when the candidates of the model were read with another filter than the typed one: a refresh is due.
  function needsCandidateRefresh(modelFilter, filterText) {
    return (typeof modelFilter === "string" ? modelFilter : "") !== (filterQuery(filterText) || "");
  }

  // Filter text of the add panel: trimmed, at most FILTER_MAX characters, undefined (no query parameter) when blank.
  function filterQuery(text) {
    const trimmed = typeof text === "string" ? text.trim() : "";
    return trimmed ? trimmed.slice(0, FILTER_MAX) : undefined;
  }

  // The pair {rowId: sender, colId: receiver} that matrix.js previewBody and commitBody take. null if a side is missing.
  function connectionPair(side, candidateId, partnerId) {
    if (!isText(candidateId) || !isText(partnerId)) return null;
    if (side === "sender") return { rowId: candidateId, colId: partnerId };
    return side === "receiver" ? { rowId: partnerId, colId: candidateId } : null;
  }

  // --- library: the channels to drag onto the senders or the receivers (spec Stufe 4) ---

  // The candidates of both sides as one library, grouped by device and sorted by name. Each channel says which side takes it: the server
  // gives the candidates per side (direction and data type fit), so nothing is guessed here. [{device, room, channels: [{id, sub, tag,
  // sender, receiver}]}]; `note` names what limits the list.
  function libraryModel(model) {
    const loaded = isObject(model) && isObject(model.candidates);
    const byId = new Map();
    for (const [side, key] of [["sender", "senders"], ["receiver", "receivers"]]) {
      for (const entry of loaded ? candidateEntries(model.candidates[key]) : []) {
        const channel = byId.get(entry.id) || { id: entry.id, device: entry.name || t("Device without a name"), room: entry.room, sub: entry.sub, tag: entry.tag, sender: false, receiver: false };
        channel[side] = true;
        byId.set(entry.id, channel);
      }
    }
    const groups = new Map();
    for (const channel of byId.values()) {
      if (!groups.has(channel.device)) groups.set(channel.device, { device: channel.device, room: channel.room, channels: [] });
      groups.get(channel.device).channels.push(channel);
    }
    const sorted = [...groups.values()].sort((a, b) => a.device.localeCompare(b.device, locale()));
    const shown = byId.size;
    const cut = loaded && ["senders", "receivers"].some((key) => count(own(model.candidateTotals, key), 0) > candidateEntries(model.candidates[key]).length);
    return { groups: sorted, empty: shown === 0, note: !loaded ? notLoaded() : shown === 0 ? noCandidates() : cut ? t("Not all channels are shown. Narrow it with the search.") : "" };
  }

  // The connection a drop of channel `id` on `side` asks for, or null: the side must take the channel (it is one of its candidates) and
  // the function needs a partner on the other side, like the panel "Add sender" / "Add receiver".
  function dropPair(model, side, id) {
    const info = side === "receiver" ? sides().receiver : side === "sender" ? sides().sender : null;
    if (!info || !isObject(model) || !isObject(model.candidates)) return null;
    const allowed = candidateEntries(model.candidates[info.list]).some((entry) => entry.id === id);
    return allowed ? connectionPair(info.side, id, textOr(model.candidates[info.partner], "")) : null;
  }

  // --- duplicate panel: the rooms to choose from and what is known about the function ---

  const UNKNOWN_FUNCTION = { ownRoomId: "", templateId: "", name: "", known: false };

  // The rooms (flat, path labels, Room/Corridor/Stairway) without the own room of the function. The function is looked up in the
  // function catalog (a catalogModel of templates.js): without it every room stays and `known` is false.
  function duplicateSetup(tree, catalog, functionId) {
    try {
      const unit = T.unitInfo(catalog, functionId);
      const found = unit ? { ownRoomId: unit.roomId, templateId: unit.templateId, name: unit.name, known: true } : UNKNOWN_FUNCTION;
      return { options: T.otherRooms(T.roomOptions(tree), found.ownRoomId), ...found };
    } catch { return { options: [], ...UNKNOWN_FUNCTION }; }
  }

  const focus = { focusModel, depthOptions, hiddenText, connectorLayout, candidateOptions, addPanelModel, connectionPair, libraryModel, dropPair, routeId, filterQuery,
    addressFact, needsCandidateRefresh, duplicateSetup, FILTER_DELAY_MS, FILTER_MAX };
  if (typeof module === "object" && module.exports) module.exports = focus;
  else globalThis.Focus = focus;
}
