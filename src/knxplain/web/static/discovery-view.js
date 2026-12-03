"use strict";

// DOM part of the bus search view (#discovery): search one line for devices, show what they report and adopt a new device into the project.
// The search only reads from the bus; adopting reads the device once more and changes only the project file. While a search runs the view
// asks for the state every Discovery.POLL_MS, as long as it is the open view. The pure part is discovery.js. State lives in one object `s`.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const D = root.Discovery;
  const kit = root.Kit;
  const { el, t } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView;
  const title = () => t("Bus search");
  const intro = () => t("KNXplain asks every address of a line whether a device answers there, and reads what the devices report about themselves. It only reads; nothing is written to devices. A line with 254 addresses takes about a minute.");

  function adoptControl(s, item) {
    if (!item.adopt) return null;
    const noteId = `dv-adopt-${item.id}`;
    const button = actionButton(item.adopt.label, () => adopt(s, item, button), "button button-primary");
    button.setAttribute("aria-label", t("{label}: device {address}", { label: item.adopt.label, address: item.address }));
    if (item.adopt.allowed) return button;
    setEnabled(button, false);
    button.setAttribute("aria-describedby", noteId);
    return el("div", {}, button, el("p", { class: "hint", id: noteId, text: item.adopt.reason }));
  }

  function itemCard(s, item) {
    return el("li", { class: "card" }, el("h4", { text: item.title }), el("p", { class: "hint", text: item.meta }),
      item.lines.length ? el("ul", {}, ...item.lines.map((line) => el("li", { text: line }))) : null, adoptControl(s, item));
  }

  function groupSection(s, group) {
    return el("section", { "aria-label": group.label }, el("h3", { text: t("{label} ({count})", { label: group.label, count: group.items.length }) }),
      el("ul", { class: "discovery-list" }, ...group.items.map((item) => itemCard(s, item))));
  }

  function notFoundSection(model) {
    if (!model.notFound.length) return null;
    const label = t("In the project, not found on the bus");
    return el("section", { "aria-label": label }, el("h3", { text: t("{label} ({count})", { label, count: model.notFound.length }) }),
      el("ul", { class: "discovery-list" }, ...model.notFound.map((d) => el("li", { class: "card" }, el("h4", { text: d.name || d.address }),
        el("p", { class: "hint", text: t("{address} · did not answer on the second try either", { address: d.address }) })))));
  }

  function draw(s, model) {
    s.parts.summary.textContent = model.summary;
    s.parts.blocked.replaceChildren(...(model.blocked ? [model.blocked, model.busConnected ? null : el("a", { href: "#project", text: ` ${t("To the project settings")}` })] : []).filter(Boolean));
    s.parts.productHint.textContent = model.productHint;
    s.parts.productHint.hidden = !model.productHint;
    setEnabled(s.parts.start, model.canStart);
    const sections = [adoptAllControl(s, model), ...model.groups.map((group) => groupSection(s, group)), notFoundSection(model)].filter(Boolean);
    s.parts.results.replaceChildren(...(sections.length ? sections : [el("p", { class: "hint", text: t("No devices.") })]));
  }

  // All new devices at once (guided setup, step "Geräte übernehmen"): one after the other, like the single button; a device that cannot
  // be adopted is named and the others go on. Adopting reads each device and changes only the project file.
  function adoptAllControl(s, model) {
    const items = model.groups.flatMap((group) => group.items).filter((item) => item.adopt && item.adopt.allowed);
    if (items.length < 2) return null;
    const button = actionButton(t("Adopt all new devices ({count})", { count: items.length }),() => adoptAll(s, items, button), "button button-primary");
    return el("div", { class: "transfer-actions" }, button);
  }

  async function adoptAll(s, items, button) {
    if (button.hasAttribute("aria-disabled")) return;
    setEnabled(button, false);
    const failed = [];
    for (const [index, item] of items.entries()) {
      s.parts.notice.hidden = false;
      s.parts.notice.replaceChildren(kit.loadingState(t("Reading and adopting device {address} ({index} of {total}) …", { address: item.address, index: index + 1, total: items.length })));
      const result = D.adoptResult(await kit.api("discovery.adopt", { body: { observation_id: item.id } }));
      if (!s.context.isCurrent()) return;
      if (!result.ok) failed.push(`${item.address}: ${result.text}`);
    }
    const done = t("{done} of {total} devices adopted.", { done: items.length - failed.length, total: items.length }); // total is at least 2 (see adoptAllControl)
    s.parts.notice.replaceChildren(el("p", { text: done }), failed.length ? el("ul", {}, ...failed.map((text) => el("li", { text }))) : "");
    kit.refreshChangeBar();
    await refresh(s);
  }

  async function refresh(s) {
    clearTimeout(s.timer);
    const model = D.snapshotModel(await kit.api("discovery.get"), { editable: s.editable, productFiles: s.productFiles });
    if (!s.context.isCurrent()) return;
    if (model.state !== "ready") return s.parts.results.replaceChildren(stateBox("error", model.message, () => refresh(s)));
    draw(s, model);
    if (model.running) s.timer = setTimeout(() => refresh(s), D.POLL_MS);
    return model;
  }

  async function start(s) {
    const problem = D.lineProblem(s.parts.line.value);
    s.parts.error.textContent = problem;
    if (problem || s.parts.start.hasAttribute("aria-disabled")) return s.parts.line.focus();
    setEnabled(s.parts.start, false);
    const answer = await kit.api("discovery.start", { body: D.startBody(s.parts.line.value) });
    if (!s.context.isCurrent()) return;
    if (!answer.ok) s.parts.error.textContent = D.failureText(answer);
    await refresh(s);
  }

  async function adopt(s, item, button) {
    if (button.hasAttribute("aria-disabled")) return;
    setEnabled(button, false);
    button.setAttribute("aria-busy", "true");
    const progress = kit.loadingState(t("Reading and adopting device {address} …", { address: item.address }));
    button.after(progress);
    const result = D.adoptResult(await kit.api("discovery.adopt", { body: { observation_id: item.id } }));
    if (!s.context.isCurrent()) return;
    if (!result.ok) {
      progress.remove();
      button.removeAttribute("aria-busy");
      setEnabled(button, true);
      return kit.toast(result.text, "error");
    }
    s.parts.notice.replaceChildren(...[el("p", { text: result.text }), result.href ? el("a", { href: result.href, text: t("Open the device parameters") }) : null].filter(Boolean));
    s.parts.notice.hidden = false;
    kit.refreshChangeBar();
    await refresh(s);
    s.parts.notice.focus();
  }

  function searchForm(s) {
    s.parts.line = el("input", { id: "dv-line", type: "text", value: "1.1", autocomplete: "off", inputmode: "decimal", maxlength: "5", "aria-describedby": "dv-line-hint dv-error" });
    s.parts.start = actionButton(t("Search the bus"), () => start(s), "button button-primary");
    s.parts.error = el("p", { id: "dv-error", class: "hint", role: "alert" });
    const form = el("form", { class: "fn-form", "aria-label": t("Search a line") },
      el("div", { class: "fn-field" }, el("label", { for: "dv-line", text: t("Line (area.line)") }), s.parts.line, el("p", { class: "hint", id: "dv-line-hint", text: t("For example 1.1 for area 1, line 1.") })),
      s.parts.error, s.parts.start);
    form.addEventListener("submit", (event) => { event.preventDefault(); start(s); });
    return form;
  }

  function paint(s) {
    s.parts.summary = el("p", { role: "status" });
    s.parts.blocked = el("p", { class: "hint" });
    s.parts.productHint = el("p", { class: "note", role: "note", hidden: true });
    s.parts.notice = el("div", { class: "note", role: "status", tabindex: "-1", hidden: true });
    s.parts.results = el("div", {}, kit.loadingState(t("Loading the state of the search …")));
    kit.renderMain(el("section", { class: "settings-view" }, el("div", { class: "view-title" }, el("h1", { text: title() })), el("p", { class: "view-intro", text: intro() }),
      s.parts.productHint, searchForm(s), s.parts.blocked, s.parts.summary, el("h2", { class: "panel-title", text: t("Result") }), s.parts.notice, s.parts.results));
  }

  async function render(_arg, context) {
    kit.renderMain(kit.loadingState(t("Loading the bus search …")));
    const [project, products] = await Promise.all([kit.api("project.get"), kit.api("project.product-data.list")]);
    if (!context.isCurrent()) return;
    const productFiles = products.ok ? products.data.files.length : null;
    const s = { context, editable: project.ok && project.data.editable === true, productFiles, parts: {}, timer: null };
    paint(s);
    return refresh(s);
  }

  root.DiscoveryView = { render };
  if (typeof Views !== "undefined") Views.register("discovery", render);
}
