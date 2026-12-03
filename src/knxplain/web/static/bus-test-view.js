"use strict";

// DOM part of the released bus test: the modal dialog "Send value (test)" with gateway, group address (with its datapoint type from
// group-addresses.list, only 1.001, 1.002 and 1.003 open the form), value (On or Off) and the group address typed again as confirmation. The pure part is bus-test.js. It sends ONE telegram per click on "Send" through
// kit.api("bus-test.send") and never repeats it. The gate (connected gateway in 10.10.0.0/16) is read again from GET /api/status each time
// the dialog opens, the server checks it once more. The dialog is a native <dialog> (focus stays inside, Escape closes) and returns the
// focus to the button that opened it. State lives in one object `ctx`, every function at module level gets it as first parameter.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const B = root.BusTest;
  const kit = root.Kit;
  const { el, t } = kit;
  const { stateBox, setEnabled } = root.PanelView; // panel-view.js loads before this file
  const loadingGate = () => ({ allowed: false, gateway: "", reason: t("Checking the release for bus tests …") });
  const intro = () => t("Exactly one group value telegram (On or Off) is sent, only in the approved network {network}. No configuration, memory or table access. It is not repeated automatically.", { network: B.GUARD_TEXT });

  // The gate of the server right now. Never throws: a failed call is a locked gate with its text.
  async function loadGate() {
    return B.gateFromAnswer(await kit.api("status"));
  }

  // --- the form ---

  function textField(ctx, key, label, value, hint) {
    const id = `bus-test-${key}`;
    const input = el("input", { id, type: "text", autocomplete: "off", spellcheck: "false", "aria-describedby": hint ? `${id}-hint` : null });
    input.value = value;
    input.addEventListener("input", () => { ctx.form[key] = input.value; refresh(ctx); });
    return el("div", { class: "matrix-field bus-test-field" }, el("label", { for: id, text: label }), input, hint ? el("p", { class: "hint", id: `${id}-hint`, text: hint }) : null);
  }

  // The radio carries the canonical value of the server (it goes into the form and to the server); only its label is translated.
  function valueChoice(ctx, choice) {
    const id = `bus-test-value-${choice.value}`;
    const input = el("input", { type: "radio", name: "bus-test-value", id, value: choice.value });
    input.addEventListener("change", () => { ctx.form.value = choice.value; refresh(ctx); });
    return el("span", { class: "matrix-check" }, input, el("label", { for: id, text: choice.label }));
  }

  function buildFields(ctx) {
    const value = el("fieldset", { class: "params-filter bus-test-value" }, el("legend", { text: t("Value") }), ...B.valueChoices().map((choice) => valueChoice(ctx, choice)));
    return [textField(ctx, "gateway", t("Gateway"), ctx.form.gateway, t("Only the connected gateway in the network {network} is released.", { network: B.GUARD_TEXT })),
      textField(ctx, "address", t("Target group address"), ctx.form.address, t("For example 1/1/3.")), ctx.parts.dpt, value,
      textField(ctx, "confirm", t("Type the group address again to confirm"), "", t("Required: nothing is sent without the same address."))];
  }

  // --- the dialog ---

  function buildParts(ctx) {
    const reason = el("p", { class: "hint", role: "status" });
    const dpt = el("p", { class: "hint", id: "bus-test-dpt", "aria-live": "polite" });
    const result = el("div", { class: "bus-test-result", "aria-live": "polite" });
    const send = el("button", { type: "button", class: "button button-primary", text: t("Send") });
    const close = el("button", { type: "button", class: "button", text: t("Cancel") });
    send.addEventListener("click", () => submit(ctx));
    close.addEventListener("click", () => ctx.dialog.close());
    return { reason, dpt, result, send, close };
  }

  function buildDialog(ctx) {
    ctx.parts = buildParts(ctx);
    const { reason, result, send, close } = ctx.parts;
    const body = el("div", { class: "bus-test-box" }, el("h2", { id: "bus-test-title", text: t("Send value (test)") }), el("p", { class: "note", text: intro() }),
      ...buildFields(ctx), reason, result, el("div", { class: "bus-test-actions" }, close, send));
    ctx.dialog = el("dialog", { class: "bus-test", "aria-labelledby": "bus-test-title" }, body);
    ctx.dialog.addEventListener("keydown", (event) => kit.trapTab(event, ctx.dialog));
    ctx.dialog.addEventListener("close", () => closed(ctx));
    document.body.append(ctx.dialog);
  }

  function closed(ctx) {
    ctx.dialog.remove();
    // the opening view may have redrawn its button meanwhile: look it up again by its id
    const target = (ctx.trigger && ctx.trigger.isConnected && ctx.trigger) || (ctx.triggerId && document.getElementById(ctx.triggerId)) || document.getElementById("main");
    if (target) target.focus({ preventScroll: true });
  }

  function refresh(ctx) {
    const type = B.dptState(ctx.addresses, ctx.form.address); // the type of the typed address, from the project
    ctx.form.dpt = type.dpt;
    ctx.parts.dpt.textContent = type.text;
    const state = B.formState(ctx.form, ctx.gate);
    const ready = state.allowed && !ctx.busy && !ctx.sent;
    setEnabled(ctx.parts.send, ready);
    ctx.parts.reason.textContent = ctx.sent ? "" : state.reason;
  }

  // --- the send ---

  function show(ctx, kind, message) {
    if (!ctx.dialog.isConnected) return kit.toast(message, kind === "ok" ? "ok" : "error");
    ctx.parts.result.replaceChildren(stateBox(kind, message));
  }

  async function submit(ctx) {
    refresh(ctx);
    if (ctx.parts.send.hasAttribute("aria-disabled")) return; // not ready, busy or already sent: never a second telegram
    ctx.busy = true;
    ctx.parts.result.replaceChildren(kit.loadingState(t("Sending the telegram …")));
    refresh(ctx);
    const answer = await kit.api("bus-test.send", { body: B.sendBody(ctx.form) });
    ctx.busy = false;
    if (!answer.ok) show(ctx, "error", B.failureText(answer));
    else {
      const model = B.sendModel(answer.data);
      ctx.sent = model.state === "sent";
      show(ctx, ctx.sent ? "ok" : "error", model.message);
    }
    if (ctx.dialog.isConnected) { ctx.parts.close.textContent = ctx.sent ? t("Close") : t("Cancel"); refresh(ctx); }
  }

  // --- opening ---

  // Opens the dialog for the button `trigger`, address prefilled (the user still has to type it again). Locked gate: only the reason is shown.
  async function open({ trigger, address = "" } = {}) {
    const gate = await loadGate();
    if (!gate.allowed) return kit.toast(gate.reason, "error");
    const known = await kit.api("group-addresses.list"); // a failed call leaves the list unknown: the type is then not released
    const ctx = { trigger, triggerId: trigger ? trigger.id : "", gate, addresses: known.ok ? known.data : null, dialog: null, parts: null, busy: false, sent: false,
      form: { gateway: gate.gateway, address, value: "", confirm: "", dpt: "" } };
    buildDialog(ctx);
    refresh(ctx);
    ctx.dialog.showModal();
  }

  root.BusTestView = { open, loadGate, loadingGate };
}
