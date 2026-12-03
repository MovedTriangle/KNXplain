"use strict";

// DOM part of the project settings view (#project): name, address, bus connection (KNX/IP gateway) and view of the project in
// groups with a jump navigation at the side, saved at once with project.details.put. A changed gateway ends the old connection; the server connects on the next action that needs the bus.
// The pure part is project-settings.js. State lives in one object `s`.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const S = root.ProjectSettings;
  const kit = root.Kit;
  const { el, t } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;

  function field(id, label, control, hint) {
    return el("div", { class: "fn-field" }, el("label", { for: id, text: label }), control, hint ? el("p", { class: "hint", id: `${id}-hint`, text: hint }) : null);
  }

  function input(s, id, value, onInput, options = {}) {
    const node = el("input", { id, type: "text", autocomplete: "off", maxlength: String(options.max || 120), value, ...(options.hint ? { "aria-describedby": `${id}-hint` } : {}) });
    node.addEventListener("input", () => { onInput(node.value); sync(s); });
    if (options.disabled) node.disabled = true;
    return node;
  }

  function sync(s) {
    const reason = S.problem(s.form, s.original);
    s.parts.reason.textContent = reason;
    setEnabled(s.parts.save, reason === "");
    s.parts.gateway.hidden = !S.gatewayChanged(s.form, s.original);
  }

  function connectionText(s) {
    if (s.fixed) return t("The gateway comes from the start of the server and cannot be changed here.");
    if (!s.original.host) return t("No gateway is set: the bus monitor stays empty.");
    return s.connected ? t("Connected to the gateway {host}.", { host: s.original.host })
      : t("Gateway {host} is set. KNXplain connects as soon as an action needs the bus.", { host: s.original.host });
  }

  // The advanced view adds the views for experts to the navigation, so far the matrix under Räume.
  function advancedField(s) {
    const box = el("input", { type: "checkbox", id: "ps-advanced", "aria-describedby": "ps-advanced-hint" });
    box.checked = s.form.advanced;
    box.addEventListener("change", () => { s.form.advanced = box.checked; sync(s); });
    return el("div", { class: "fn-field" }, el("div", { class: "matrix-check" }, box, el("label", { for: "ps-advanced", text: t("Advanced view") })),
      el("p", { class: "hint", id: "ps-advanced-hint", text: t("Shows the matrix for experts under Rooms.") }));
  }

  // One group of the page: its heading takes the focus of the jump navigation.
  function section(id, ...content) {
    const title = Object.fromEntries(S.sections())[id];
    return el("section", { id, class: "settings-section", "aria-labelledby": `${id}-title` },
      el("h2", { class: "panel-title", id: `${id}-title`, tabindex: "-1", text: title }), ...content);
  }

  // The routes live in the hash, so the entries are buttons that scroll, not links to #id.
  function jumpNavigation() {
    const entry = ([id, title]) => {
      const button = el("button", { type: "button", class: "settings-jump", text: title });
      button.addEventListener("click", () => {
        const heading = document.getElementById(`${id}-title`);
        if (!heading) return;
        heading.scrollIntoView({ block: "start" });
        heading.focus({ preventScroll: true });
      });
      return el("li", {}, button);
    };
    return el("nav", { class: "settings-nav", "aria-label": t("Sections of the project settings") }, el("ul", {}, ...S.sections().map(entry)));
  }

  function buildForm(s) {
    const { form } = s;
    const name = input(s, "ps-name", form.name, (value) => { form.name = value; }, { max: S.NAME_MAX });
    const address = S.addressFields().map(([key, label]) => field(`ps-${key}`, label, input(s, `ps-${key}`, form.address[key], (value) => { form.address[key] = value; })));
    const host = input(s, "ps-host", form.host, (value) => { form.host = value; }, { disabled: s.fixed, hint: true, max: 253 });
    s.parts.gateway = el("p", { class: "note", role: "note", text: t("Saving ends an existing connection. The new connection starts with the next bus action.") });
    s.parts.gateway.hidden = true;
    s.parts.reason = el("p", { class: "hint", role: "status" });
    s.parts.save = actionButton(t("Save"), () => save(s), "button button-primary");
    const hostHint = t("{status} Leave it empty to remove the connection.", { status: connectionText(s) });
    const node = el("form", { class: "fn-form", "aria-label": t("Project settings") },
      section("ps-sec-project", field("ps-name", t("Project name"), name)), section("ps-sec-address", ...address),
      section("ps-sec-bus", field("ps-host", t("KNX/IP gateway (IP address or host name)"), host, hostHint), s.parts.gateway),
      section("ps-sec-view", advancedField(s)),
      el("div", { class: "settings-save" }, s.parts.reason, s.parts.save));
    node.addEventListener("submit", (event) => { event.preventDefault(); save(s); });
    return node;
  }

  // The product databases and the manuals have their own page (#products): one block per device type, upload in a dialog.
  function productsSection() {
    return el("div", { class: "fn-form" }, section("ps-sec-products",
      el("p", { class: "hint" }, t("The product databases (.knxprod) and the manuals (PDF) of the devices are on this page:"), " ",
        el("a", { href: "#products", text: t("Product data") }))));
  }

  // The guided setup can be started again on purpose, also after it was declined or done (it keeps the start mode chosen before).
  function setupSection() {
    const restart = actionButton(t("Start the setup again"), async () => {
      const answer = await kit.api("project.setup.put", { body: { state: "running", step: "gateway" } });
      if (!answer.ok) return kit.toast(answer.error.message, "error");
      if (root.SetupView) root.SetupView.refreshBar();
      kit.toast(t("The setup starts at step 1: gateway."), "ok");
    });
    return el("div", { class: "fn-form" }, section("ps-sec-setup",
      el("p", { class: "hint", text: t("Guides you in eight steps through gateway, product data, bus search, devices, start mode, building, rooms and functions.") }), restart));
  }

  const intro = () => t("Name, address, connection to the KNX bus and view. The changes apply at once, they do not go through the change bar.");
  const heading = () => el("div", { class: "view-title" }, el("h1", { text: t("Project settings") }));

  function paint(s) {
    kit.renderMain(el("section", { class: "settings-view" }, heading(), el("p", { class: "view-intro", text: intro() }),
      el("div", { class: "settings-layout" }, jumpNavigation(), el("div", { class: "settings-content" }, buildForm(s), productsSection(), setupSection()))));
    sync(s);
  }

  async function save(s) {
    sync(s);
    if (s.parts.save.hasAttribute("aria-disabled")) return;
    setEnabled(s.parts.save, false);
    const answer = await kit.api("project.details.put", { body: S.requestBody(s.form) });
    if (!s.context.isCurrent()) return;
    if (!answer.ok) {
      sync(s);
      return kit.toast(S.failureText(answer), "error");
    }
    kit.toast(S.savedText(answer.data), "ok");
    if (typeof App !== "undefined" && App.refreshHeader) App.refreshHeader();
    return load(s.context);
  }

  async function load(context) {
    const answer = await kit.api("project.details.get");
    if (!context.isCurrent()) return;
    if (!answer.ok) return kit.renderMain(el("section", { class: "settings-view" }, heading(), stateBox("error", S.failureText(answer), () => load(context))));
    const model = S.detailsModel(answer.data);
    if (model.state !== "ready") return kit.renderMain(el("section", { class: "settings-view" }, heading(), stateBox("error", model.message)));
    paint({ context, original: model.form, form: structuredClone(model.form), fixed: model.fixed, connected: model.connected, parts: {} });
  }

  function render(_arg, context) {
    kit.renderMain(kit.loadingState(t("The project settings are loading …")));
    return load(context);
  }

  root.ProjectSettingsView = { render };
  if (typeof Views !== "undefined") Views.register("project", render);
}
