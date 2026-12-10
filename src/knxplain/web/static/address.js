"use strict";

// Pure part of the address view of KNXplain (#address): new individual addresses for devices and couplers. No DOM, no server
// call: the status texts, the acceptance checkboxes, the request bodies of address.preview and address.execute, and the rules that keep
// a job from starting without the confirmation and every acceptance the review asks for (canExecute) or that offer a rollback
// (jobActions). The server enforces the same rules (review_token, approval_digest, confirmed, accept, open jobs block new previews);
// this file only keeps the view from asking when the answer is certain to be no. No function throws and the file also loads in Node
// (`require`). The DOM part is address-view.js.
// One block, not a wrapper function: strict mode keeps the names private.
{
  const { t } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const STATUS = () => ({
    verified: t("Address changed and confirmed on device"),
    already_at_target: t("Device already has this address"),
    delivery_unknown: t("Device result unclear; clarify by reading first"),
    confirmed_at_original_address: t("Device is confirmed at the old address; no automatic retry"),
    written_pending_restart: t("Written; effective only after a coupler restart. knxplain does not send a restart."),
    forwarding_regression: t("Written, but forwarding to the tunnel has regressed; check for rollback"),
    rolled_back: t("Rolled back; the project remained on the old addresses"),
  });
  const ACCEPTANCE = () => ({
    router_state_unreadable: t("Router state not readable, continue anyway"),
    tunnel_slots_unknown: t("Free tunnel slots unknown"),
    tunnel_slots_contradicted: t("Tunnel slots reported contradictorily"),
  });
  const MODES = new Set(["simulation", "real"]);
  const STRATEGIES = new Set(["keep", "move"]);
  const PATHS = new Set(["auto", "serial", "device_management"]);
  const connectionLost = () => t("Check job status after reload, do not execute again unchecked.");

  const has = (table, key) => typeof key === "string" && Object.prototype.hasOwnProperty.call(table, key);
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value.trim() : "");
  const names = (value) => (Array.isArray(value) ? value.filter((item) => typeof item === "string" && item) : []);
  const choice = (value, allowed, fallback) => (allowed.has(value) ? value : fallback);

  function statusText(status) {
    const status_table = STATUS();
    if (has(status_table, status)) return status_table[status];
    return text(status) ? `Status: ${text(status)}` : t("Status unknown");
  }

  // One checkbox per acceptance the review asks for; the id belongs to its <label for>.
  function acceptanceItems(review) {
    const acceptance_table = ACCEPTANCE();
    const required = isObject(review) ? names(review.acceptance_required) : [];
    return required.map((name) => ({ name, label: has(acceptance_table, name) ? `${acceptance_table[name]} (${name})` : name, id: `address-accept-${name}` }));
  }

  function canExecute(review, confirmed, accepted) {
    if (confirmed !== true || !isObject(review) || !text(review.review_token) || !text(review.approval_digest)) return false;
    const given = new Set(names(accepted));
    return names(review.acceptance_required).every((name) => given.has(name));
  }

  // form: {target, mode, coupler, tunnelStrategy, path}. Strategy and path go to the server only for a coupler.
  function previewBody(form) {
    const values = isObject(form) ? form : {};
    const body = { target_address: text(values.target), mode: choice(values.mode, MODES, "simulation") };
    if (values.coupler !== true) return body;
    return { ...body, tunnel_strategy: choice(values.tunnelStrategy, STRATEGIES, "keep"), path: choice(values.path, PATHS, "auto") };
  }

  function executeBody(review, accepted) {
    const values = isObject(review) ? review : {};
    const given = new Set(names(accepted));
    return { review_token: text(values.review_token), approval_digest: text(values.approval_digest), confirmed: true,
      accept: names(values.acceptance_required).filter((name) => given.has(name)) };
  }

  // Buttons of an open job: reading recovery always, the rollback preview only after a forwarding regression.
  function jobActions(job) {
    if (!isObject(job)) return { recover: false, rollback: false };
    return { recover: true, rollback: job.status === "forwarding_regression" };
  }

  // data: {review, job, running, error} -> "form" | "review" | "running" | "done" | "error"
  function stateOf(data) {
    const values = isObject(data) ? data : {};
    if (text(values.error)) return "error";
    if (values.running === true) return "running";
    if (isObject(values.job)) return "done";
    return isObject(values.review) ? "review" : "form";
  }

  // The text after a failed call. No answer at all (status 0) says nothing about the device: never "failed", only "check after reload".
  function failureText(answer) {
    if (!isObject(answer) || answer.status === 0) return connectionLost();
    return text(isObject(answer.error) ? answer.error.message : "") || t("An error occurred.");
  }

  // An address job needs the stored serial identity; a coupler has its own path and is not read this way.
  function needsSerialRead(device) {
    return isObject(device) && device.identity_only !== true && device.serial_known === false;
  }

  function deviceLabel(device) {
    return `${device.address || t("no address")} · ${device.name || device.id}${device.identity_only ? ` (${t("coupler")})` : ""}`;
  }

  // Option texts by device id: after a job the list is read again and only the texts change, the choice stays.
  function deviceLabels(devices) {
    return Object.fromEntries((Array.isArray(devices) ? devices : []).filter(isObject).map((d) => [d.id, deviceLabel(d)]));
  }

  const api = { statusText, acceptanceItems, canExecute, previewBody, executeBody, jobActions, stateOf, failureText, connectionLost,
    needsSerialRead, deviceLabel, deviceLabels };
  if (typeof module === "object" && module.exports) module.exports = api;
  else globalThis.Address = api;
}
