"use strict";

// Shared UI kit of KNXplain: DOM helpers, toasts and the change bar. Loaded after api.js and before app.js.
// Server calls go through Api.request only (Kit.api is the same function). The file also loads in Node (`require`)
// so the pure view models (changeBarModel, changeBarView) can be tested without a DOM.
(function (root, factory) {
  const kit = factory(root);
  if (typeof module === "object" && module.exports) module.exports = kit;
  else root.Kit = kit;
})(typeof window !== "undefined" ? window : globalThis, function (root) {
  const TOAST_SECONDS = 8;
  const SVG_NS = "http://www.w3.org/2000/svg";
  // translate.js (loaded before) holds t, tPlural and locale; Kit passes them on. Texts are translated when used, never at load.
  const translation = () => (typeof module === "object" && module.exports ? require("./translate.js") : root.Translate);
  const t = (text, values) => translation().t(text, values);
  const tPlural = (one, many, count, values) => translation().tPlural(one, many, count, values);
  const jobsLabel = () => t("To the jobs"); // the only way from the bar to the bus: the job list (#jobs), its review and its approval

  // 24x24 stroke icons, always decorative: the text next to them carries the meaning.
  const ICONS = {
    undo: "M9 14 4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3",
    diff: "M8 3v12M16 21V9M8 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM16 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z",
    send: "M22 2 11 13M22 2l-7 20-4-9-9-4 20-7Z",
    refresh: "M21 12a9 9 0 1 1-3-6.7L21 8M21 3v5h-5",
    check: "m5 12 5 5L20 7",
    info: "M12 11v6M12 7.5v.01M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Z",
    warning: "M12 9v4M12 17v.01M10.3 4 2.5 18a2 2 0 0 0 1.7 3h15.6a2 2 0 0 0 1.7-3L13.7 4a2 2 0 0 0-3.4 0Z",
    close: "M6 6l12 12M18 6 6 18",
    search: "M21 21l-4.3-4.3M11 18a7 7 0 1 1 0-14 7 7 0 0 1 0 14Z",
  };

  // --- DOM helpers ---

  // el("button", {class: "button", type: "button"}, "Text", node): `text` sets textContent, null/false skips an attribute.
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "text") node.textContent = value;
      else node.setAttribute(key, value === true ? "" : value);
    }
    for (const child of children.flat()) if (child) node.append(child);
    return node;
  }

  function icon(name) {
    const svg = document.createElementNS(SVG_NS, "svg");
    for (const [key, value] of Object.entries({ viewBox: "0 0 24 24", width: "20", height: "20", fill: "none", stroke: "currentColor",
      "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", focusable: "false", class: "icon" })) {
      svg.setAttribute(key, value);
    }
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", ICONS[name] || ICONS.info);
    svg.append(path);
    return svg;
  }

  function pageHeading(title, intro) {
    return el("header", { class: "page-heading" }, el("h1", { text: title }), intro ? el("p", { class: "intro", text: intro }) : null);
  }

  function renderMain(...nodes) {
    const main = document.getElementById("main");
    main.classList.remove("has-workspace");
    main.replaceChildren(...nodes.flat().filter(Boolean));
  }

  // The three-column workspace of the board layout: a sidebar (list of what can be chosen), the main column and a detail column. Each part
  // is optional and scrolls on its own; <main> keeps the height of the window. `sidebarLabel` and `asideLabel` name the two landmarks.
  function renderWorkspace({ sidebar, main, aside, sidebarLabel = t("Selection"), asideLabel = t("Details") } = {}) {
    const host = document.getElementById("main");
    host.classList.add("has-workspace");
    const part = (tag, className, label, nodes) => (nodes ? el(tag, { class: className, "aria-label": label }, ...[nodes].flat().filter(Boolean)) : null);
    host.replaceChildren(el("div", { class: `workspace${sidebar ? " has-sidebar" : ""}${aside ? " has-aside" : ""}` },
      part("nav", "ws-sidebar", sidebarLabel, sidebar), part("section", "ws-main", null, main), part("aside", "ws-aside", asideLabel, aside)));
  }

  // showModal blocks the page behind a dialog, but Tab can still leave for the browser bar: wrap inside the dialog.
  function trapTab(event, dialog) {
    if (event.key !== "Tab") return;
    const items = [...dialog.querySelectorAll("a[href], input, button, select, textarea")].filter((node) => !node.disabled);
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }

  function loadingState(text = t("Loading …")) {
    return el("div", { class: "state", role: "status" }, el("span", { class: "spinner", "aria-hidden": "true" }), " ", el("span", { text }));
  }

  // --- toasts ---

  const toastLabels = () => ({ info: t("Note"), ok: t("Done"), error: t("Error") });

  function toastRegion() {
    let region = document.getElementById("toast-region");
    if (!region) {
      region = el("div", { id: "toast-region", class: "toast-region", role: "region", "aria-label": t("Messages"), "aria-live": "polite" });
      document.body.append(region);
    }
    return region;
  }

  // Only a non-empty string is shown. Anything else (undefined, an object) would print "undefined" or "[object Object]".
  function toastText(message) {
    return typeof message === "string" && message.trim() ? message : t("An error occurred.");
  }

  // Errors stay until they are closed, other messages leave after a while. Every toast has a close button and a text label.
  // An error box is role="alert": it is announced at once, a polite region would wait behind other speech.
  function toast(message, kind = "info") {
    const labels = toastLabels();
    const level = labels[kind] ? kind : "info";
    const close = el("button", { type: "button", class: "toast-close", "aria-label": t("Close message") }, icon("close"));
    const box = el("div", { class: `toast toast-${level}`, role: level === "error" ? "alert" : null },
      icon(level === "error" ? "warning" : level === "ok" ? "check" : "info"),
      el("p", {}, el("strong", { text: `${labels[level]}: ` }), toastText(message)), close);
    close.addEventListener("click", () => box.remove());
    toastRegion().append(box);
    if (level !== "error") setTimeout(() => box.remove(), TOAST_SECONDS * 1000);
    return box;
  }

  // --- change bar: pure view models ---

  // Whole numbers from 1 up are open changes, everything else (NaN, negative, text, null) counts as none: never throws.
  function changeBarModel(count) {
    const open = typeof count === "number" && Number.isFinite(count) ? Math.max(0, Math.floor(count)) : 0;
    if (open === 0) return { text: t("No open changes"), buttonsDisabled: true };
    return { text: tPlural("{count} change not yet transferred to the bus", "{count} changes not yet transferred to the bus", open), buttonsDisabled: false };
  }

  // The gate of "Auf Bus übertragen" by the age of the reading of the device the view shows: {allowed, reason, onRead, busy}.
  // Only `allowed: false` closes it (an odd value is ignored: the server refuses an old reading anyway). A closed gate disables the
  // transfer, names the reason in the text and offers "Neu auslesen und Entwurf prüfen", also when no change is open.
  function withGate(base, gate) {
    if (!gate || typeof gate !== "object" || gate.allowed !== false) return base;
    const reason = typeof gate.reason === "string" && gate.reason.trim() ? gate.reason.trim() : t("Reading too old");
    return { ...base, text: `${base.text} · ${reason}`, sendDisabled: true, readAction: true };
  }

  // state: {count, error, gate}. No count yet = loading, an error text replaces the count. A running removal (state.busy) does not
  // disable anything: a disabled button loses the keyboard focus, undoLast ignores a second click itself.
  function changeBarView(state) {
    const { count, error, gate } = state || {};
    if (error) return withGate({ text: t("Changes not available: {error}", { error }), buttonsDisabled: true }, gate);
    if (typeof count !== "number") return withGate({ text: t("Changes are loading …"), buttonsDisabled: true }, gate);
    return withGate(changeBarModel(count), gate);
  }

  // --- change bar: DOM and behaviour ---

  const bars = new WeakMap(); // host -> its buttons and text, so a re-render updates in place and aria-live announces it
  let activeHost = null;
  let loadSequence = 0;
  let removing = false;
  let lastState = {};
  let transferGate = null; // set by the view of one device (setTransferGate), cleared on every navigation

  function buildBar(host) {
    const text = el("p", { class: "change-bar-text", role: "status", "aria-live": "polite" });
    const undo = el("button", { type: "button", class: "button" }, t("Undo"));
    const send = el("button", { type: "button", class: "button button-primary" }, jobsLabel());
    send.addEventListener("click", () => { location.hash = "#jobs"; });
    undo.addEventListener("click", undoLast);
    const read = el("button", { type: "button", class: "button", hidden: true }, t("Read again and check the draft"));
    read.addEventListener("click", () => { if (transferGate && typeof transferGate.onRead === "function") transferGate.onRead(); });
    host.replaceChildren(el("section", { class: "change-bar", "aria-label": t("Open changes") }, text, el("div", { class: "change-bar-actions" }, undo, send, read)));
    return { text, undo, send, read, buttons: [undo, send, read] };
  }

  // Disabled and hidden state of the three buttons for one view of the bar.
  function applyView(parts, view) {
    const off = view.buttonsDisabled === true;
    const busy = lastState.busy ? "true" : "false";
    parts.undo.disabled = off;
    parts.send.disabled = off || view.sendDisabled === true;
    parts.read.hidden = view.readAction !== true;
    for (const button of parts.buttons) button.setAttribute("aria-busy", button === parts.read && transferGate && transferGate.busy ? "true" : busy);
  }

  function changeBar(host, state) {
    if (!host) return;
    activeHost = host;
    lastState = state || {};
    const parts = bars.get(host) || buildBar(host);
    bars.set(host, parts);
    const view = changeBarView({ ...lastState, gate: transferGate });
    if (parts.text.textContent !== view.text) parts.text.textContent = view.text;
    parts.text.dataset.open = view.buttonsDisabled ? "false" : "true"; // open changes are written in the warning colour (the words stay the same)
    const focused = parts.buttons.find((button) => button === document.activeElement);
    applyView(parts, view);
    // The last undo disables the focused button: park the focus on <main> instead of dropping it to the page start.
    if (focused && (focused.disabled || focused.hidden)) document.getElementById("main").focus({ preventScroll: true });
  }

  // The view of a device tells the bar whether its reading is recent enough to write (gate: see withGate), null removes it. Called
  // with a new object whenever the age or the busy flag changes.
  function setTransferGate(gate) {
    transferGate = gate && typeof gate === "object" ? gate : null;
    if (activeHost) changeBar(activeHost, lastState);
  }

  function announceDraft(count) {
    document.dispatchEvent(new CustomEvent("draftchange", { detail: { count } }));
  }

  // Edits that reach the device: a project-only text or a field without device memory (written false) is saved and never programmed.
  const reachesDevice = (edit) => !(edit && (edit.local === true || edit.written === false));
  const editsOf = (entry) => (entry && typeof entry === "object" && entry.plan && typeof entry.plan === "object" && Array.isArray(entry.plan.edits)
    ? entry.plan.edits.filter(reachesDevice).length : 0);

  // Open changes: every plan of the draft and every parameter edit of the configuration drafts. A device that only has link changes
  // (its configuration draft comes from the link plans, edits: []) adds nothing: its plans are counted already. Never throws.
  function changeCount(plans, configurations) {
    const planCount = Array.isArray(plans) ? plans.length : 0;
    return planCount + (Array.isArray(configurations) ? configurations.reduce((sum, entry) => sum + editsOf(entry), 0) : 0);
  }

  // Reads the open changes (draft.list and configuration-draft.list) and redraws the bar. Views call it after they changed a draft.
  async function refreshChangeBar(host = activeHost) {
    const sequence = ++loadSequence;
    const [answer, configurations] = await Promise.all([root.Api.request("draft.list"), root.Api.request("configuration-draft.list")]);
    if (sequence !== loadSequence) return null; // a newer call is on its way, its answer wins
    if (answer.ok && configurations.ok) {
      changeBar(host, { count: changeCount(answer.data, configurations.data), busy: removing });
      announceDraft(answer.data.length);
      return answer.data;
    }
    changeBar(host, { error: (answer.ok ? configurations : answer).error.message, busy: removing });
    announceDraft(null);
    return null;
  }

  // Id of the newest plan (the draft list is oldest first), null for an empty or odd list: never throws.
  function newestPlanId(plans) {
    const last = Array.isArray(plans) && plans.length ? plans[plans.length - 1] : null;
    return last && typeof last.id === "string" && last.id ? last.id : null;
  }

  // Toast kind and text for the answer of draft.remove. A 409 (later plans depend on it, a job runs) is a notice, not an
  // error: the server detail already says why, so only a short lead-in is added.
  function undoNotice(result) {
    const text = result && result.error && typeof result.error.message === "string" ? result.error.message : "";
    if (result && result.ok) return { kind: "ok", message: t("The last change was undone.") };
    if (result && result.status === 409) return { kind: "info", message: t("Not undone. {reason}", { reason: text }).trim() };
    return { kind: "error", message: toastText(text) };
  }

  // Removes the newest plan. The list is read here without the sequence of refreshChangeBar: a navigation or a draft
  // change meanwhile would supersede that read and the click would be lost without a word.
  async function undoLast() {
    if (removing) return;
    removing = true;
    changeBar(activeHost, { ...lastState, busy: true });
    try {
      const listed = await root.Api.request("draft.list");
      if (!listed.ok) return toast(listed.error.message, "error");
      const planId = newestPlanId(listed.data);
      if (!planId) return toast(t("There is no change to undo."), "info");
      const notice = undoNotice(await root.Api.request("draft.remove", { params: { plan_id: planId } }));
      toast(notice.message, notice.kind);
    } finally {
      removing = false;
      await refreshChangeBar();
    }
  }

  return { el, icon, pageHeading, renderMain, loadingState, trapTab, api: (name, options) => root.Api.request(name, options), toast, toastText, changeBar,
    changeBarModel, changeBarView, changeCount, setTransferGate, jobsLabel, refreshChangeBar, undoNotice, newestPlanId, renderWorkspace,
    t, tPlural, locale: () => translation().locale() };
});
