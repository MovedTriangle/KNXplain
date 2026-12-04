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

  // Feather icons (https://feathericons.com, MIT), 24x24 grid, drawn with a 1.5px stroke. Always decorative: the text next to them carries the meaning.
  const ICON_STROKE = "1.5";
  const FILLED_ICONS = new Set(["grip"]); // not Feather: a filled shape on a 16x16 grid (SVG Repo), drawn without a stroke
  const ICONS = {
    undo: '<polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/>',
    diff: '<circle cx="12" cy="12" r="4"/><line x1="1.05" y1="12" x2="7" y2="12"/><line x1="17.01" y1="12" x2="22.96" y2="12"/>',
    send: '<line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/>',
    refresh: '<polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>',
    check: '<polyline points="20 6 9 17 4 12"/>',
    info: '<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>',
    warning: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    close: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    search: '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
    move: '<polyline points="5 9 2 12 5 15"/><polyline points="9 5 12 2 15 5"/><polyline points="15 19 12 22 9 19"/><polyline points="19 9 22 12 19 15"/><line x1="2" y1="12" x2="22" y2="12"/><line x1="12" y1="2" x2="12" y2="22"/>',
    circle: '<circle cx="12" cy="12" r="10"/>',
    plus: '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/>',
    "plus-circle": '<circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="16"/><line x1="8" y1="12" x2="16" y2="12"/>',
    "file-plus": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="12" y1="18" x2="12" y2="12"/><line x1="9" y1="15" x2="15" y2="15"/>',
    edit: '<path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>',
    grip: '<path fill-rule="evenodd" d="M7.375 3.67c0-.645-.56-1.17-1.25-1.17s-1.25.525-1.25 1.17c0 .646.56 1.17 1.25 1.17s1.25-.524 1.25-1.17zm0 8.66c0-.646-.56-1.17-1.25-1.17s-1.25.524-1.25 1.17c0 .645.56 1.17 1.25 1.17s1.25-.525 1.25-1.17zm-1.25-5.5c.69 0 1.25.525 1.25 1.17 0 .645-.56 1.17-1.25 1.17S4.875 8.645 4.875 8c0-.645.56-1.17 1.25-1.17zm5-3.16c0-.645-.56-1.17-1.25-1.17s-1.25.525-1.25 1.17c0 .646.56 1.17 1.25 1.17s1.25-.524 1.25-1.17zm-1.25 7.49c.69 0 1.25.524 1.25 1.17 0 .645-.56 1.17-1.25 1.17s-1.25-.525-1.25-1.17c0-.646.56-1.17 1.25-1.17zM11.125 8c0-.645-.56-1.17-1.25-1.17s-1.25.525-1.25 1.17c0 .645.56 1.17 1.25 1.17s1.25-.525 1.25-1.17z"/>',
    "trash-2": '<polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/>',
    "hard-drive": '<line x1="22" y1="12" x2="2" y2="12"/><path d="M5.45 5.11L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/><line x1="6" y1="16" x2="6.01" y2="16"/><line x1="10" y1="16" x2="10.01" y2="16"/>',
    "chevrons-left": '<polyline points="11 17 6 12 11 7"/><polyline points="18 17 13 12 18 7"/>',
    "chevrons-right": '<polyline points="13 17 18 12 13 7"/><polyline points="6 17 11 12 6 7"/>',
    "arrow-right-circle": '<circle cx="12" cy="12" r="10"/><polyline points="12 16 16 12 12 8"/><line x1="8" y1="12" x2="16" y2="12"/>',
    clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    home: '<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    layers: '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
    box: '<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/>',
    server: '<rect x="2" y="2" width="20" height="8" rx="2" ry="2"/><rect x="2" y="14" width="20" height="8" rx="2" ry="2"/><line x1="6" y1="6" x2="6.01" y2="6"/><line x1="6" y1="18" x2="6.01" y2="18"/>',
    loader: '<line x1="12" y1="2" x2="12" y2="6"/><line x1="12" y1="18" x2="12" y2="22"/><line x1="4.93" y1="4.93" x2="7.76" y2="7.76"/><line x1="16.24" y1="16.24" x2="19.07" y2="19.07"/><line x1="2" y1="12" x2="6" y2="12"/><line x1="18" y1="12" x2="22" y2="12"/><line x1="4.93" y1="19.07" x2="7.76" y2="16.24"/><line x1="16.24" y1="7.76" x2="19.07" y2="4.93"/>',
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

  // The shapes are fixed strings above, parsed as SVG (never user text). `size` is the edge length in px.
  function icon(name, size = 20) {
    const markup = `<svg xmlns="${SVG_NS}">${ICONS[name] || ICONS.info}</svg>`;
    const svg = document.importNode(new DOMParser().parseFromString(markup, "image/svg+xml").documentElement, true);
    const look = FILLED_ICONS.has(name) ? { viewBox: "0 0 16 16", fill: "currentColor" }
      : { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": ICON_STROKE, "stroke-linecap": "round", "stroke-linejoin": "round" };
    for (const [key, value] of Object.entries({ ...look, width: size, height: size, "aria-hidden": "true", focusable: "false", class: "icon" })) {
      svg.setAttribute(key, value);
    }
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

  // The bar shows only with at least one open change (also not while loading). An error and a closed gate stay visible: they carry a message or the read button.
  function changeBarHidden(state) {
    const { count, error, gate } = state || {};
    return !error && changeBarView({ count, gate }).buttonsDisabled && !withGate({}, gate).readAction;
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
    const undo = el("button", { type: "button", class: "button button-secondary icon-start" }, icon("chevrons-left"), t("Undo"));
    const send = el("button", { type: "button", class: "button button-primary icon-end" }, jobsLabel(), icon("arrow-right-circle"));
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
    host.hidden = changeBarHidden({ ...lastState, gate: transferGate });
    // The last undo disables the focused button: park the focus on <main> instead of dropping it to the page start.
    if (focused && (focused.disabled || focused.hidden || host.hidden)) document.getElementById("main").focus({ preventScroll: true });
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

  // The server counts only the edits that reach the device (configuration-draft.summary): a project-only text or a field without
  // device memory is saved and never programmed.
  const editsOf = (entry) => (entry && typeof entry === "object" && Number.isInteger(entry.edits) && entry.edits > 0 ? entry.edits : 0);

  // Open changes: every plan of the draft and every parameter edit of the configuration drafts (the slim summary). A device that only
  // has link changes (edits: 0) adds nothing: its plans are counted already. Never throws.
  function changeCount(plans, configurations) {
    const planCount = Array.isArray(plans) ? plans.length : 0;
    return planCount + (Array.isArray(configurations) ? configurations.reduce((sum, entry) => sum + editsOf(entry), 0) : 0);
  }

  // Reads the open changes (draft.list and configuration-draft.summary) and redraws the bar. Views call it after they changed a draft.
  async function refreshChangeBar(host = activeHost) {
    const sequence = ++loadSequence;
    const [answer, configurations] = await Promise.all([root.Api.request("draft.list"), root.Api.request("configuration-draft.summary")]);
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
    changeBarModel, changeBarView, changeBarHidden, changeCount, setTransferGate, jobsLabel, refreshChangeBar, undoNotice, newestPlanId, renderWorkspace,
    t, tPlural, locale: () => translation().locale() };
});
