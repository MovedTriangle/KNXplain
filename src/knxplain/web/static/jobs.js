"use strict";

// Pure part of the job list (#jobs and #jobs/<device>): the open changes grouped by change (a link plan over several devices is one
// change), the selection (a device takes all its open changes along), the devices to read again before the review (reading older than
// 24 hours), the joint review of a selection and the batch that programs it. No DOM, no server call: the view model of the answers of jobs.list, configuration-draft.list,
// programming.batch.preview, programming.batch.status, programming.status and draft.dry-run, and the request bodies. A single job is a
// batch of one device, so there is one review and one approval for every run. The server enforces the batch token, the digest, the
// confirmation and the stop at the first failure; this file only keeps the view from asking when the answer is certain to be no.
// Every function never throws and the file also loads in Node (`require`). The DOM part is jobs-view.js.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t, tPlural, locale } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const RUNNING = new Set(["queued", "reading_before", "programming", "reading_after", "resolving"]);
  const RECOVERABLE = new Set(["interrupted", "delivery_unknown", "local_pending", "device_verified"]);
  const jobStatusTexts = () => ({
    queued: t("Job queued"), reading_before: t("Checking the device state"), programming: t("Programming the device"),
    reading_after: t("Reading back the programming"), resolving: t("Clarifying the device state by reading only"),
    completed: t("Programmed, read back and saved locally"),
    simulation_completed: t("Virtual review succeeded; device and stored snapshot unchanged"),
    failed_before_write: t("Stopped before writing"), delivery_unknown: t("Device result unclear; check by reading first"),
    interrupted: t("Job interrupted; clarify the state first"), local_pending: t("Device state confirmed; local adoption still open"),
    completion_pending: t("Intended content confirmed; final restart not verified. A new explicit approval is required."),
    original_confirmed: t("Original device state confirmed; no automatic retry"), device_verified: t("Device state confirmed; local adoption is pending"),
  });
  // The status of a job in the list: a word and a sign (the name of a kit icon), never only a color.
  const statusTable = () => ({
    created: { text: t("Created"), sign: "circle" }, running: { text: t("In progress"), sign: "loader" },
    done: { text: t("Completed"), sign: "check" }, failed: { text: t("Error"), sign: "close" },
  });
  const batchDeviceTexts = () => ({ waiting: t("Waiting"), preparing: t("Being prepared"), running: t("Running"), not_started: t("Not started"), stopped: t("Stopped") });
  const batchTexts = () => ({
    running: t("The devices are processed one after the other."), completed: t("All devices are done."),
    stopped: t("The job stopped at the first error. The remaining devices were not started."),
    interrupted: t("The job was interrupted. Clarify the state of the devices first."),
  });
  const scopeTexts = () => ({ full: t("Complete sequence"), par: t("Parameters only"), grp: t("Groups only"), "par,grp": t("Parameters and groups"), auto: t("Determine scope automatically") });
  const dryRunTexts = () => ({ ok: t("The tables would change"), unchanged: t("Nothing to change: The device already contains these links"), refused: t("Not possible") });
  const stopRule = () => t("The devices are programmed one after the other. The job stops at the first error.");
  const connectionLost = () => t("Check job status after reload, do not program again unchecked.");
  const brokenList = () => t("The jobs could not be read.");
  const brokenReview = () => t("The review could not be read. Please review again.");
  const unknown = () => t("unknown");
  const deviceCount = (count) => tPlural("{count} device", "{count} devices", count);

  const has = (table, key) => typeof key === "string" && Object.prototype.hasOwnProperty.call(table, key);
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value.trim() : "");
  const list = (value) => (Array.isArray(value) ? value : []);
  const objects = (value) => list(value).filter(isObject);
  const textList = (value) => list(value).filter((item) => typeof item === "string" && item.trim()).map((item) => item.trim());
  const stringValues = (value) => (isObject(value) ? Object.fromEntries(Object.entries(value).filter(([, v]) => typeof v === "string")) : {});
  const deviceName = (name) => text(name) || t("Device without a name");

  // --- rules and texts of one programming job ---

  const isRunning = (status) => typeof status === "string" && RUNNING.has(status);
  const canRecover = (job) => isObject(job) && job.simulated === false && typeof job.status === "string" && RECOVERABLE.has(job.status);

  function statusText(status) {
    const texts = jobStatusTexts();
    if (has(texts, status)) return texts[status];
    return text(status) ? t("Status: {status}", { status: text(status) }) : t("Status unknown");
  }

  function jobView(job) {
    const data = isObject(job) ? job : {};
    const running = isRunning(data.status);
    return { id: text(data.job_id), text: t("{status} · Job {id}", { status: statusText(data.status), id: text(data.job_id) || t("without an ID") }), error: text(data.error), running, ended: !running,
      recover: canRecover(data), success: data.success === true, simulated: data.simulated === true };
  }

  // --- the list and the detail of the jobs ---

  function timeText(value) {
    const date = new Date(text(value));
    return Number.isNaN(date.getTime()) ? "" : date.toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" });
  }

  const statusOf = (value) => (has(statusTable(), value) ? value : "created");
  const roomName = (rooms, id) => (isObject(rooms) && has(rooms, id) && text(rooms[id]) ? text(rooms[id]) : t("No room"));

  // One change of jobs.list: its kind as a word, what changes (label), before and after, and where it comes from (note: the function or
  // the text of the link plan; a parameter has none). text is the one-line form for the detail view.
  function changeView(change) {
    const kind = change.kind === "link" ? "link" : "parameter";
    const kindText = kind === "link" ? t("Link") : t("Parameter");
    const label = text(change.label) || kindText;
    const before = text(change.before) || unknown();
    const after = text(change.after) || unknown();
    return { kind, kindText, label, before, after, note: text(change.note), planId: text(change.plan_id), text: `${label}: ${before} → ${after}`,
      notWrittenText: change.written === false ? t("Not written to the device (no memory in the device). Stays in the project.") : "" };
  }

  function row(order, rooms) {
    const status = statusOf(order.status);
    const changes = objects(order.changes).map(changeView);
    const count = changes.length;
    const where = text(order.address) ? ` (${text(order.address)})` : ""; // two devices of the same product differ by their address
    const title = `${deviceName(order.name)}${where}`;
    const countText = tPlural("{count} change", "{count} changes", count);
    const shown = statusTable()[status];
    return { device: text(order.device), title, room: roomName(rooms, order.space_id), count, changes,
      countText, detailsLabel: t("Show {items} of {name}", { items: countText, name: title }),
      time: timeText(order.updated_at), status, statusText: shown.text, sign: shown.sign,
      href: `#jobs/${encodeURIComponent(text(order.device))}`, selectable: status === "created" || (status === "failed" && count > 0) }; // failed without changes: no draft left
  }

  // --- the list by change ---

  const STATUS_ORDER = ["running", "failed", "created", "done"];

  // A link change belongs to its link plan (one function can touch several devices), a parameter change to the draft of its device.
  function groupKey(change, device) {
    if (change.kind === "link") return change.planId ? `plan:${change.planId}` : `link:${device}`;
    return `param:${device}`;
  }

  // The kind stands before the title as a badge ("Parameter", "Verknüpfung"): the title names only the function or the device.
  function groupTitle(change, deviceTitle) {
    if (change.kind !== "link") return deviceTitle;
    return change.note || (change.planId ? t("without a name") : deviceTitle);
  }

  function addToGroup(groups, item, change, order) {
    const key = groupKey(change, item.device);
    if (!groups.has(key)) groups.set(key, { key, kind: change.kind, kindText: change.kindText, title: groupTitle(change, item.title), devices: new Map(), stamps: [] });
    const group = groups.get(key);
    if (!group.devices.has(item.device)) group.devices.set(item.device, { ...item, changes: [] });
    group.devices.get(item.device).changes.push(change);
    if (text(order.updated_at)) group.stamps.push(text(order.updated_at));
  }

  // What takes the whole change back: its link plan, or the parameter draft of its one device. A link without a plan has no way back here.
  function discardOf(group, devices) {
    if (group.key.startsWith("plan:")) return { planId: group.key.slice("plan:".length) };
    if (group.key.startsWith("param:") && devices.length === 1) return { device: devices[0].device };
    return null;
  }

  function finishGroup(group) {
    const devices = [...group.devices.values()];
    const status = STATUS_ORDER.find((name) => devices.some((device) => device.status === name)) || "created";
    const stamp = group.stamps.sort().pop() || "";
    const count = deviceCount(devices.length);
    const name = `${group.kindText} ${group.title}`; // kind and title together, for labels and hints outside the row
    const shown = statusTable()[status];
    return { key: group.key, kind: group.kind, kindText: group.kindText, title: group.title, name, devices, stamp, time: timeText(stamp) || unknown(), status,
      statusText: shown.text, sign: shown.sign, selectable: devices.every((device) => device.selectable), discard: status === "running" ? null : discardOf(group, devices),
      deviceText: count, detailsLabel: t("Show {items} of {name}", { items: count, name }) };
  }

  // orders: the answer of jobs.list, grouped by change: a function that links three devices is one row with three devices. {showDone, rooms}.
  // groups: sorted by status, then newest first. done: the devices whose last real run succeeded (nothing open), only with showDone.
  function changeGroups(orders, options) {
    const chosen = isObject(options) ? options : {};
    if (!Array.isArray(orders)) return { state: "error", message: brokenList(), groups: [], done: [], hidden: 0 };
    const groups = new Map();
    const done = [];
    for (const order of objects(orders).filter((item) => text(item.device))) {
      const item = row(order, chosen.rooms);
      if (item.status === "done") done.push(item);
      for (const change of item.changes) addToGroup(groups, item, change, order);
    }
    const list = [...groups.values()].map(finishGroup).sort((a, b) => (b.stamp > a.stamp ? 1 : b.stamp < a.stamp ? -1 : 0))
      .sort((a, b) => STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status));
    const shownDone = chosen.showDone === true ? done : [];
    const empty = !list.length && !shownDone.length;
    return { state: empty ? "empty" : "ready", message: empty ? t("There are no open changes. Every saved change appears here.") : "",
      groups: list, done: shownDone, hidden: done.length - shownDone.length };
  }

  // The chosen changes and every change that shares a device with them: a device is always programmed with all its open changes.
  // keys: every chosen change, added: the titles of the changes that came in through a shared device, devices: the devices to program.
  function selection(groups, picked) {
    const all = objects(groups);
    const keys = new Set(textList(picked).filter((key) => all.some((group) => group.key === key)));
    const devicesOf = (group) => list(group.devices).map((device) => device.device);
    let grown = true;
    while (grown) {
      const devices = new Set(all.filter((group) => keys.has(group.key)).flatMap(devicesOf));
      const next = all.filter((group) => !keys.has(group.key) && devicesOf(group).some((device) => devices.has(device)));
      next.forEach((group) => keys.add(group.key));
      grown = next.length > 0;
    }
    const manual = new Set(textList(picked));
    const devices = [...new Set(all.filter((group) => keys.has(group.key)).flatMap(devicesOf))];
    return { keys, devices, added: all.filter((group) => keys.has(group.key) && !manual.has(group.key)).map((group) => group.name) };
  }

  // --- the reading before the review ---

  const readingReasons = () => ({ stale: t("Reading older than 24 hours"), missing: t("no reading yet"), invalid: t("Time of the reading unusable") });

  // Which of `devices` must be read again before the review (their reading is not fresh: the 24 hour rule of the server). With a bus they are
  // read at once (read), without one only the virtual check can run and the stale devices are named (noBus).
  function readingPlan(orders, devices, capabilities) {
    const byDevice = new Map(objects(orders).map((order) => [text(order.device), order]));
    const reasons = readingReasons();
    const stale = textList(devices).map((device) => byDevice.get(device)).filter((order) => order && !(isObject(order.reading) && order.reading.transfer_allowed === true))
      .map((order) => {
        const state = isObject(order.reading) ? text(order.reading.state) : "";
        return { device: text(order.device), title: deviceName(order.name), reason: has(reasons, state) ? reasons[state] : t("Reading unknown") };
      });
    const bus = isObject(capabilities) && capabilities.real_available === true;
    return { read: bus ? stale : [], noBus: bus ? [] : stale };
  }

  // What a new reading did to the drafts (answer of configuration.read): the notes of the server word for word, and the plans that no
  // longer apply. The selection can change through it, so the user reads why.
  function readingNotes(answer) {
    const data = isObject(answer) ? answer : {};
    const dropped = textList(data.dropped_plans).length;
    const droppedText = tPlural("{count} planned change no longer applies after the new reading.", "{count} planned changes no longer apply after the new reading.", dropped);
    return [...textList(data.object_changes), ...(dropped ? [droppedText] : [])];
  }

  const readBody = (configs, device) => ({ fingerprint: text((objects(configs).find((config) => text(config.device) === text(device)) || {}).fingerprint) });

  // One job of jobs.list, found by its device. state "ready" | "missing".
  function detailModel(orders, device, rooms) {
    const order = objects(orders).find((item) => text(item.device) === text(device));
    if (!order) return { state: "missing", message: t("There is no job for this device any more.") };
    const job = isObject(order.job) ? order.job : {};
    return { state: "ready", message: "", ...row(order, rooms),
      job: { id: text(job.id), detail: text(job.detail), recover: job.recover === true, checkedText: job.checked === true ? t("Reviewed virtually after the last change.") : "" } };
  }

  // --- the joint review ---

  // The scopes of a virtual run the profile of the device offers, plus "auto" when something other than the full run is possible
  // (not with saved download options: the server refuses that).
  function downloadModes(config) {
    const profile = isObject(config) && isObject(config.device_profile) ? config.device_profile : {};
    const usage = isObject(profile.usage) ? profile.usage : {};
    const values = textList(usage.simulation_download_modes);
    const scopes = scopeTexts();
    const modes = (values.length ? values : ["full"]).map((value) => ({ value, label: has(scopes, value) ? scopes[value] : value, disabled: false }));
    const options = isObject(config) ? Object.keys(stringValues(config.download_options)).length : 0;
    return values.some((value) => value !== "full") ? [...modes, { value: "auto", label: scopes.auto, disabled: options > 0 }] : modes;
  }

  function batchItem(config, mode, scope) {
    const chosen = mode === "real" ? "full" : has(scopeTexts(), scope) ? scope : "full";
    return { device_id: text(config.device), fingerprint: text(config.fingerprint), parameters: chosen === "grp" ? {} : stringValues(config.proposals),
      download_options: stringValues(config.download_options), download_mode: chosen };
  }

  // devices: the chosen device ids. configs: the answer of configuration-draft.list. {mode, modes: {device: scope}} from the expert part.
  // A device without a configuration draft is left out: there is nothing to program.
  function batchBody(devices, configs, options) {
    const chosen = isObject(options) ? options : {};
    const mode = chosen.mode === "real" ? "real" : "simulation";
    const modes = isObject(chosen.modes) ? chosen.modes : {};
    const byDevice = new Map(objects(configs).map((config) => [text(config.device), config]));
    const items = [...new Set(textList(devices))].filter((device) => byDevice.has(device)).map((device) => batchItem(byDevice.get(device), mode, modes[device]));
    return { mode, devices: items };
  }

  const changeLine = (entry) => `${text(entry.label) || t("Parameter")}: ${text(entry.device_value) || unknown()} → ${text(entry.requested) || unknown()}`;

  function communicationLine(change) {
    if (!isObject(change) || !Array.isArray(change.links) || !isObject(change.flags)) return t("Communication change");
    return t("Communication: check {links} and flags for {objects}", { links: tPlural("{count} link", "{count} links", change.links.length),
      objects: tPlural("{count} object", "{count} objects", Object.keys(change.flags).length) });
  }

  function reviewDevice(device) {
    const scopes = scopeTexts();
    const scope = has(scopes, device.download_mode) ? scopes[device.download_mode] : text(device.download_mode) || scopes.full;
    const notWritten = textList(device.not_written);
    return { title: `${deviceName(device.name)} (${text(device.address) || unknown()})`,
      header: t("Serial number {serial} · {scope}. The address is retained.", { serial: text(device.serial_number) || t("not stored"), scope }),
      changes: objects(device.changes).map(changeLine), communication: list(device.communication_changes).map(communicationLine),
      notWritten: notWritten.length ? [t("Not written to the device (no memory in the device): {fields}", { fields: notWritten.join(", ") })] : [] };
  }

  // The answer of programming.batch.preview: every device with its changes, the devices the server left out, and what the user confirms.
  // `real` only for the word "real": an unknown mode is never a real run.
  function reviewModel(preview) {
    if (!isObject(preview) || !text(preview.batch_token) || !text(preview.batch_digest) || !objects(preview.devices).length) return { state: "error", message: brokenReview() };
    const real = preview.mode === "real";
    const devices = objects(preview.devices).map(reviewDevice);
    const count = deviceCount(devices.length);
    const confirmText = real ? t("Program {devices} with the complete programming sequence and final restart. {stopRule}", { devices: count, stopRule: stopRule() })
      : t("Check {devices} on the virtual counterpart only. No device is changed.", { devices: count });
    return { state: "ready", message: "", real, devices, rejected: objects(preview.rejected).map((item) => `${text(item.name) || text(item.device_id) || t("Device")}: ${text(item.detail) || unknown()}`),
      confirmText, startLabel: real ? t("Program {devices} now", { devices: count }) : t("Start virtual review") };
  }

  const canStart = (preview, confirmed) => confirmed === true && isObject(preview) && text(preview.batch_token) !== "" && text(preview.batch_digest) !== "";
  const executeBody = (preview, confirmed) => ({ batch_token: isObject(preview) ? text(preview.batch_token) : "", batch_digest: isObject(preview) ? text(preview.batch_digest) : "",
    confirmed: confirmed === true });

  // --- the batch while it runs and after ---

  function batchDeviceText(entry, stopped) {
    const status = text(entry.status);
    const texts = batchDeviceTexts();
    const base = status === "waiting" && stopped ? texts.not_started : has(texts, status) ? texts[status] : statusText(status);
    return text(entry.detail) ? `${base}: ${text(entry.detail)}` : base;
  }

  // The answer of programming.batch.status. running: ask again. A waiting device of an ended batch did not start.
  function batchView(report) {
    if (!isObject(report)) return { running: false, ended: true, text: connectionLost(), devices: [] };
    const status = text(report.status);
    const running = status === "running";
    const texts = batchTexts();
    return { running, ended: !running, text: has(texts, status) ? texts[status] : statusText(status),
      devices: objects(report.devices).map((entry) => ({ title: text(entry.name) || text(entry.device_id) || t("Device"), statusText: batchDeviceText(entry, !running) })) };
  }

  // --- taking a change back and the dry run of the expert part ---

  function removeNotice(result) {
    const message = isObject(result) && isObject(result.error) ? text(result.error.message) : "";
    if (isObject(result) && result.ok) return { kind: "ok", message: t("The change was undone.") };
    if (isObject(result) && result.status === 409) return { kind: "info", message: `${t("Other changes depend on it.")} ${message}`.trim() };
    return { kind: "error", message: message || t("The change could not be undone.") };
  }

  function dryRunDevice(device) {
    const status = text(device.status);
    const texts = dryRunTexts();
    return { title: deviceName(device.name), status, statusText: has(texts, status) ? texts[status] : t("Result: {status}", { status: status || unknown() }),
      reasons: textList(device.reasons), warnings: textList(device.warnings) };
  }

  // View model of the answer of draft.dry-run: state "ready" | "empty" | "error". It only reads the devices.
  function dryRunView(payload) {
    if (!isObject(payload) || !Array.isArray(payload.devices)) return { state: "error", message: t("The dry run could not be read."), devices: [], note: "" };
    const devices = objects(payload.devices).map(dryRunDevice);
    return { state: devices.length ? "ready" : "empty", message: devices.length ? "" : t("There are no affected devices."), devices, note: t("Nothing was written to the devices.") };
  }

  const jobs = { statusTable, stopRule, connectionLost, isRunning, canRecover, statusText, jobView, changeGroups, selection, readingPlan, readBody, readingNotes, detailModel, downloadModes, batchBody, reviewModel, canStart,
    executeBody, batchView, removeNotice, dryRunView };
  if (typeof module === "object" && module.exports) module.exports = jobs;
  else globalThis.Jobs = jobs;
}
