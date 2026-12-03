"use strict";

// Pure part of the logic simulation view of KNXplain (#test, board "Logiksimulation und Testfälle"): the view models of the answers of
// logic-sim.run (simModel), logic-sim.senders (sendersModel) and logic-sim.cases.list (casesModel), the request bodies (runBody, caseBody),
// the rule for saving a case (saveState) and the texts. The simulation only computes: nothing is saved and nothing reaches the bus. "Test on the bus"
// is off unless the gate of the released bus test is open (busTestModel). No DOM, no server call. Every function never throws and the file also loads in Node
// (`require`). The DOM part is logic-sim-view.js.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t, tPlural } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const QUERY_MAX = 80; // longest search text the server accepts (logic.MAX_QUERY)
  const NAME_MAX = 80; // longest case name (logic_cases.MAX_NAME)
  // On and off: the server knows the canonical words "Ein" and "Aus" (transport.plain_text); they are sent and stored in test cases.
  // The interface shows them in its language: presets() pairs each value with its label, canonicalValue() turns a label (or the value
  // itself, any case) back into the value before a request, shownValue() turns a value from the server into its label.
  const presets = () => [{ value: "Ein", label: t("On") }, { value: "Aus", label: t("Off") }]; // i18n-ok: canonical values of the server
  const unknown = () => t("unknown");
  const noStepText = () => t("Step without text");
  const HEX_BYTES = 16;

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value.trim() : "");
  const oneLine = (value) => (typeof value === "string" ? value.split(/\s+/).filter(Boolean).join(" ") : "");
  const objects = (value) => (Array.isArray(value) ? value.filter(isObject) : []);
  const same = (first, second) => first.toLowerCase() === second.toLowerCase();

  function canonicalValue(value) {
    const wanted = oneLine(value);
    const hit = presets().find((preset) => same(preset.label, wanted) || same(preset.value, wanted));
    return hit ? hit.value : wanted;
  }

  function shownValue(value) {
    const found = text(value);
    const hit = presets().find((preset) => same(preset.value, found));
    return hit ? hit.label : found;
  }

  // --- the simulation ---

  function stepView(step) {
    const index = Number.isInteger(step.t) && step.t >= 0 ? step.t : null;
    return { t: index, tText: index === null ? t("Step") : t("Step {number}", { number: index + 1 }), text: text(step.text) || noStepText(), ga: text(step.ga) };
  }

  function reactionView(reaction) {
    const id = text(reaction.object_id);
    const owner = text(reaction.function_id);
    return { objectId: id, label: text(reaction.label) || t("Object {id}", { id }), value: shownValue(reaction.value) || unknown(), ga: text(reaction.ga),
      focusHref: owner ? `#focus/${encodeURIComponent(owner)}` : null };
  }

  const reactionSummary = (count) => (count ? tPlural("{count} reaction", "{count} reactions", count) : t("No reaction: nobody receives the value."));

  // View model of the answer of logic-sim.run. state: "ready" | "empty" (no steps) | "error". Never throws.
  function simModel(payload) {
    if (!isObject(payload) || !Array.isArray(payload.steps) || !Array.isArray(payload.reactions)) {
      return { state: "error", message: t("The simulation could not be read."), steps: [], reactions: [], summary: "" };
    }
    const steps = objects(payload.steps).map(stepView);
    const reactions = objects(payload.reactions).filter((reaction) => text(reaction.object_id)).map(reactionView);
    if (!steps.length) return { state: "empty", message: t("No steps: the simulation produced nothing."), steps, reactions, summary: "" };
    return { state: "ready", message: "", steps, reactions, summary: reactionSummary(reactions.length) };
  }

  // --- the senders ---

  function senderView(item) {
    const where = [text(item.room), text(item.address) ? t("sends on {address}", { address: text(item.address) }) : ""].filter(Boolean).join(" · ");
    return { id: text(item.id), label: text(item.label) || text(item.id), hint: where };
  }

  // View model of the answer of logic-sim.senders. state: "ready" | "empty" | "error". Never throws.
  function sendersModel(payload) {
    if (!isObject(payload) || !Array.isArray(payload.items)) return { state: "error", message: t("The sending objects could not be read."), items: [], total: 0, hint: "" };
    const items = objects(payload.items).filter((item) => text(item.id)).map(senderView);
    const total = Number.isInteger(payload.total) && payload.total >= items.length ? payload.total : items.length;
    return { state: items.length ? "ready" : "empty", message: items.length ? "" : t("No sending object found."), items, total,
      hint: total > items.length ? t("{shown} of {total} are shown. Narrow the search.", { shown: items.length, total }) : "" };
  }

  // --- the cases ---

  // The words of the two results the server knows (status "passed" and "deviation").
  const resultTexts = () => ({ passed: t("Passed"), deviation: t("Deviation") });

  // "<label or id>: “<value>”" for each expectation the server sent (an odd entry without an object id is skipped).
  function expectLines(expect) {
    return objects(expect).filter((entry) => text(entry.object_id)).map((entry) => t("{name}: “{value}”", { name: text(entry.label) || text(entry.object_id), value: shownValue(entry.value) || unknown() }));
  }

  function statusText(result, known) {
    if (known) return resultTexts()[result.status];
    return text(result.status) ? t("Result: {status}", { status: text(result.status) }) : t("Result unknown");
  }

  function caseView(item) {
    const result = isObject(item.result) ? item.result : {};
    const known = result.status === "passed" || result.status === "deviation";
    const stimulus = isObject(item.stimulus) ? item.stimulus : {};
    const count = Array.isArray(item.expect) ? item.expect.length : 0;
    const sender = text(item.stimulus_label) || text(stimulus.sender_object_id); // the names come from the server, the id is the fallback
    return { id: text(item.id), name: text(item.name) || t("Test case without a name"), status: known ? result.status : "unknown",
      statusText: statusText(result, known), detail: text(result.detail),
      stimulusText: sender ? t("“{value}” from {sender}", { value: shownValue(stimulus.value) || unknown(), sender }) : t("No trigger"),
      expectText: tPlural("{count} expectation", "{count} expectations", count), expectLines: expectLines(item.expect) };
  }

  function caseSummary(cases) {
    const count = (status) => cases.filter((item) => item.status === status).length;
    const [passed, deviation, other] = [count("passed"), count("deviation"), count("unknown")];
    const parts = [passed ? t("{count} passed", { count: passed }) : "", deviation ? t("{count} with deviation", { count: deviation }) : "",
      other ? t("{count} without known result", { count: other }) : ""];
    return parts.filter(Boolean).join(", ");
  }

  // View model of the answer of logic-sim.cases.list. state: "ready" | "empty" | "error". Never throws.
  function casesModel(payload) {
    if (!Array.isArray(payload)) return { state: "error", message: t("The test cases could not be read."), cases: [], summary: "" };
    const cases = objects(payload).map(caseView);
    return { state: cases.length ? "ready" : "empty", message: cases.length ? "" : t("No test cases yet. After a simulation, you can save its result as a test case."), cases, summary: caseSummary(cases) };
  }

  // --- requests ---

  // A value shown in the language of the interface ("On") goes to the server as its canonical word ("Ein").
  const runBody = (senderId, value) => ({ sender_object_id: text(senderId), value: canonicalValue(value) });

  // The reactions of a simulation ([{objectId, value}]) become the expectations of the case, with the canonical values.
  function caseBody(name, stimulus, reactions) {
    const from = isObject(stimulus) ? stimulus : {};
    const expect = objects(reactions).filter((reaction) => text(reaction.objectId)).map((reaction) => ({ object_id: text(reaction.objectId), value: canonicalValue(reaction.value) }));
    return { name: oneLine(name), stimulus: { sender_object_id: text(from.sender_object_id), value: canonicalValue(from.value) }, expect };
  }

  function saveState(name, reactions) {
    const clean = oneLine(name);
    const reason = !clean ? t("Please enter a name.") : clean.length > NAME_MAX ? t("The name may be at most {max} characters long.", { max: NAME_MAX })
      : !objects(reactions).some((reaction) => text(reaction.objectId)) ? t("There is no reaction that can be saved as an expectation.") : "";
    return { allowed: reason === "", reason };
  }

  function randomBytes(bytes) {
    if (globalThis.crypto && typeof globalThis.crypto.getRandomValues === "function") return globalThis.crypto.getRandomValues(bytes);
    for (let index = 0; index < bytes.length; index += 1) bytes[index] = Math.floor(Math.random() * 256);
    return bytes;
  }

  // 32 lowercase hex characters, the id the server expects (it never makes one up for a PUT). `random(bytes)` fills the array in place.
  function newCaseId(random) {
    const bytes = new Uint8Array(HEX_BYTES);
    (typeof random === "function" ? random : randomBytes)(bytes);
    return [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  function failureText(result) {
    const message = isObject(result) && isObject(result.error) ? text(result.error.message) : "";
    if (message) return message;
    return isObject(result) && result.status === 409 ? t("The project status has changed. Please reload.") : t("The request failed.");
  }

  // The note of an open gate: one sentence per case, so the language decides the word order (named gateway or the chosen one).
  function openGateNote(gate) {
    const gateway = text(gate.gateway);
    return gateway ? t("Sends exactly one telegram to gateway {gateway} after confirmation. The simulation itself sends nothing.", { gateway })
      : t("Sends exactly one telegram to the chosen gateway after confirmation. The simulation itself sends nothing.");
  }

  // "Test on the bus" is open only when the gate (BusTest.gatewayModel of GET /api/status: {allowed, gateway, reason}) is open, a connected
  // gateway in 10.10.0.0/16. Anything else, also an odd gate, keeps it off with the reason (default: no gateway in the released network).
  function busTestModel(gate) {
    const open = isObject(gate) && gate.allowed === true;
    const note = open ? openGateNote(gate) : (isObject(gate) && text(gate.reason)) || t("No gateway in the approved network.");
    return { label: t("Test on the bus"), disabled: !open, checked: false, note };
  }

  // The query of logic-sim.senders: the search words (spaces folded) and the room, each only when set.
  function sendersQuery(query, space) {
    const words = typeof query === "string" ? query.trim().split(/\s+/).filter(Boolean).join(" ") : "";
    const room = typeof space === "string" ? space.trim() : "";
    return { ...(words ? { q: words } : {}), ...(room ? { space: room } : {}) };
  }

  const sim = { simModel, sendersModel, casesModel, runBody, caseBody, saveState, newCaseId, failureText, busTestModel, sendersQuery, presets, canonicalValue, shownValue, QUERY_MAX };
  if (typeof module === "object" && module.exports) module.exports = sim;
  else globalThis.LogicSim = sim;
}
