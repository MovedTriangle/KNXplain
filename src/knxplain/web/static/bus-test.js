"use strict";

// Pure part of the released bus test of KNXplain (the dialog "Send value (test)" of the monitor and the switch "Test on the bus" of the
// logic simulation): the lock (gatewayModel, from GET /api/status: open only for a connected gateway in 10.10.0.0/16), the readiness of
// the dialog form (formState), the request body (sendBody), the texts of the answer (sendModel) and of the send button (sendAction).
// One test telegram, one bit (On or Off), on an address the user typed twice. The server checks everything again; this file only
// keeps the dialog honest. No DOM, no server call. Every function never throws and the file also loads in Node (`require`).
// The DOM part is bus-test-view.js. One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const GUARD_TEXT = "10.10.0.0/16";
  const noGatewayText = () => t("No gateway in the approved network.");
  const offlineText = () => t("The bus is not approved for this server.");
  const unreadableText = () => t("The status of the server could not be read.");
  const OCTET = "(0|[1-9][0-9]{0,2})";
  const IPV4 = new RegExp(`^${OCTET}\\.${OCTET}\\.${OCTET}\\.${OCTET}$`);
  // main 0-31, middle 0-7, sub 0-255, as the server checks it
  const GROUP_ADDRESS = /^(0|[1-9]|[12][0-9]|3[01])\/[0-7]\/(0|[1-9][0-9]?|1[0-9]{2}|2[0-4][0-9]|25[0-5])$/;
  // On and off: the server knows the canonical words "Ein" and "Aus"; they are sent and checked as they are. The interface shows them in
  // its language: valueChoices() pairs each value with its label, shownValue() turns a value of the server into its label.
  const VALUES = ["Ein", "Aus"]; // i18n-ok: canonical values of the server
  const valueChoices = () => [{ value: VALUES[0], label: t("On") }, { value: VALUES[1], label: t("Off") }];
  // Released datapoint types, as the project writes them (the server checks the same whitelist): plain switching only. Alarm (1.005), Auf/Ab (1.008),
  // Öffnen/Schließen (1.009), Start/Stopp (1.010) and every other type stay closed.
  const RELEASED_DPTS = ["1.001", "1.002", "1.003"];
  const dptNames = () => ({ "1.001": t("Switching"), "1.002": t("Boolean"), "1.003": t("Activate") });
  const releasedText = () => t("Only 1.001 (switching), 1.002 (boolean) and 1.003 (activate) are released.");

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value.trim() : "");

  function shownValue(value) {
    const hit = valueChoices().find((choice) => choice.value === value);
    return hit ? hit.label : value;
  }

  // --- the lock ---

  // true only for a dotted IPv4 address (no spaces, no leading zeros) inside 10.10.0.0/16.
  function inGuard(address) {
    const found = typeof address === "string" ? IPV4.exec(address) : null;
    if (!found) return false;
    const octets = found.slice(1).map(Number);
    return octets.every((octet) => octet <= 255) && octets[0] === 10 && octets[1] === 10;
  }

  const lockedGate = (reason, gateway = "") => ({ allowed: false, gateway, reason });

  // The gate of the answer of GET /api/status: {allowed, gateway, reason}. Open for a set gateway in the released network; the send connects
  // on demand, so no connection has to stand yet (available, not connected).
  function gatewayModel(payload) {
    if (!isObject(payload)) return lockedGate(unreadableText());
    const gateway = text(payload.gateway);
    if (!inGuard(gateway)) return lockedGate(noGatewayText());
    if (payload.available !== true) return lockedGate(offlineText(), gateway);
    return { allowed: true, gateway, reason: "" };
  }

  // The gate of the whole answer of kit.api("status"): the status payload when the call worked, else locked with the failure text.
  function gateFromAnswer(answer) {
    if (!isObject(answer)) return lockedGate(unreadableText());
    return answer.ok === true ? gatewayModel(answer.data) : lockedGate(failureText(answer));
  }

  function sendAction(gate, row) {
    const open = isObject(gate) && gate.allowed === true;
    const note = open ? t("Sends exactly one telegram to the gateway {gateway}. The address must be typed again in the dialog.", { gateway: gate.gateway })
      : (isObject(gate) && text(gate.reason)) || noGatewayText();
    return { disabled: !open, address: isObject(row) ? text(row.destination) : "", note };
  }

  // --- the datapoint type ---

  const noType = (message, dpt = "") => ({ dpt, released: false, text: message });

  // The datapoint type of an address from the answer of group-addresses.list: {dpt, released, text}. Anything unreadable is not released.
  function dptState(list, address) {
    const wanted = text(address);
    if (!Array.isArray(list)) return noType(t("The datapoint type could not be read."));
    if (!wanted) return noType(t("Datapoint type: enter the group address first."));
    const found = list.find((item) => isObject(item) && item.address === wanted);
    if (!found) return noType(t("The group address does not belong to the project."));
    const dpt = typeof found.dpt === "string" ? found.dpt : "";
    if (!dpt) return noType(t("Datapoint type: none assigned. The test is not released."));
    if (!RELEASED_DPTS.includes(dpt)) return noType(`${t("Datapoint type: {dpt}. Not released.", { dpt })} ${releasedText()}`, dpt);
    return { dpt, released: true, text: t("Datapoint type: {dpt} ({name})", { dpt, name: dptNames()[dpt] }) };
  }

  // --- the form ---

  function problemOf(form, gate) {
    const address = text(form.address);
    if (!text(form.gateway)) return t("Please enter the gateway.");
    if (text(form.gateway) !== gate.gateway) return t("The gateway must be the connected gateway {gateway}.", { gateway: gate.gateway });
    if (!GROUP_ADDRESS.test(address)) return t("Please enter a valid group address, for example 1/1/3.");
    if (!RELEASED_DPTS.includes(form.dpt)) return `${t("The datapoint type of the address is not released.")} ${releasedText()}`;
    if (!VALUES.includes(text(form.value))) return t("Please choose the value On or Off.");
    if (!text(form.confirm)) return t("Please type the group address again to confirm.");
    return text(form.confirm) === address ? "" : t("The repeated address does not match the group address.");
  }

  // {allowed, reason} of the dialog form {gateway, address, value, confirm}: the first problem as text, "" when the form can be sent.
  function formState(form, gate) {
    if (!isObject(gate) || gate.allowed !== true) return { allowed: false, reason: (isObject(gate) && text(gate.reason)) || noGatewayText() };
    const reason = problemOf(isObject(form) ? form : {}, gate);
    return { allowed: reason === "", reason };
  }

  function sendBody(form) {
    const from = isObject(form) ? form : {};
    return { gateway: text(from.gateway), group_address: text(from.address), value: text(from.value), confirmed_address: text(from.confirm) };
  }

  // --- the answer ---

  function sentText(ga, value, dpt) {
    if (!ga || !value) return t("Sent.");
    const values = { value: shownValue(value), address: ga, dpt };
    return dpt ? t("Sent: “{value}” to {address} (DPT {dpt}).", values) : t("Sent: “{value}” to {address}.", values);
  }

  // {state: "sent" | "error", message} of the answer of bus-test.send. An answer without `sent: true` is never shown as sent.
  function sendModel(payload) {
    if (!isObject(payload) || payload.sent !== true) return { state: "error", message: t("The server did not confirm the send. Please check the monitor.") };
    const dpt = text(payload.dpt);
    if (dpt && !RELEASED_DPTS.includes(dpt)) return { state: "sent", message: t("Sent. The datapoint type {dpt} is not one of the released types. Please check the monitor.", { dpt }) };
    return { state: "sent", message: `${sentText(text(payload.ga), text(payload.value), dpt)} ${t("The answer appears in the monitor.")}` };
  }

  function failureText(result) {
    const message = isObject(result) && isObject(result.error) ? text(result.error.message) : "";
    return message || t("The request failed.");
  }

  const busTest = { inGuard, gatewayModel, gateFromAnswer, dptState, RELEASED_DPTS, formState, sendBody, sendModel, sendAction, failureText, GUARD_TEXT, noGatewayText, VALUES, valueChoices };
  if (typeof module === "object" && module.exports) module.exports = busTest;
  else globalThis.BusTest = busTest;
}
