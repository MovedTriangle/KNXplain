"use strict";

// DOM part of the room view (#rooms/<space id>), the start of a project: the room tree on the left, on the right what lies in the room:
// its functions, the functions KNXplain proposes for the links it found in the devices (tick, rename, "Übernehmen"), its devices and the
// open changes. Adopting saves the functions in the project file at once; no address changes and nothing is sent to a device. The pure part
// is room.js. State lives in one object `s`; every load has its own sequence counter, so a late answer never overwrites a newer one.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const R = root.Room;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;
  const NO_ROOM_ARG = "ohne-raum";
  const adoptHint = () => t("KNXplain recognized these functions from the links in the devices. Adoption does not change any group address or device.");

  const roomHref = (id) => `#rooms/${id ? encodeURIComponent(id) : NO_ROOM_ARG}`;
  const noRoom = () => t("No room");
  const functionsPart_title = () => t("Functions");
  const functionsPart_empty = () => t("No function in this room.");
  const functionsPart_new = () => t("New function");
  const devicesPart_title = () => t("Devices");
  const devicesPart_empty = () => t("No device in this room.");
  const changesPart_title = () => t("Open changes");
  const changesPart_empty = () => t("No open changes in this room.");
  const adoptLabel = (name) => t("Adopt: {name}", { name });
  const adoptAll = () => t("Select all");
  const adoptProposals = () => t("Adopt proposals");
  const moveDevice = () => t("Move");
  const deviceMoved = (name) => t("{name} moved.", { name });
  const moveDeviceLabel = (name) => t("Move {name}", { name });
  const deviceAlready = () => t("The device is already there.");
  const roomsHeading = () => t("Rooms");
  const loadingRooms = () => t("Loading rooms...");
  const loadingRoom = () => t("Loading room...");
  const roomsLabel = () => t("Rooms in the project");

  // --- the tree ---

  // The closed floors and the last room survive a reload (local to this browser). Nothing stored (or storage off) = first visit: the floors start closed.
  const COLLAPSED_KEY = "knxplain.rooms.collapsed";
  const LAST_KEY = "knxplain.rooms.last";

  function loadCollapsed() {
    try {
      const stored = JSON.parse(root.localStorage.getItem(COLLAPSED_KEY));
      return Array.isArray(stored) ? new Set(stored.filter((id) => typeof id === "string")) : null;
    } catch { return null; }
  }

  function loadLast() {
    try { return root.localStorage.getItem(LAST_KEY); } catch { return null; }
  }

  function saveLast(spaceId) {
    try { root.localStorage.setItem(LAST_KEY, spaceId); } catch { /* storage off: the building opens next time */ }
  }

  function saveCollapsed(collapsed) {
    try { root.localStorage.setItem(COLLAPSED_KEY, JSON.stringify([...collapsed])); } catch { /* storage off: the state lives until the next load */ }
  }

  function toggle(s, row) {
    if (row.expanded) s.collapsed.add(row.id);
    else s.collapsed.delete(row.id);
    saveCollapsed(s.collapsed);
    drawTree(s);
    const again = s.parts.tree.querySelector(`[data-toggle="${CSS.escape(row.id)}"]`);
    if (again) again.focus(); // the tree is drawn anew: the focus stays on the same button
  }

  function toggleButton(s, row) {
    if (row.expanded === null) return el("span", { class: "rv-tree-toggle", "aria-hidden": "true" });
    const button = el("button", { type: "button", class: "rv-tree-toggle", "data-toggle": row.id, "aria-expanded": String(row.expanded),
      "aria-label": `${row.name} ${row.expanded ? t("collapse") : t("expand")}` }, el("span", { class: "rv-tree-chevron", "aria-hidden": "true" }));
    button.addEventListener("click", () => toggle(s, row));
    return button;
  }

  // Feather icon before the name: building = home, floor = layers, room (also corridor, stairway) = box, distribution board = server. Other rows have none.
  const TREE_ICONS = { Building: "home", Floor: "layers", Room: "box", Corridor: "box", Stairway: "box", DistributionBoard: "server" };

  function treeItem(s, row) {
    const iconName = TREE_ICONS[row.type];
    const proposals = row.proposalCount + row.hiddenProposals;
    const badges = [proposals ? el("span", { class: "badge badge-warn", "aria-hidden": "true", text: tPlural("{count} proposal", "{count} proposals", proposals) }) : null,
      row.deviceCount ? el("span", { class: "badge", "aria-hidden": "true", text: tPlural("{count} device", "{count} devices", row.deviceCount) }) : null];
    const hidden = row.hiddenProposals ? t("{count} in collapsed rooms", { count: tPlural("{count} proposal", "{count} proposals", row.hiddenProposals) }) : "";
    const label = [row.name, row.proposalCount ? tPlural("{count} proposal", "{count} proposals", row.proposalCount) : "", hidden, row.deviceCount ? tPlural("{count} device", "{count} devices", row.deviceCount) : ""].filter(Boolean).join(", ");
    return el("li", { class: "rv-tree-row", style: `--depth: ${row.depth}` }, toggleButton(s, row),
      el("a", { class: "sidebar-item rv-tree-item", href: roomHref(row.id), "aria-current": row.id === s.spaceId ? "page" : null, "aria-label": label },
        el("span", { class: "rv-tree-name" }, iconName ? kit.icon(iconName, 16) : null, el("span", { text: row.name })), ...badges));
  }

  function drawTree(s) {
    s.parts.tree.replaceChildren(el("ul", { class: "sidebar-list rv-tree" }, ...R.visibleRows(s.tree, s.collapsed).map((row) => treeItem(s, row))));
  }

  // --- the room ---

  function section(title, ...content) {
    return el("section", { class: "card rv-section", "aria-label": title }, el("h2", { class: "panel-title", text: title }), ...content);
  }

  function functionsPart(model) {
    const items = model.functions.map((item) => el("li", {}, el("a", { href: item.href, text: item.name }),
      item.origin === "adopted" ? el("span", { class: "badge", text: t("adopted") }) : null, item.pending ? el("span", { class: "badge badge-warn", text: t("pending") }) : null));
    // Styled like a project card (landing.js): dark box, the text on the left, the primary button to its right with a plus in front.
    const add = el("a", { class: "button button-primary icon-start", href: model.newFunctionHref }, kit.icon("plus"), functionsPart_new());
    const text = el("div", { class: "rv-functions-text" }, el("h2", { text: functionsPart_title() }),
      items.length ? el("ul", { class: "rv-list" }, ...items) : el("p", { class: "hint", text: functionsPart_empty() }));
    return el("section", { class: "project-card rv-section rv-functions", "aria-label": functionsPart_title() }, text, add);
  }

  function proposalRow(s, proposal) {
    const pick = s.picks.get(proposal.key);
    const box = el("input", { type: "checkbox", id: `rv-pick-${proposal.key}` });
    box.checked = pick.picked;
    box.addEventListener("change", () => { pick.picked = box.checked; syncAdopt(s); });
    const name = el("input", { type: "text", id: `rv-name-${proposal.key}`, value: pick.name, maxlength: "120", autocomplete: "off" });
    name.addEventListener("input", () => { pick.name = name.value; pick.edited = true; syncAdopt(s); });
    const room = placeSelect(`rv-room-${proposal.key}`, s.rooms, pick.roomId, (value) => { pick.roomId = value || null; });
    const roles = proposal.roles.map((role) => role.address).join(", ");
    return el("li", { class: "rv-proposal" }, el("div", { class: "matrix-check" }, box, el("label", { for: box.id, text: adoptLabel(proposal.name) })),
      el("div", { class: "rv-proposal-name" }, el("label", { for: name.id, class: "visually-hidden", text: t("Name for {name}", { name: proposal.name }) }), name,
        el("label", { for: room.id, class: "visually-hidden", text: t("Room for {name}", { name: proposal.name }) }), room),
      el("span", { class: "hint", text: t("Addresses {roles}", { roles }) }));
  }

  function placeSelect(id, options, value, onChange) {
    const node = el("select", { id }, el("option", { value: "", text: noRoom() }), ...options.map((option) => el("option", { value: option.id, text: option.label })));
    node.value = value || "";
    node.addEventListener("change", () => onChange(node.value));
    return node;
  }

  // A device goes into another space at once in the project file (devices.update), nothing reaches the device.
  function moveControl(s, device) {
    const select = placeSelect(`rv-move-${device.id}`, s.places, s.spaceId, () => {});
    const move = actionButton(moveDevice(), async () => {
      if (select.value === (s.spaceId || "")) return kit.toast(deviceAlready(), "info");
      const answer = await kit.api("devices.update", { params: { address: device.id }, body: R.moveBody(select.value) });
      if (!s.context.isCurrent()) return;
      kit.toast(answer.ok ? deviceMoved(device.name) : R.failureText(answer), answer.ok ? "ok" : "error");
      if (answer.ok) await reload(s, true);
    });
    move.setAttribute("aria-label", moveDeviceLabel(device.name));
    return el("span", { class: "rv-move" }, el("label", { for: select.id, class: "visually-hidden", text: t("Room for {name}", { name: device.name }) }), select, move);
  }

  function syncAdopt(s) {
    const problem = R.adoptProblem([...s.picks.values()]);
    if (s.parts.adopt) setEnabled(s.parts.adopt, problem === "");
    if (s.parts.adoptReason) s.parts.adoptReason.textContent = problem;
  }

  function proposalsPart(s, model) {
    if (!model.proposals.length) return null;
    s.parts.adopt = el("button", { type: "submit", class: "button button-primary" }, t("Adopt")); // Enter in a name field adopts too
    s.parts.adoptReason = el("p", { class: "hint" });
    const all = actionButton(adoptAll(), () => { for (const pick of s.picks.values()) pick.picked = true; drawRoom(s); });
    const form = el("form", { class: "rv-proposals", "aria-label": adoptProposals() }, el("ul", { class: "rv-list" }, ...model.proposals.map((proposal) => proposalRow(s, proposal))),
      el("div", { class: "rv-actions" }, all, s.parts.adopt), s.parts.adoptReason);
    form.addEventListener("submit", (event) => { event.preventDefault(); adoptNow(s); });
    syncAdopt(s);
    return section(t("Proposals"), el("p", { class: "hint", text: adoptHint() }), form);
  }

  function devicesPart(s, model) {
    const items = model.devices.map((device) => el("li", {}, el("a", { href: device.href, text: device.name }), el("span", { class: "hint", text: ` ${device.address}` }),
      device.changed ? el("span", { class: "badge badge-warn", text: t("changed") }) : null, moveControl(s, device)));
    return section(devicesPart_title(), items.length ? el("ul", { class: "rv-list" }, ...items) : el("p", { class: "hint", text: devicesPart_empty() }));
  }

  function linksPart(model) {
    if (!model.existingLinks.length) return null;
    const items = model.existingLinks.map((link) => el("li", {}, el("code", { text: link.address }), " ", el("span", { class: "hint", text: link.devices.join(", ") })));
    const linkCount = tPlural("{count} link without function", "{count} links without function", model.existingLinks.length);
    return el("details", { class: "card rv-section rv-links" }, el("summary", { text: linkCount }),
      el("ul", { class: "rv-list" }, ...items));
  }

  function changesPart(model) {
    const { plans, parameters } = model.changes;
    if (!plans && !parameters) return section(changesPart_title(), el("p", { class: "hint", text: changesPart_empty() }));
    const planText = plans ? tPlural("{count} plan", "{count} plans", plans) : "";
    const paramText = parameters ? tPlural("{count} parameter change", "{count} parameter changes", parameters) : "";
    const text = [planText, paramText].filter(Boolean).join(", ");
    return section(changesPart_title(), el("p", { text: t("{items} not yet transferred to the bus.", { items: text }) }), el("p", {}, el("a", { href: "#jobs", text: t("Go to jobs") })));
  }

  function drawRoom(s) {
    const model = R.roomModel(s.spaceId, s.data);
    s.parts.heading.textContent = model.title;
    document.title = `${model.title} · KNXplain`;
    s.parts.adopt = null;
    s.parts.adoptReason = null;
    if (model.state === "error") return s.parts.body.replaceChildren(stateBox("error", model.message, () => reload(s)));
    const parts = [functionsPart(model), proposalsPart(s, model), devicesPart(s, model), linksPart(model), changesPart(model)];
    s.parts.body.replaceChildren(...parts.filter(Boolean));
  }

  // --- adopt ---

  async function adoptNow(s) {
    const picks = [...s.picks.values()];
    if (R.adoptProblem(picks) || s.busy) return syncAdopt(s);
    s.busy = true;
    s.parts.adopt.setAttribute("aria-busy", "true");
    const answer = await kit.api("functions.adopt", { body: R.adoptBody(s.data.adoption.digest, picks) });
    s.busy = false;
    if (!s.context.isCurrent()) return;
    const text = answer.ok ? (answer.data.messages[0] || t("Adopted.")) : R.failureText(answer);
    kit.toast(text, answer.ok ? "ok" : "error");
    s.parts.status.textContent = text;
    await reload(s, true);
  }

  // --- load ---

  function freshPicks(s) {
    const proposals = s.data.adoption && Array.isArray(s.data.adoption.proposals) ? s.data.adoption.proposals : [];
    const old = s.picks;
    // A tick and a name the user typed survive a reload; an untouched name follows the server (the numbering can change).
    const pickOf = (p, before) => ({ key: p.key, name: before && before.edited ? before.name : p.name || "", edited: Boolean(before && before.edited),
      roomId: before ? before.roomId : p.room_id || null, picked: Boolean(before && before.picked) });
    s.picks = new Map(proposals.filter((p) => p && typeof p.key === "string").map((p) => [p.key, pickOf(p, old.get(p.key))]));
  }

  async function reload(s, focusHeading = false) {
    const token = s.loads.start();
    const [project, functions, devices, adoption, plans, configurations] = await Promise.all([kit.api("project.get"), kit.api("functions.list"),
      kit.api("devices.list"), kit.api("functions.adoption"), kit.api("draft.list"), kit.api("configuration-draft.summary")]);
    if (!s.loads.isCurrent(token) || !s.context.isCurrent()) return;
    const failed = [project, functions, devices, adoption].find((answer) => !answer.ok);
    if (failed) return s.parts.body.replaceChildren(stateBox("error", R.failureText(failed), () => reload(s)));
    s.data = { project: project.data, functions: functions.data, devices: devices.data, adoption: adoption.data,
      plans: plans.ok ? plans.data : [], configurations: configurations.ok ? configurations.data : [] };
    s.tree = R.roomTree(project.data, devices.data, functions.data, adoption.data);
    s.rooms = R.placeOptions(project.data, true);
    s.places = R.placeOptions(project.data, false);
    if (s.spaceId === null) {
      s.spaceId = R.startSpace(s.tree, loadLast());
      history.replaceState(null, "", roomHref(s.spaceId)); // the tree marks the room, a reload opens it again
    }
    if (s.tree.some((row) => row.id === s.spaceId)) saveLast(s.spaceId);
    if (!s.opened) { // once per visit: the floors above the chosen room open, later clicks of the user decide
      s.collapsed = R.openTo(s.collapsed || R.firstCollapsed(s.tree), s.tree, s.spaceId);
      saveCollapsed(s.collapsed);
      s.opened = true;
    }
    freshPicks(s);
    drawTree(s);
    drawRoom(s);
    if (focusHeading) s.parts.heading.focus({ preventScroll: false });
  }

  function render(arg, context) {
    const spaceId = arg === NO_ROOM_ARG ? R.NO_ROOM : arg || null;
    const s = { context, spaceId, data: null, tree: [], collapsed: loadCollapsed(), opened: false, rooms: [], places: [], picks: new Map(), busy: false, loads: M.createSequence(),
      parts: { tree: el("div", { class: "rv-tree-host" }), heading: el("h1", { tabindex: "-1", text: roomsHeading() }), body: el("div", { class: "rv-body" }),
        status: el("p", { class: "visually-hidden", role: "status", "aria-live": "polite" }) } };
    s.parts.tree.replaceChildren(kit.loadingState(loadingRooms()));
    s.parts.body.replaceChildren(kit.loadingState(loadingRoom()));
    kit.renderWorkspace({ sidebar: [el("h2", { class: "panel-title", text: roomsHeading() }), s.parts.tree], main: [el("div", { class: "view-title" }, s.parts.heading), s.parts.status, s.parts.body],
      sidebarLabel: roomsLabel() });
    return reload(s);
  }

  root.RoomView = { render };
  if (typeof Views !== "undefined") Views.register("rooms", render);
}
