"use strict";

// DOM part of the job list (#jobs, one row per change: a function over three devices is one row) and of one device (#jobs/<device>): the
// changes as "before → after", the way to take a change back, and one joint review with one approval for the chosen devices. Before the
// review "Prüfen" reads every chosen device whose reading is not fresh (only reading, never writing). The batch runs the devices one after
// the other and stops at the first failure (server). Every step starts with a click of the user: this file never starts a run by itself,
// never repeats a call after an error and never retries a lost connection (it only says so). The pure part is jobs.js.
// State lives in one object `s`; every load has its own sequence counter, so a late answer never overwrites a newer one.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const J = root.Jobs;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;
  const POLL_MS = 1000;
  const intro = () => t("Every saved change is a job of its device. Programming happens only after a review and your explicit confirmation.");
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const disabled = (button) => button.getAttribute("aria-disabled") === "true";

  // --- the joint review and the batch ---

  function blockReason(s) {
    if (s.caps.busy === true || (Array.isArray(s.caps.pending_jobs) && s.caps.pending_jobs.length)) return t("Finish the running or unresolved job first.");
    return s.chosen().length ? "" : t("Select at least one job first.");
  }

  function syncCheck(s) {
    const reason = blockReason(s);
    setEnabled(s.parts.check, reason === "");
    s.parts.reason.textContent = reason;
  }

  function resetReview(s) {
    s.preview = null;
    s.parts.review.replaceChildren();
    syncCheck(s);
  }

  function modePart(s) {
    const box = el("input", { type: "checkbox", id: "jobs-virtual" });
    box.checked = s.mode !== "real";
    box.disabled = s.caps.real_available !== true;
    box.addEventListener("change", () => { s.mode = box.checked ? "simulation" : "real"; resetReview(s); });
    const hint = s.caps.real_available === true ? t("Without the check mark, the devices are programmed.") : t("No gateway is set: only the virtual review is possible.");
    return el("div", { class: "jobs-mode" }, el("div", { class: "matrix-check" }, box, el("label", { for: box.id, text: t("Review virtually only") })), el("p", { class: "hint", text: hint }));
  }

  function checkPart(s) {
    s.parts.check = actionButton(t("Check"), () => { if (!disabled(s.parts.check)) prepare(s); }, "button button-primary");
    s.parts.reason = el("p", { class: "hint", role: "status" });
    s.parts.review = el("div", { class: "jobs-review", "aria-live": "polite" });
    const part = el("section", { class: "card jobs-run", "aria-label": t("Check and program") }, el("h2", { class: "panel-title", text: t("Check and program") }),
      modePart(s), el("div", { class: "transfer-actions" }, s.parts.check, s.parts.reason), s.parts.review);
    syncCheck(s);
    return part;
  }

  // Reads every chosen device whose reading is not fresh, one after the other, before the review: the user does not have to find and
  // read them first. Reading only reads the device. The first failure stops: nothing is reviewed on an old reading.
  async function readStale(s, items) {
    const notes = [];
    for (const [index, item] of items.entries()) {
      s.parts.notice.replaceChildren(kit.loadingState(t("{title} is being read ({index} of {total}, {reason}) …", { title: item.title, index: index + 1, total: items.length, reason: item.reason })));
      const answer = await kit.api("configuration.read", { params: { address: item.device }, body: J.readBody(s.configs, item.device) });
      if (!s.context.isCurrent()) return false;
      if (!answer.ok) {
        s.parts.notice.replaceChildren(stateBox("error", t("{title} could not be read: {message} Nothing was checked.", { title: item.title, message: answer.error.message })));
        return false;
      }
      notes.push(...J.readingNotes(answer.data));
    }
    s.parts.notice.replaceChildren(el("p", { text: t("Read again: {titles}.", { titles: items.map((item) => item.title).join(", ") }) }),
      notes.length ? el("ul", {}, ...notes.map((text) => el("li", { text }))) : "");
    s.reading = null; // the panel of the detail view shows the new age
    await reload(s, false); // a new reading changes the fingerprints of the drafts
    await kit.refreshChangeBar();
    return true;
  }

  async function prepare(s) {
    setEnabled(s.parts.check, false);
    const plan = J.readingPlan(s.orders, s.chosen(), s.caps);
    if (plan.read.length && !(await readStale(s, plan.read))) return syncCheck(s);
    if (!s.context.isCurrent()) return;
    setEnabled(s.parts.check, false);
    s.noBus = plan.noBus;
    s.parts.review.replaceChildren(kit.loadingState(t("The jobs are being checked …")));
    const body = J.batchBody(s.chosen(), s.configs, { mode: s.mode, modes: s.modes });
    if (!body.devices.length) return s.parts.review.replaceChildren(stateBox("info", t("There is no draft left for the selection. Please reload."), () => reload(s)));
    const answer = await kit.api("programming.batch.preview", { body });
    if (!s.context.isCurrent()) return;
    syncCheck(s);
    if (!answer.ok) return s.parts.review.replaceChildren(...[stateBox("error", answer.error.message), noBusNote(s)].filter(Boolean));
    s.preview = answer.data;
    drawReview(s, answer.data);
  }

  // Without a bus the stale readings cannot be renewed: the review (or its error) names the devices that use the stored reading.
  function noBusNote(s) {
    if (!(s.noBus || []).length) return null;
    return el("div", { class: "state state-info" }, el("p", { text: t("Without a bus, KNXplain cannot read again. The virtual review uses the stored reading of:") }),
      el("ul", {}, ...s.noBus.map((item) => el("li", { text: `${item.title} (${item.reason})` }))));
  }

  function reviewDevice(device) {
    return el("li", { class: "transfer-item" }, el("h4", { text: device.title }), el("p", { class: "hint", text: device.header }),
      device.changes.length ? el("ul", {}, ...device.changes.map((text) => el("li", { text }))) : el("p", { class: "hint", text: t("No parameter change.") }),
      ...device.communication.map((text) => el("p", { text })), ...device.notWritten.map((text) => el("p", { class: "hint", text })));
  }

  function drawReview(s, preview) {
    const view = J.reviewModel(preview);
    if (view.state === "error") return s.parts.review.replaceChildren(stateBox("error", view.message));
    const box = el("input", { type: "checkbox", id: "jobs-confirm" });
    const go = actionButton(view.startLabel, () => start(s, preview, box), "button button-primary");
    setEnabled(go, false);
    box.addEventListener("change", () => setEnabled(go, J.canStart(preview, box.checked)));
    const rejected = view.rejected.length ? el("div", { class: "state state-info", role: "status" }, el("h4", { text: t("Not in the review") }),
      el("ul", {}, ...view.rejected.map((text) => el("li", { text })))) : null;
    const old = noBusNote(s);
    const parts = [el("h3", { tabindex: "-1", text: t("Overall review") }), old, el("ul", { class: "transfer-list" }, ...view.devices.map(reviewDevice)), rejected,
      el("div", { class: "matrix-check" }, box, el("label", { for: box.id, text: view.confirmText })), go];
    s.parts.review.replaceChildren(...parts.filter(Boolean)); // replaceChildren(null) would print "null"
    s.parts.review.querySelector("h3").focus();
  }

  async function start(s, preview, box) {
    if (!J.canStart(preview, box.checked) || s.running) return;
    s.running = true;
    box.disabled = true;
    s.parts.notice.replaceChildren(kit.loadingState(t("The job is being started …")));
    const answer = await kit.api("programming.batch.execute", { body: J.executeBody(preview, true) });
    s.preview = null; // the approval is used up: a failed start needs a new review
    s.parts.review.replaceChildren();
    if (!answer.ok) {
      s.running = false;
      if (s.context.isCurrent()) s.parts.notice.replaceChildren(stateBox("error", t("The job was not started. {message}", { message: answer.error.message })));
      return;
    }
    await watch(s, answer.data.batch_id);
  }

  function drawBatch(s, report) {
    const view = J.batchView(report);
    s.parts.notice.replaceChildren(el("p", { text: view.text }), el("ul", {}, ...view.devices.map((device) => el("li", { text: `${device.title}: ${device.statusText}` }))));
    return view;
  }

  async function watch(s, batchId) {
    while (s.context.isCurrent()) {
      const answer = await kit.api("programming.batch.status", { params: { batch_id: batchId } });
      if (!s.context.isCurrent()) return;
      if (!answer.ok) {
        s.running = false;
        return s.parts.notice.replaceChildren(stateBox("error", `${J.connectionLost()} ${answer.error.message}`));
      }
      if (!drawBatch(s, answer.data).running) break;
      await wait(POLL_MS);
    }
    s.running = false;
    await reload(s, false);
    await kit.refreshChangeBar();
  }

  // --- one change, the same in the list and in the detail ---

  // Kind as a word, what changes, before and after, and where the change comes from (function or link plan).
  function changeBody(change) {
    return el("div", { class: "jobs-change-body" }, el("p", {}, el("span", { class: "badge", text: change.kindText }), " ", el("strong", { text: change.label })),
      el("p", { class: "jobs-before-after" }, el("span", { class: "hint", text: `${t("before")} ` }), change.before, el("span", { "aria-hidden": "true", text: " → " }),
        el("span", { class: "visually-hidden", text: ", " }), el("span", { class: "hint", text: `${t("after")} ` }), change.after),
      change.note ? el("p", { class: "hint", text: t("from {note}", { note: change.note }) }) : null, change.notWrittenText ? el("p", { class: "hint", text: change.notWrittenText }) : null);
  }

  // --- the list, one row per change ---

  // The boxes follow the selection: a change the user chose is ticked, a change that comes along through a shared device is ticked and
  // locked (unticking the chosen one frees it again). The hint names those that came along.
  function syncPicks(s) {
    const chosen = J.selection(s.groups, [...s.picked]);
    s.chosen = () => chosen.devices;
    for (const [key, box] of s.boxes) {
      box.checked = chosen.keys.has(key);
      box.disabled = !s.groups.find((group) => group.key === key).selectable || (chosen.keys.has(key) && !s.picked.has(key));
    }
    if (s.parts.added) s.parts.added.textContent = chosen.added.length ? t("Also selected because the same devices are affected: {titles}.", { titles: chosen.added.join(", ") }) : "";
  }

  function pickBox(s, group) {
    const box = el("input", { type: "checkbox", id: `jobs-pick-${s.boxes.size}`, "aria-label": t("Select {name}", { name: group.name }), "aria-describedby": "jobs-added" });
    box.addEventListener("change", () => {
      if (box.checked) s.picked.add(group.key); else s.picked.delete(group.key);
      syncPicks(s);
      resetReview(s);
    });
    s.boxes.set(group.key, box);
    return box;
  }

  function statusCell(item) {
    return el("td", { class: `jobs-status jobs-status-${item.status}` }, kit.icon(item.sign, 16), " ", item.statusText);
  }

  // The number of devices is a disclosure button: it opens a row below with every device and its part of the change. Open rows stay open.
  function devicesCell(s, group, details) {
    const button = el("button", { type: "button", class: "button jobs-toggle", "aria-expanded": String(s.open.has(group.key)), "aria-controls": details.id,
      "aria-label": group.detailsLabel }, group.deviceText);
    button.addEventListener("click", () => {
      const open = !s.open.has(group.key);
      if (open) s.open.add(group.key); else s.open.delete(group.key);
      button.setAttribute("aria-expanded", String(open));
      details.hidden = !open;
    });
    return el("td", {}, button);
  }

  function deviceBlock(device) {
    return el("li", { class: "jobs-device" }, el("p", {}, el("a", { href: device.href, text: device.title }), el("span", { class: "hint", text: ` · ${device.room} · ` }),
      kit.icon(device.sign, 16), " ", device.statusText),
    el("ul", { class: "rv-list jobs-changes" }, ...device.changes.map((change) => el("li", { class: "jobs-change" }, changeBody(change)))));
  }

  async function discardGroup(s, group) {
    const { planId, device } = group.discard;
    const answer = planId ? await kit.api("draft.remove", { params: { plan_id: planId } }) : await kit.api("configuration-draft.remove", { params: { address: device } });
    const notice = J.removeNotice(answer);
    kit.toast(notice.message, notice.kind);
    await reload(s, false);
    await kit.refreshChangeBar();
  }

  function actionCell(s, group) {
    if (!group.discard) return el("td");
    const label = t("Discard {name}", { name: group.name });
    const button = el("button", { type: "button", class: "icon-button", title: label, "aria-label": label }, kit.icon("trash-2"));
    button.addEventListener("click", () => discardGroup(s, group));
    return el("td", {}, button);
  }

  function groupRows(s, group, index) {
    const details = el("tr", { class: "jobs-details", id: `jobs-details-${index}`, hidden: !s.open.has(group.key) },
      el("td", { colspan: "6" }, el("ul", { class: "rv-list" }, ...group.devices.map(deviceBlock))));
    const main = el("tr", {}, el("td", {}, pickBox(s, group)), el("th", { scope: "row" }, el("span", { class: "badge", text: group.kindText }), " ", group.title),
      devicesCell(s, group, details), el("td", { class: "jobs-time", text: group.time }), statusCell(group), actionCell(s, group));
    return [main, details];
  }

  function table(s, groups) {
    const head = [t("Selection"), t("Change"), t("Devices"), t("Time"), t("Status"), t("Actions")].map((text) => el("th", { scope: "col", text }));
    return el("table", { class: "jobs-table" }, el("caption", { class: "visually-hidden", text: t("Open changes") }), el("thead", {}, el("tr", {}, ...head)),
      el("tbody", {}, ...groups.flatMap((group, index) => groupRows(s, group, index))));
  }

  function donePart(done) {
    if (!done.length) return null;
    return el("section", { class: "card", "aria-label": t("Completed") }, el("h2", { class: "panel-title", text: t("Completed") }),
      el("ul", { class: "rv-list" }, ...done.map((item) => el("li", {}, el("p", {}, el("a", { href: item.href, text: item.title }), el("span", { class: "hint", text: ` · ${item.room} · ${item.time}` }))))));
  }

  function filterPart(s, model) {
    const box = el("input", { type: "checkbox", id: "jobs-done" });
    box.checked = s.showDone;
    box.addEventListener("change", () => { s.showDone = box.checked; drawList(s); s.parts.body.querySelector("#jobs-done").focus(); });
    const label = s.showDone ? t("Show completed") : t("Show completed ({count})", { count: model.hidden });
    return el("div", { class: "matrix-check" }, box, el("label", { for: box.id, text: label }));
  }

  function drawList(s) {
    const model = J.changeGroups(s.orders, { showDone: s.showDone, rooms: s.rooms });
    if (model.state === "error") return s.parts.body.replaceChildren(stateBox("error", model.message, () => reload(s)));
    s.groups = model.groups;
    for (const key of [...s.picked]) if (!s.groups.some((group) => group.key === key && group.selectable)) s.picked.delete(key);
    s.boxes = new Map();
    s.parts.added = el("p", { class: "hint", id: "jobs-added", role: "status" });
    const content = model.state === "empty" ? stateBox("info", model.message) : model.groups.length ? table(s, model.groups) : null;
    syncPicks(s);
    s.parts.body.replaceChildren(...[filterPart(s, model), content, s.parts.added, donePart(model.done),
      model.groups.some((group) => group.selectable) ? checkPart(s) : null].filter(Boolean));
  }

  // --- one job ---

  async function takeBack(s, change) {
    const answer = change.planId ? await kit.api("draft.remove", { params: { plan_id: change.planId } })
      : await kit.api("configuration-draft.remove", { params: { address: s.device } });
    const notice = J.removeNotice(answer);
    kit.toast(notice.message, notice.kind);
    await reload(s, true);
    await kit.refreshChangeBar();
  }

  function changeItem(s, change) {
    const label = change.planId ? t("Undo") : t("Discard parameter draft");
    const button = actionButton(label, () => takeBack(s, change));
    button.setAttribute("aria-label", `${label}: ${change.text}`);
    return el("li", { class: "jobs-change" }, changeBody(change), button);
  }

  function changesPart(s, detail) {
    const firstParameter = detail.changes.findIndex((change) => change.kind === "parameter");
    const items = detail.changes.map((change, index) => (change.kind === "link" || index === firstParameter ? changeItem(s, change) : el("li", { class: "jobs-change" }, changeBody(change))));
    return el("section", { class: "card", "aria-label": t("Changes") }, el("h2", { class: "panel-title", text: t("Changes (before → after)") }),
      items.length ? el("ul", { class: "rv-list" }, ...items) : el("p", { class: "hint", text: t("No open change.") }));
  }

  async function recover(s, jobId) {
    const answer = await kit.api("programming.recover", { params: { job_id: jobId }, body: {} });
    kit.toast(answer.ok ? t("The state of the device is being clarified by reading.") : answer.error.message, answer.ok ? "ok" : "error");
    await reload(s, false);
  }

  function jobPart(s, detail) {
    const { job } = detail;
    const lines = [job.detail ? el("p", { text: t("Last error: {detail}", { detail: job.detail }) }) : null, job.checkedText ? el("p", { class: "hint", text: job.checkedText }) : null,
      job.recover ? actionButton(t("Clarify state by reading"), () => recover(s, job.id)) : null].filter(Boolean);
    return lines.length ? el("section", { class: "card", "aria-label": t("Last run") }, el("h2", { class: "panel-title", text: t("Last run") }), ...lines) : null;
  }

  function scopeSelect(s, config) {
    const select = el("select", { id: "jobs-scope" }, ...J.downloadModes(config).map((mode) => el("option", { value: mode.value, text: mode.label, disabled: mode.disabled })));
    select.value = s.modes[s.device] || "full";
    select.addEventListener("change", () => { s.modes[s.device] = select.value; resetReview(s); });
    return el("div", { class: "matrix-field" }, el("label", { for: select.id, text: t("Scope (virtual only, real runs are always complete)") }), select);
  }

  async function dryRun(s, button, host) {
    if (disabled(button)) return;
    setEnabled(button, false);
    host.replaceChildren(kit.loadingState(t("The affected devices are being read …")));
    const answer = await kit.api("draft.dry-run", { body: {} });
    setEnabled(button, true);
    if (!s.context.isCurrent()) return;
    const view = answer.ok ? J.dryRunView(answer.data) : { state: "error", message: answer.error.message };
    if (view.state !== "ready") return host.replaceChildren(stateBox(view.state === "error" ? "error" : "info", view.message));
    host.replaceChildren(el("p", { class: "hint", text: view.note }), el("ul", { class: "transfer-list" }, ...view.devices.map((device) =>
      el("li", { class: "transfer-item" }, el("h4", { text: device.title }), el("p", { text: device.statusText }), ...device.reasons.map((text) => el("p", { text }))))));
  }

  function expertPart(s) {
    const config = s.configs.find((item) => item && item.device === s.device) || null;
    const host = el("div", { "aria-live": "polite" });
    const button = actionButton(t("Dry run: calculate new tables"), () => dryRun(s, button, host));
    return el("details", { class: "card jobs-expert" }, el("summary", { text: t("For experts") }), config ? scopeSelect(s, config) : null,
      el("p", { class: "hint", text: t("The dry run reads the affected devices and calculates their new tables. It writes nothing.") }), button, host);
  }

  function readingPart(s) {
    const reader = root.ReadingView.create({ deviceId: s.device, isCurrent: () => s.context.isCurrent(), onReading: () => {}, onRead: () => reload(s, false) });
    reader.refresh();
    return reader.node;
  }

  function drawDetail(s) {
    const detail = J.detailModel(s.orders, s.device, s.rooms);
    s.chosen = () => (detail.state === "ready" && detail.selectable ? [s.device] : []);
    if (detail.state !== "ready") {
      s.parts.heading.textContent = t("Job");
      return s.parts.body.replaceChildren(stateBox("info", detail.message), el("p", {}, el("a", { href: "#jobs", text: t("To all jobs") })));
    }
    s.parts.heading.textContent = detail.title;
    document.title = t("{title} · Jobs · KNXplain", { title: detail.title });
    const meta = el("p", {}, `${detail.room} · ${detail.countText} · `, kit.icon(detail.sign, 16), " ", detail.statusText);
    s.parts.body.replaceChildren(...[el("p", {}, el("a", { href: "#jobs", text: t("To all jobs") })), meta, changesPart(s, detail), jobPart(s, detail),
      s.reading || (s.reading = readingPart(s)), detail.selectable ? checkPart(s) : null, detail.selectable ? expertPart(s) : null].filter(Boolean));
  }

  // --- load ---

  async function reload(s, focusHeading = false) {
    const token = s.loads.start();
    const [orders, configs, caps, project] = await Promise.all([kit.api("jobs.list"), kit.api("configuration-draft.list"), kit.api("programming.capabilities"), kit.api("project.get")]);
    if (!s.loads.isCurrent(token) || !s.context.isCurrent()) return;
    const failed = [orders, configs, caps].find((answer) => !answer.ok);
    if (failed) return s.parts.body.replaceChildren(stateBox("error", failed.error.message, () => reload(s)));
    s.orders = orders.data;
    s.configs = Array.isArray(configs.data) ? configs.data : [];
    s.caps = caps.data || {};
    s.rooms = project.ok ? Object.fromEntries(root.Room.placeOptions(project.data, false).map((row) => [row.id, row.label])) : {};
    if (s.running) return; // a batch is watched: its status stays on the page until it ends
    if (s.device) drawDetail(s);
    else drawList(s);
    if (focusHeading) s.parts.heading.focus({ preventScroll: false });
  }

  function render(arg, context) {
    const s = { context, device: arg || "", orders: [], configs: [], caps: {}, rooms: {}, picked: new Set(), open: new Set(), groups: [], boxes: new Map(), noBus: [], chosen: () => [], showDone: false, mode: "simulation",
      modes: {}, preview: null, running: false, reading: null, loads: M.createSequence(),
      parts: { heading: el("h1", { tabindex: "-1", text: t("Jobs") }), body: el("div", { class: "jobs-body" }),
        notice: el("div", { class: "jobs-notice", role: "status", "aria-live": "polite" }) } };
    s.parts.body.replaceChildren(kit.loadingState(t("The jobs are loading …")));
    kit.renderMain(el("div", { class: "view-title" }, s.parts.heading), el("p", { class: "view-intro", text: intro() }), s.parts.notice, s.parts.body);
    return reload(s, true);
  }

  root.JobsView = { render };
  if (typeof Views !== "undefined") Views.register("jobs", render);
}
