"use strict";

// DOM part of the reading age in the device parameter view (#parameters/<device id>): the line "Gerät gelesen am ... (vor 3 Std.)",
// the button "Neu auslesen und Entwurf prüfen" and the outcome of the new reading per draft. The pure part is reading.js; the page
// is parameters-view.js (it creates this panel with ReadingView.create). The panel also tells the change bar whether the reading is
// recent enough to write (Kit.setTransferGate); the refusal itself stays with the server. The new reading only READS from the
// device (configuration.read), it never writes. State lives in one object `rd`, every function at module level gets it first.
// Loads after panel-view.js and before parameters-view.js. One block, not a wrapper function: strict mode keeps the names private.
{
  const root = window;
  const R = root.Reading;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;
  const loadingText = () => t("The age of the reading is loading …");
  const readingText = () => t("The device is being read. Nothing is written, it is only read …");

  // --- state and the bar ---

  function gateOf(rd, view) {
    return { allowed: view.allowed, reason: view.reason, onRead: () => readNow(rd), busy: rd.busy };
  }

  function apply(rd, view) {
    const { status, button } = rd.parts;
    rd.view = view;
    status.textContent = rd.busy ? readingText() : view.text;
    button.className = view.blocked ? "button button-primary" : "button";
    setEnabled(button, !rd.busy);
    kit.setTransferGate(gateOf(rd, view));
    rd.onReading(view);
  }

  function showFailure(rd, text) {
    rd.view = null;
    rd.parts.status.textContent = text;
    kit.setTransferGate(null);
    rd.onReading(null);
  }

  // Reads the age from configuration.get. Returns the fingerprint of the configuration state ("" when it failed or came too late).
  async function refresh(rd) {
    const token = rd.loads.start();
    const answer = await kit.api("configuration.get", { params: { address: rd.deviceId } });
    if (!rd.loads.isCurrent(token) || !rd.isCurrent()) return "";
    if (!answer.ok) { showFailure(rd, t("The age of the reading could not be loaded: {reason}", { reason: R.readFailureText(answer) })); return ""; }
    apply(rd, R.readingAgeView(answer.data.reading_age));
    return typeof answer.data.fingerprint === "string" ? answer.data.fingerprint : "";
  }

  // --- the outcome ---

  function lineItem(line) {
    return el("li", { class: `params-outcome-${line.kind}` }, line.label ? el("strong", { text: `${line.label}: ` }) : null, line.text);
  }

  function drawOutcome(rd, model) {
    const { outcome } = rd.parts;
    if (model.state === "error") return outcome.replaceChildren(stateBox("error", model.message));
    outcome.replaceChildren(el("h3", { text: t("Result of the new reading") }), el("p", { text: model.summary }),
      model.lines.length ? el("ul", { class: "params-outcome" }, ...model.lines.map(lineItem)) : null,
      model.droppedText ? el("p", { class: "hint", text: model.droppedText }) : null);
  }

  // --- the new reading ---

  // A fresh fingerprint first (the project may have changed since the page was loaded), then the read, then everything that depends
  // on the stored reading is asked again: the age, the rows (onRead) and the change bar (plans may have gone).
  async function readNow(rd) {
    if (rd.busy) return;
    rd.busy = true;
    rd.parts.outcome.replaceChildren();
    rd.parts.status.textContent = readingText();
    setEnabled(rd.parts.button, false);
    if (rd.view) kit.setTransferGate(gateOf(rd, rd.view));
    try {
      const fingerprint = await refresh(rd);
      if (!rd.isCurrent()) return;
      if (!fingerprint) return drawOutcome(rd, { state: "error", message: t("The configuration state could not be read. Please reload the page.") });
      const result = await kit.api("configuration.read", { params: { address: rd.deviceId }, body: R.readRequest(fingerprint) });
      if (!rd.isCurrent()) return;
      if (!result.ok) return drawOutcome(rd, { state: "error", message: R.readFailureText(result) });
      drawOutcome(rd, R.readOutcome(result.data));
      rd.onRead();
      await kit.refreshChangeBar();
    } finally {
      rd.busy = false;
      if (rd.isCurrent()) await refresh(rd);
    }
  }

  // --- panel ---

  function buildParts(rd) {
    const status = el("p", { class: "params-reading-text", id: "params-reading-text", role: "status", "aria-live": "polite", text: loadingText() });
    const button = actionButton(R.readAction(), () => readNow(rd));
    const outcome = el("div", { class: "params-reading-outcome", role: "status", "aria-live": "polite" });
    const section = el("section", { class: "params-reading", "aria-label": t("Source and age of the reading") }, status, button, outcome);
    return { section, status, button, outcome };
  }

  // config: {deviceId, isCurrent(), onReading(view | null), onRead()}. onReading hears every new age view (null: it could not be
  // read), onRead() runs after a new reading was stored, so the rows can be asked again.
  function create(config) {
    const rd = { ...config, loads: M.createSequence(), busy: false, view: null, parts: null };
    rd.parts = buildParts(rd);
    return { node: rd.parts.section, refresh: () => refresh(rd) };
  }

  root.ReadingView = { create };
}
