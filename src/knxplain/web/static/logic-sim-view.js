"use strict";

// DOM part of the logic simulation (#test, board "Logiksimulation und Testfälle"): choose an object that can send, give it a value, see
// the reactions as cards and the steps in plain text, save the outcome as a test case and run the stored cases again. Layout: the test
// cases left, "Operate and observe" in the middle, the steps ("Flow in plain language") right. The pure part is logic-sim.js. The
// simulation only computes (logic-sim.run); a case is stored in the project file (logic-sim.cases.put), never on a device. "Test on the bus"
// opens the dialog of the released bus test (bus-test-view.js) and is off unless GET /api/status reports a connected gateway in
// 10.10.0.0/16 (text otherwise: "No gateway in the approved network."). State lives in one object `s`, every function at module level gets it as first parameter. Every async action has its
// own sequence counter (s.searches, s.runs, s.lists), so a late answer never overwrites a newer one.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const L = root.LogicSim;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;
  const Btv = root.BusTestView; // bus-test-view.js loads before this file
  const DEBOUNCE_MS = 250;
  const intro = () => t("One object sends a value. Which objects react, and does feedback come back?");
  const simNote = () => t("Simulation: Nothing is sent to the bus. Only the logic of the project is tested.");

  // --- chrome ---

  // "Test on the bus" opens the dialog of the released bus test; it is off (with its reason in the note) unless the gate is open.
  function modeSwitch(s) {
    const simulation = el("button", { type: "button", "aria-pressed": "true", text: t("Simulation") });
    const onBus = el("button", { type: "button", id: "logic-bus-test", "aria-haspopup": "dialog", "aria-describedby": "logic-bus-note", text: t("Test on the bus") });
    const note = el("p", { id: "logic-bus-note", class: "hint", role: "status" });
    onBus.addEventListener("click", () => { if (!onBus.hasAttribute("aria-disabled")) Btv.open({ trigger: onBus }); });
    s.bus = { button: onBus, note };
    drawBus(s);
    return el("div", { class: "logic-mode" }, el("div", { class: "segmented", role: "group", "aria-label": t("Place of the test") }, simulation, onBus), note);
  }

  function drawBus(s) {
    const model = L.busTestModel(s.gate);
    setEnabled(s.bus.button, !model.disabled);
    s.bus.note.textContent = model.note;
  }

  async function loadGate(s) {
    s.gate = await Btv.loadGate();
    if (s.context.isCurrent()) drawBus(s);
  }

  function buildForm(s) {
    const search = el("input", { id: "logic-search", type: "search", autocomplete: "off", maxlength: String(L.QUERY_MAX) });
    search.addEventListener("input", () => { s.query = search.value; s.searches.cancel(); clearTimeout(s.timer); s.timer = setTimeout(() => loadSenders(s), DEBOUNCE_MS); });
    const value = el("input", { id: "logic-value", type: "text", list: "logic-presets", autocomplete: "off", maxlength: "40" });
    value.addEventListener("input", () => { s.value = value.value; drawReason(s); });
    // The pills and suggestions show the label of the language; runBody sends the canonical value ("On" -> "Ein").
    const presets = el("datalist", { id: "logic-presets" }, ...L.presets().map((preset) => el("option", { value: preset.label })));
    const quick = el("span", { class: "pill-row", role: "group", "aria-label": t("Common values") }, ...L.presets().map((preset) => {
      const pill = el("button", { type: "button", class: "pill", text: preset.label });
      pill.addEventListener("click", () => { value.value = preset.label; s.value = preset.label; drawReason(s); });
      return pill;
    }));
    const run = actionButton(t("Simulate"), () => runNow(s), "button button-primary");
    const room = el("select", { id: "logic-room" }, el("option", { value: "", text: t("All rooms") }));
    room.addEventListener("change", () => { s.space = room.value; s.searches.cancel(); loadSenders(s); });
    const form = el("form", { class: "logic-form", "aria-label": t("Simulation") }, el("div", { class: "matrix-field" }, el("label", { for: "logic-room", text: t("Room") }), room),
      el("div", { class: "matrix-field" }, el("label", { for: "logic-search", text: t("Search sending object (device, object or room)") }), search),
      el("div", { class: "logic-senders" }), el("p", { class: "logic-chosen", role: "status" }), el("div", { class: "matrix-field" }, el("label", { for: "logic-value", text: t("Value (for example {on} or {off})", { on: t("On"), off: t("Off") }) }), value, quick, presets), run);
    form.addEventListener("submit", (event) => { event.preventDefault(); runNow(s); });
    return { form, run, room, senders: form.querySelector(".logic-senders"), chosen: form.querySelector(".logic-chosen") };
  }

  function buildChrome(s) {
    const { form, run, room, senders, chosen } = buildForm(s);
    const reason = el("p", { class: "hint", role: "status" });
    const parts = { senders, chosen, run, reason, room, result: el("div", { class: "logic-result", "aria-live": "polite" }), steps: el("div", { class: "logic-steps-host" }),
      save: el("div", { class: "logic-save" }), cases: el("div", { class: "logic-cases" }), detail: el("div", { class: "logic-detail" }), summary: el("p", { class: "logic-summary", role: "status" }) };
    s.parts = parts;
    form.append(reason);
    const main = [el("div", { class: "view-title" }, el("h1", { text: t("Test: Operate and observe") }), modeSwitch(s)), el("p", { class: "note", role: "note", text: simNote() }),
      el("p", { class: "view-intro", text: intro() }), parts.detail, form, parts.result];
    const aside = [el("h2", { class: "panel-title", text: t("Flow in plain language") }), parts.steps, parts.save];
    const sidebar = [el("h2", { class: "panel-title", text: t("Test cases") }), parts.cases, parts.summary];
    return { main, aside, sidebar };
  }

  function drawReason(s) {
    const missing = !s.sender ? t("Please choose a sending object first.") : !L.runBody(s.sender, s.value).value ? t("Please enter a value.") : "";
    setEnabled(s.parts.run, missing === "");
    s.parts.reason.textContent = missing;
  }

  // --- senders ---

  function senderCard(s, item, index) {
    const id = `logic-sender-${index}`;
    const input = el("input", { type: "radio", name: "logic-sender", id, value: item.id });
    input.checked = s.sender === item.id;
    input.addEventListener("change", () => { s.sender = item.id; s.parts.chosen.textContent = t("Chosen: {label}", { label: item.label }); drawReason(s); });
    return el("div", { class: "matrix-check logic-card" }, input, el("label", { for: id }, el("strong", { text: item.label }), item.hint ? el("span", { class: "room-hint", text: item.hint }) : null));
  }

  async function loadSenders(s) {
    const token = s.searches.start();
    const answer = await kit.api("logic-sim.senders", { params: q(s) });
    if (!s.searches.isCurrent(token) || !s.context.isCurrent()) return;
    const host = s.parts.senders;
    if (!answer.ok) return host.replaceChildren(stateBox("error", L.failureText(answer), () => loadSenders(s)));
    const model = L.sendersModel(answer.data);
    if (model.state !== "ready") return host.replaceChildren(stateBox(model.state === "error" ? "error" : "info", model.message));
    host.replaceChildren(el("fieldset", { class: "params-filter logic-choices" }, el("legend", { text: t("Sending object") }),
      el("div", { class: "logic-cards" }, ...model.items.map((item, index) => senderCard(s, item, index))), model.hint ? el("p", { class: "hint", text: model.hint }) : null));
  }

  const q = (s) => L.sendersQuery(s.query, s.space);

  // The rooms of the room choice, from the project tree (as in the documents view). A failed load leaves "All rooms".
  async function fillRooms(s) {
    const answer = await kit.api("project.get");
    if (!s.context.isCurrent() || !answer.ok) return;
    for (const room of M.roomOptions(answer.data && answer.data.tree)) s.parts.room.append(el("option", { value: room.id, text: room.label }));
  }

  // --- the simulation ---

  function stepItem(step) {
    return el("li", { class: "logic-step" }, el("strong", { text: `${step.tText}: ` }), step.text);
  }

  function reactionCard(reaction) {
    return el("li", { class: "card logic-reaction" }, el("span", { class: "logic-reaction-head" }, el("strong", { text: reaction.label }), el("span", { class: "badge", text: reaction.value })),
      reaction.ga ? el("span", { class: "room-hint", text: t("Address {address}", { address: reaction.ga }) }) : null,
      reaction.focusHref ? el("a", { href: reaction.focusHref, text: t("Open in focus"), "aria-label": t("{label}: open function in focus", { label: reaction.label }) }) : null);
  }

  function drawResult(s, model) {
    const { result, steps } = s.parts;
    if (model.state !== "ready") {
      steps.replaceChildren();
      return result.replaceChildren(stateBox(model.state === "error" ? "error" : "info", model.message));
    }
    steps.replaceChildren(el("ol", { class: "logic-steps" }, ...model.steps.map(stepItem)));
    // replaceChildren(null) would add the text "null": only real nodes go in
    result.replaceChildren(...[el("h2", { class: "panel-title", text: t("Reactions") }), el("p", { class: "logic-summary", text: model.summary }),
      model.reactions.length ? el("ul", { class: "logic-reactions" }, ...model.reactions.map(reactionCard)) : null].filter(Boolean));
  }

  async function runNow(s) {
    drawReason(s);
    if (s.parts.run.hasAttribute("aria-disabled")) return;
    const token = s.runs.start();
    const body = L.runBody(s.sender, s.value);
    s.parts.result.replaceChildren(kit.loadingState(t("Simulating …")));
    s.parts.save.replaceChildren();
    const answer = await kit.api("logic-sim.run", { body });
    if (!s.runs.isCurrent(token) || !s.context.isCurrent()) return;
    if (!answer.ok) return s.parts.result.replaceChildren(stateBox("error", L.failureText(answer)));
    const model = L.simModel(answer.data);
    drawResult(s, model);
    s.last = { stimulus: body, reactions: model.reactions };
    if (model.state === "ready") drawSave(s);
  }

  function clearRun(s) {
    s.runs.cancel();
    s.last = null;
    s.parts.result.replaceChildren();
    s.parts.steps.replaceChildren();
    s.parts.save.replaceChildren();
  }

  // --- storing a case ---

  function drawSave(s) {
    const name = el("input", { id: "logic-case-name", type: "text", maxlength: "80", autocomplete: "off" });
    const reason = el("p", { class: "hint", role: "status" });
    const save = actionButton(t("Save as test case"), () => saveCase(s, name, reason), "button button-primary");
    const clear = actionButton(t("Clear flow"), () => clearRun(s));
    s.parts.save.replaceChildren(el("div", { class: "matrix-field" }, el("label", { for: "logic-case-name", text: t("Name of the test case") }), name), reason,
      el("div", { class: "logic-save-actions" }, clear, save));
  }

  async function saveCase(s, name, reason) {
    const state = L.saveState(name.value, s.last.reactions);
    reason.textContent = state.reason;
    if (!state.allowed) return;
    const answer = await kit.api("logic-sim.cases.put", { params: { case_id: L.newCaseId() }, body: L.caseBody(name.value, s.last.stimulus, s.last.reactions) });
    if (!s.context.isCurrent()) return;
    if (!answer.ok) return void (reason.textContent = L.failureText(answer));
    kit.toast(t("The test case was saved."), "ok");
    s.parts.save.replaceChildren();
    await loadCases(s);
  }

  // --- the stored cases ---

  async function removeCase(s, id) {
    const answer = await kit.api("logic-sim.cases.delete", { params: { case_id: id } });
    kit.toast(answer.ok ? t("The test case was removed.") : L.failureText(answer), answer.ok ? "ok" : "error");
    if (answer.ok && s.selected === id) s.selected = "";
    await loadCases(s);
  }

  function caseDetail(s, item) {
    const remove = actionButton(t("Remove"), () => removeCase(s, item.id));
    remove.setAttribute("aria-label", t("Remove test case {name}", { name: item.name }));
    return el("section", { class: `card logic-case logic-${item.status}`, "aria-label": t("Test case {name}", { name: item.name }) }, el("h2", { text: item.name }),
      el("p", { class: "logic-status" }, el("span", { class: `badge${item.status === "passed" ? "" : " badge-warn"}`, text: item.statusText })),
      item.detail ? el("p", { text: item.detail }) : null, el("p", { class: "hint", text: t("Trigger: {stimulus}", { stimulus: item.stimulusText }) }),
      item.expectLines.length ? el("ul", { class: "logic-expect", "aria-label": t("Expectations") }, ...item.expectLines.map((line) => el("li", { text: line }))) : el("p", { class: "hint", text: item.expectText }), remove);
  }

  function caseButton(s, item) {
    const pressed = s.selected === item.id;
    const button = el("button", { type: "button", class: "sidebar-item", "aria-pressed": pressed ? "true" : "false" }, el("span", { text: item.name }),
      el("span", { class: `badge${item.status === "passed" ? "" : " badge-warn"}`, text: item.status === "passed" ? t("passed") : item.status === "deviation" ? t("Deviation") : t("unknown") }));
    button.addEventListener("click", () => { s.selected = pressed ? "" : item.id; drawCases(s); });
    return el("li", {}, button);
  }

  function drawCases(s) {
    const { cases, detail, summary } = s.parts;
    const model = s.model;
    if (!model || model.state === "error") {
      detail.replaceChildren();
      return;
    }
    const fresh = el("button", { type: "button", class: "sidebar-item", "aria-pressed": s.selected ? "false" : "true", text: t("New test case") });
    fresh.addEventListener("click", () => { s.selected = ""; drawCases(s); });
    cases.replaceChildren(...[el("ul", { class: "sidebar-list" }, ...model.cases.map((item) => caseButton(s, item)), el("li", {}, fresh)),
      model.state === "empty" ? el("p", { class: "hint", text: model.message }) : null, actionButton(t("Check test cases again"), () => loadCases(s))].filter(Boolean));
    summary.textContent = model.summary;
    const chosen = model.cases.find((item) => item.id === s.selected);
    const deviating = chosen ? null : model.cases.find((item) => item.status === "deviation");
    const deviationNote = deviating ? [t("Deviation in test case {name}.", { name: deviating.name }), deviating.detail].filter(Boolean).join(" ") : "";
    detail.replaceChildren(...[chosen ? caseDetail(s, chosen) : null, deviating ? el("p", { class: "note logic-deviation-note", role: "status", text: deviationNote }) : null].filter(Boolean));
  }

  async function loadCases(s) {
    const token = s.lists.start();
    const answer = await kit.api("logic-sim.cases.list");
    if (!s.lists.isCurrent(token) || !s.context.isCurrent()) return;
    if (!answer.ok) {
      s.model = null;
      return s.parts.cases.replaceChildren(stateBox("error", L.failureText(answer), () => loadCases(s)));
    }
    s.model = L.casesModel(answer.data);
    if (s.model.state === "error") return s.parts.cases.replaceChildren(stateBox("error", s.model.message));
    drawCases(s);
  }

  function render(_arg, context) {
    const s = { context, query: "", space: "", value: "", sender: "", selected: "", model: null, last: null, timer: null, parts: null, bus: null, gate: Btv.loadingGate(),
      searches: M.createSequence(), runs: M.createSequence(), lists: M.createSequence() };
    const { main, aside, sidebar } = buildChrome(s);
    kit.renderWorkspace({ sidebar, main, aside, sidebarLabel: t("Test cases"), asideLabel: t("Flow") });
    drawReason(s);
    return Promise.all([loadSenders(s), loadCases(s), loadGate(s), fillRooms(s)]);
  }

  root.LogicSimView = { render };
  if (typeof Views !== "undefined") Views.register("test", render);
}
