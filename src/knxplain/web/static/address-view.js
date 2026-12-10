"use strict";

// DOM part of "Adresse vergeben" (#address, under Bus): choose a device or coupler, the new individual address and
// the kind of run, ask for the review, confirm it (plus every acceptance it asks for), run the job and show its status. Open real jobs
// stand above the form with a reading recovery and, after a forwarding regression, the rollback preview. The pure part is address.js.
// Every step is a click of the user: this file never runs a
// job by itself, never repeats a call and never retries a lost connection (it only says so). Server texts are shown word for word.
// State lives in one object `s`, every function at module level gets it as first parameter.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const A = root.Address;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;
  const strategies = () => [["keep", t("Keep tunnel addresses")], ["move", t("Move tunnel addresses to the target line")]];
  const paths = () => [["auto", t("Choose automatically")], ["serial", t("Via the serial number")], ["device_management", t("Via the local device management")]];
  const blockedText = () => t("While a job is open, the server rejects every new preview. Clear the open job first.");
  const intro = () => t("Give a device or coupler a new physical address. Sending happens only after a review and explicit confirmation.");
  const reviewRollback = () => t("Review rollback");

  const chosenDevice = (s) => s.devices.find((device) => device.id === s.chosen) || null;
  const isCoupler = (s) => chosenDevice(s)?.identity_only === true;
  const list = (title, lines) => (lines.length ? [el("h4", { text: title }), el("ul", {}, ...lines.map((line) => el("li", { text: line })))] : []);
  const strings = (value) => (Array.isArray(value) ? value.filter((line) => typeof line === "string") : []);

  // --- result and open jobs ---

  function drawResult(s, report) {
    const items = [el("p", { text: A.statusText(report.status) })];
    const preview = report.project_preview;
    if (preview && preview.address) {
      const objects = tPlural("{count} object remapped", "{count} objects remapped", preview.objects_remapped);
      items.push(el("p", { text: t("Virtual review: {previous} → {address}, {objects}. The project stays unchanged.", { previous: preview.previous_address, address: preview.address, objects }) }));
    } else if (preview && preview.rollback_of) {
      items.push(el("p", { text: t("Virtual rollback reviewed. The project stays unchanged.") }));
    }
    s.parts.job.replaceChildren(...items);
  }

  async function recover(s, jobId, button) {
    setEnabled(button, false);
    s.parts.notice.replaceChildren(kit.loadingState(t("The state is being clarified by reading only …")));
    const answer = await kit.api("address.recover", { params: { job_id: jobId }, body: {} });
    if (!s.context.isCurrent()) return;
    s.parts.notice.replaceChildren(answer.ok ? "" : stateBox("error", A.failureText(answer)));
    if (answer.ok) drawResult(s, answer.data);
    await refresh(s);
  }

  async function rollbackPreview(s, job, button) {
    setEnabled(button, false);
    s.parts.notice.replaceChildren();
    const answer = await kit.api("address.rollback-preview", { params: { job_id: job.job_id }, body: { mode: "real" } });
    if (!s.context.isCurrent()) return;
    setEnabled(button, true);
    if (!answer.ok) return s.parts.notice.replaceChildren(stateBox("error", A.failureText(answer)));
    drawReview(s, answer.data, reviewRollback());
  }

  function jobItem(s, job) {
    const plan = job.plan || {};
    const actions = A.jobActions(job);
    const item = el("li", {}, el("p", { text: `${plan.current_address} → ${plan.target_address}: ${A.statusText(job.status)}` }));
    if (actions.recover) {
      const button = actionButton(t("Clarify state by reading"), () => recover(s, job.job_id, button));
      item.append(button);
    }
    if (actions.rollback) {
      const button = actionButton(reviewRollback(), () => rollbackPreview(s, job, button));
      item.append(button);
    }
    return item;
  }

  function drawJobs(s) {
    const jobs = Array.isArray(s.caps.pending_jobs) ? s.caps.pending_jobs : [];
    s.parts.jobs.replaceChildren(...(jobs.length
      ? [el("h3", { text: t("Open jobs") }), stateBox("info", blockedText()), el("ul", { class: "transfer-jobs" }, ...jobs.map((job) => jobItem(s, job)))]
      : []));
  }

  // --- the review and the run ---

  async function run(s, review, deviceId, button) {
    if (s.sending || !A.canExecute(review, s.confirmed, [...s.accepted])) return;
    s.sending = true;
    setEnabled(button, false);
    const seconds = review.plan?.gateway_self ? review.plan.observation_s : null;
    const running = seconds ? tPlural("The job is running. The observation takes at least {count} second …", "The job is running. The observation takes at least {count} seconds …", seconds) : t("The job is running …");
    s.parts.job.replaceChildren(kit.loadingState(running));
    const answer = await kit.api("address.execute", { params: { address: deviceId }, body: A.executeBody(review, [...s.accepted]) });
    s.sending = false;
    if (!s.context.isCurrent()) return;
    s.parts.review.replaceChildren(); // the review is used up, a new run needs a new one
    if (!answer.ok) s.parts.job.replaceChildren(stateBox("error", A.failureText(answer)));
    else drawResult(s, answer.data);
    await refresh(s);
  }

  function checkbox(s, id, label, onChange) {
    const box = el("input", { type: "checkbox", id });
    box.addEventListener("change", () => onChange(box.checked));
    return el("div", { class: "matrix-check" }, box, el("label", { for: id, text: label }));
  }

  function drawReview(s, review, title = t("Review")) {
    const plan = review.plan || {};
    const deviceId = plan.device_id || s.chosen;
    s.accepted = new Set();
    s.confirmed = false;
    const go = actionButton(review.mode === "real" ? t("Change address now") : t("Run virtually"), () => run(s, review, deviceId, go), "button button-primary");
    const update = () => setEnabled(go, A.canExecute(review, s.confirmed, [...s.accepted]));
    const accept = A.acceptanceItems(review).map((item) => checkbox(s, item.id, item.label, (on) => { on ? s.accepted.add(item.name) : s.accepted.delete(item.name); update(); }));
    const confirm = checkbox(s, "address-confirm", t("I have read the review and confirm exactly this address job."), (on) => { s.confirmed = on; update(); });
    update();
    s.parts.job.replaceChildren();
    s.parts.review.replaceChildren(el("h3", { text: title }),
      el("p", { text: `${plan.current_address} → ${plan.target_address} · ${review.mode === "real" ? t("real on the bus") : t("virtual")} · ${review.service || ""}` }),
      ...(review.device_support_verified === false && !review.network_impact ? [el("p", { class: "hint", text: t("No confirmed address change is documented for this device yet.") })] : []),
      ...list(t("Network impact"), strings(review.network_impact)), ...list(t("Effect in the project"), strings(review.project_effects)),
      ...(accept.length ? [el("h4", { text: t("Explicit acceptances") }), ...accept] : []), confirm,
      el("p", { class: "hint", text: tPlural("The review is valid for {count} second and only once.", "The review is valid for {count} seconds and only once.", review.expires_in_seconds || 300) }), go);
  }

  async function prepare(s, button) {
    s.parts.notice.replaceChildren();
    if (!s.target.trim()) return s.parts.notice.replaceChildren(stateBox("error", t("Please enter the new address.")));
    setEnabled(button, false);
    const body = A.previewBody({ target: s.target, mode: s.mode, coupler: isCoupler(s), tunnelStrategy: s.tunnelStrategy, path: s.path });
    const answer = await kit.api("address.preview", { params: { address: s.chosen }, body });
    if (!s.context.isCurrent()) return;
    setEnabled(button, true);
    if (!answer.ok) return s.parts.notice.replaceChildren(stateBox("error", A.failureText(answer)));
    drawReview(s, answer.data);
  }

  // --- the form ---

  function select(id, options, value, onChange) {
    const node = el("select", { id }, ...options.map(([v, label, disabled]) => el("option", { value: v, text: label, disabled: disabled === true })));
    node.value = value;
    node.addEventListener("change", () => onChange(node.value));
    return node;
  }

  function field(id, label, control) {
    return el("div", { class: "matrix-field" }, el("label", { for: id, text: label }), control);
  }

  function resetReview(s) {
    s.parts.review.replaceChildren();
    s.parts.notice.replaceChildren();
  }

  function drawCouplerFields(s) {
    s.parts.coupler.replaceChildren(...(isCoupler(s) ? [
      field("address-strategy", t("Tunnel addresses"), select("address-strategy", strategies(), s.tunnelStrategy, (v) => { s.tunnelStrategy = v; resetReview(s); })),
      field("address-path", t("Path"), select("address-path", paths(), s.path, (v) => { s.path = v; resetReview(s); })),
    ] : []));
  }

  // Read-only: the serial number becomes the identity of the device in the project. The address job needs it.
  async function readSerial(s, button) {
    setEnabled(button, false);
    s.parts.notice.replaceChildren(kit.loadingState(t("The serial number is being read …")));
    const params = { address: s.chosen };
    const config = await kit.api("configuration.get", { params });
    const answer = config.ok ? await kit.api("devices.identity-read", { params, body: { fingerprint: config.data.fingerprint } }) : config;
    if (!s.context.isCurrent()) return;
    setEnabled(button, true);
    s.parts.notice.replaceChildren(answer.ok
      ? stateBox("info", t("Serial number {serial} read.", { serial: String(answer.data.serial_number || "").toUpperCase() }))
      : stateBox("error", A.failureText(answer)));
    await refresh(s);
  }

  function drawSerialRead(s) {
    if (!A.needsSerialRead(chosenDevice(s))) return s.parts.serial.replaceChildren();
    const button = actionButton(t("Read serial number"), () => readSerial(s, button));
    s.parts.serial.replaceChildren(el("p", { class: "hint", text: t("The serial number of this device is not known yet. Read it from the device first.") }), button);
  }

  // After a job the addresses can have changed: only the option texts follow, the choice and the result stay.
  function relabel(s) {
    const labels = A.deviceLabels(s.devices);
    for (const option of document.querySelectorAll("#address-device option")) {
      if (labels[option.value]) option.textContent = labels[option.value];
    }
    drawSerialRead(s);
  }

  function buildForm(s) {
    const devices = s.devices.map((device) => [device.id, A.deviceLabel(device)]);
    const target = el("input", { id: "address-target", type: "text", inputmode: "decimal", autocomplete: "off", placeholder: t("e.g. 1.1.50"), value: s.target });
    target.addEventListener("input", () => { s.target = target.value; resetReview(s); });
    const modes = [["simulation", t("Review virtually")], ["real", t("Real on the bus"), s.caps.real_available !== true]];
    s.parts.coupler = el("div", { class: "transfer-form" });
    s.parts.serial = el("div", { class: "transfer-serial" });
    const form = el("div", { class: "transfer-form" },
      field("address-device", t("Device"), select("address-device", devices, s.chosen, (v) => { s.chosen = v; drawCouplerFields(s); drawSerialRead(s); resetReview(s); })),
      field("address-target", t("New address"), target),
      field("address-mode", t("Execution"), select("address-mode", modes, s.mode, (v) => { s.mode = v === "real" ? "real" : "simulation"; resetReview(s); })));
    drawCouplerFields(s);
    drawSerialRead(s);
    return [form, s.parts.serial, s.parts.coupler];
  }

  function draw(s) {
    const { host } = s.parts;
    if (!s.devices.length) return host.replaceChildren(stateBox("info", t("The project contains no devices.")));
    s.chosen = s.devices.some((device) => device.id === s.chosen) ? s.chosen : s.devices[0].id;
    s.parts.jobs = el("div", { class: "transfer-job-list" });
    s.parts.notice = el("div", { class: "transfer-notice" });
    s.parts.review = el("div", { class: "transfer-review", "aria-live": "polite" });
    s.parts.job = el("div", { class: "transfer-job", role: "status", "aria-live": "polite" });
    const check = actionButton(t("Review address job"), () => prepare(s, check), "button button-primary");
    host.replaceChildren(s.parts.jobs, ...buildForm(s), el("div", { class: "transfer-actions" }, check), s.parts.notice, s.parts.review, s.parts.job);
    drawJobs(s);
  }

  // Reads the capabilities again after a run, a recovery or a rollback: open jobs come and go. The page stays as it is.
  async function refresh(s) {
    const [caps, devices] = await Promise.all([kit.api("address.capabilities"), kit.api("devices.list")]);
    if (!s.context.isCurrent() || !caps.ok) return;
    s.caps = caps.data;
    drawJobs(s);
    if (devices.ok && Array.isArray(devices.data)) {
      s.devices = devices.data;
      relabel(s);
    }
    await kit.refreshChangeBar();
  }

  async function load(s) {
    const [caps, devices] = await Promise.all([kit.api("address.capabilities"), kit.api("devices.list")]);
    if (!s.context.isCurrent()) return;
    if (!caps.ok || !devices.ok) return s.parts.host.replaceChildren(stateBox("error", A.failureText(caps.ok ? devices : caps), () => load(s)));
    s.caps = caps.data;
    s.devices = Array.isArray(devices.data) ? devices.data : [];
    draw(s);
  }

  // The route #address; context is the route context of the page (isCurrent).
  function render(arg, context) {
    const host = el("div", { class: "transfer-address" });
    kit.renderMain(el("div", { class: "view-title" }, el("h1", { text: t("Assign address") })), el("p", { class: "view-intro", text: intro() }), host);
    const s = { context, caps: {}, devices: [], chosen: "", target: "", mode: "simulation", tunnelStrategy: "keep", path: "auto",
      accepted: new Set(), confirmed: false, sending: false, parts: { host } };
    host.replaceChildren(kit.loadingState(t("Devices and open jobs are loading …")));
    return load(s);
  }

  root.AddressView = { render };
  if (typeof Views !== "undefined") Views.register("address", render);
}
