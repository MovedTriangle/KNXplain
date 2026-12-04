"use strict";

// DOM part of the guided setup (spec Benutzerführung, Stufe 3): the setup bar above the content of every view and the page of the start
// mode (#setup/start). The bar offers the setup once to a new project ("Start setup" / "No thanks"), and while it runs it names
// the step, links its existing view and moves back and on. No modal: it never takes the focus from the view. In the step "Adopt
// devices" it can read all devices (only reading, POST /api/refresh). The pure part is setup.js; the server judges every rule.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const S = root.Setup;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;
  const POLL_MS = 1000;
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // --- the bar ---

  const host = () => document.getElementById("setup-bar-host");
  let barSequence = 0;

  async function save(state, step) {
    const answer = await kit.api("project.setup.put", { body: step ? { state, step } : { state } });
    if (!answer.ok) kit.toast(answer.error.message, "error");
    return answer.ok ? answer.data : null;
  }

  async function goTo(step) {
    const state = await save("running", step);
    if (!state) return;
    const model = S.stepModel(state);
    if (model && location.hash !== model.href) location.hash = model.href;
    else refreshBar();
  }

  async function finish() {
    if (await save("done")) { kit.toast(t("The setup is finished."), "ok"); refreshBar(); }
  }

  // Cancels the setup: the project records that it is not shown again (it can be started again from the settings).
  async function cancel() {
    if (await save("declined")) refreshBar();
  }

  function offerBar(offer) {
    const start = actionButton(t("Start setup"), () => goTo("gateway"), "button button-primary");
    const no = actionButton(t("No thanks"), cancel);
    return el("section", { class: "setup-bar", "aria-label": t("Setup") }, el("p", {}, el("strong", { text: offer.title }), " ", offer.text),
      el("div", { class: "setup-actions" }, start, no));
  }

  // "Next" with the chevrons-right icon after the text.
  function nextButton(model) {
    const button = el("button", { type: "button", class: "button button-primary icon-end" }, t("Next"), kit.icon("chevrons-right"));
    button.addEventListener("click", () => goTo(model.next));
    return button;
  }

  function readAllControl(status) {
    const button = actionButton(t("Read all devices"), () => readAll(button, status));
    return button;
  }

  function progressText(data) {
    if (data.current) {
      return tPlural("{done} of {count} device read, now {current} …", "{done} of {count} devices read, now {current} …", data.total,
        { done: data.done, current: data.current });
    }
    return tPlural("{done} of {count} device read …", "{done} of {count} devices read …", data.total, { done: data.done });
  }

  // Reads every device of the project (only reading). Without bus the server answers 409 with a text.
  async function readAll(button, status) {
    if (button.getAttribute("aria-disabled") === "true") return;
    setEnabled(button, false);
    const started = await kit.api("refresh.start", { body: { device_ids: null } });
    if (!started.ok) { setEnabled(button, true); status.textContent = started.error.message; return; }
    for (;;) {
      const answer = await kit.api("refresh.get");
      if (!answer.ok) { status.textContent = answer.error.message; break; }
      const data = answer.data;
      status.textContent = data.state === "running" ? progressText(data)
        : tPlural("{done} of {count} device read.", "{done} of {count} devices read.", data.total,
          { done: (data.results || []).filter((row) => row.status === "read").length });
      if (data.state !== "running") break;
      await wait(POLL_MS);
    }
    setEnabled(button, true);
    kit.refreshChangeBar();
  }

  function stepBar(model) {
    const status = el("p", { class: "hint", role: "status", "aria-live": "polite" });
    const here = location.hash === model.href || (model.href === "#rooms" && location.hash.startsWith("#rooms"));
    // In the step of the start mode the form moves on ("Apply start mode"): a plain "Next" would skip the choice
    const next = model.last ? actionButton(t("Finish setup"), finish, "button button-primary")
      : model.id === "start_mode" ? null : nextButton(model);
    const cancelLabel = t("Cancel setup");
    const close = el("button", { type: "button", class: "setup-cancel", "aria-label": cancelLabel, title: cancelLabel }, kit.icon("close"));
    close.addEventListener("click", cancel);
    return el("section", { class: "setup-bar", "aria-label": t("Setup") },
      el("div", { class: "setup-text" },
        el("p", {}, el("strong", { text: model.label }), " ", model.text, here ? "" : " ", here ? "" : el("a", { href: model.href, text: t("Go to step") })), status),
      el("div", { class: "setup-actions" }, ...[model.id === "adopt" ? readAllControl(status) : null, next, close].filter(Boolean)));
  }

  // Draws the bar for the current state of the project. Called after every route change and after every setup action.
  async function refreshBar() {
    const target = host();
    if (!target) return;
    const sequence = ++barSequence;
    const answer = await kit.api("project.setup.get");
    if (sequence !== barSequence) return;
    if (!answer.ok) return target.replaceChildren();
    const offer = S.offerModel(answer.data);
    const model = S.stepModel(answer.data);
    target.replaceChildren(...[offer ? offerBar(offer) : model ? stepBar(model) : null].filter(Boolean));
  }

  // --- the start mode (#setup/start) ---

  function modeOption(mode, chosen) {
    const id = `setup-mode-${mode.value}`;
    const input = el("input", { type: "radio", name: "setup-mode", id, value: mode.value });
    input.checked = mode.value === chosen;
    return el("div", { class: "setup-mode" }, el("div", { class: "matrix-check" }, input, el("label", { for: id }, el("strong", { text: mode.title }))),
      el("ul", { class: "hint" }, el("li", { text: t("Parameters: {text}", { text: mode.params }) }), el("li", { text: t("Links: {text}", { text: mode.links }) }),
        el("li", { text: t("First programming: {text}", { text: mode.first }) })));
  }

  async function submitMode(p, state) {
    const mode = (p.form.querySelector("input[name=setup-mode]:checked") || {}).value;
    if (!S.canStart(mode, p.confirm.checked)) { p.status.textContent = t("Choose a start mode and, if asked, confirm it explicitly."); return; }
    setEnabled(p.submit, false);
    const answer = await kit.api("project.setup.start-mode", { body: S.startBody(mode, state.digest, p.confirm.checked) });
    setEnabled(p.submit, true);
    if (!answer.ok) { p.status.textContent = answer.error.message; return; }
    const notes = [...answer.data.messages, ...(answer.data.without_product_data.length ? [t("Without product data, not reset: {devices}", { devices: answer.data.without_product_data.join(", ") })] : [])];
    kit.toast(notes.join(" "), "ok");
    kit.refreshChangeBar();
    location.hash = "#building";
  }

  function syncConfirm(p, modes) {
    const mode = modes.find((m) => m.value === (p.form.querySelector("input[name=setup-mode]:checked") || {}).value);
    p.confirmBox.hidden = !(mode && mode.drops);
    p.confirmText.textContent = mode && mode.drops ? mode.confirmText : "";
    if (!(mode && mode.drops)) p.confirm.checked = false;
  }

  function drawStart(main, state) {
    const modes = S.startModes(state.counts);
    const p = { status: el("p", { class: "hint", role: "status", "aria-live": "polite" }), confirm: el("input", { type: "checkbox", id: "setup-confirm" }) };
    p.confirmText = el("label", { for: "setup-confirm" });
    p.confirmBox = el("div", { class: "matrix-check setup-confirm", hidden: true }, p.confirm, p.confirmText);
    p.submit = el("button", { type: "submit", class: "button button-primary" }, t("Apply start mode"));
    p.form = el("form", {}, el("fieldset", {}, el("legend", { text: t("Start mode") }), ...modes.map((mode) => modeOption(mode, state.start_mode || "adopt"))),
      p.confirmBox, p.submit, p.status);
    p.form.addEventListener("change", () => syncConfirm(p, modes));
    p.form.addEventListener("submit", (event) => { event.preventDefault(); submitMode(p, state); });
    main.replaceChildren(p.form);
    syncConfirm(p, modes);
  }

  async function render(arg, context) {
    const main = el("div", { class: "setup-start" });
    kit.renderMain(el("div", { class: "view-title" }, el("h1", { tabindex: "-1", text: t("Choose start mode") })),
      el("p", { class: "view-intro", text: t("How should KNXplain begin with what is already in the devices?") }), main);
    main.replaceChildren(kit.loadingState(t("Loading the state of the project …")));
    const answer = await kit.api("project.setup.get");
    if (!context.isCurrent()) return;
    if (!answer.ok) return main.replaceChildren(stateBox("error", answer.error.message));
    drawStart(main, answer.data);
  }

  root.SetupView = { render, refreshBar };
  if (typeof Views !== "undefined") Views.register("setup", render);
}
