"use strict";

// Command palette of KNXplain (Strg K / Cmd K, or the header search field). Loaded after kit.js and before app.js.
// rankHits, buildEntries, foldText, statusText and kindLabel are pure, never throw and also load in Node (`require`).
// The dialog part starts only when a document exists. All server calls go through Kit.api; the data loads on the first
// opening and is dropped on the next navigation or draft change.
(function (root, factory) {
  const palette = factory(root);
  if (typeof module === "object" && module.exports) module.exports = palette;
  else root.Palette = palette;
})(typeof window !== "undefined" ? window : globalThis, function (root) {
  const MAX_HITS = 20;
  const STRUCTURAL = new Set(["Building", "BuildingPart", "Floor"]); // containers of rooms, not rooms themselves
  const { t, tPlural } = typeof module === "object" && module.exports ? require("./translate.js") : root.Translate;
  const kindLabels = () => ({ view: t("View"), room: t("Room"), device: t("Device"), ga: t("Group address"), function: t("Function") });
  const NAV = root.Nav || (typeof module === "object" && module.exports ? require("./nav.js") : null); // nav.js is the one list of the views
  // The views with their labels, read when asked (the labels follow the language).
  const views = () => (NAV ? NAV.NAV_GROUPS.flatMap((group) => group.views.map((view) => [view.name, view.label])) : []);

  // --- pure part ---

  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const textOr = (value, fallback) => (isText(value) ? value.trim() : fallback);
  const list = (value) => (Array.isArray(value) ? value : []);
  const isObject = (value) => value !== null && typeof value === "object";

  // Lower case without accents: "Küche" -> "kuche", "Straße" -> "strasse". Non-text folds to "".
  function foldText(value) {
    if (typeof value !== "string") return "";
    return value.replaceAll("ß", "ss").replaceAll("ẞ", "SS").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); // i18n-ok: folding
  }

  function kindLabel(kind) {
    return kindLabels()[kind] || t("Entry");
  }

  function statusText(count, loading) {
    const hits = Number.isInteger(count) && count > 0 ? count : 0;
    const base = hits ? tPlural("{count} hit", "{count} hits", hits) : t("No hits");
    return loading ? t("{status}, more entries are loading", { status: base }) : base;
  }

  const WORD_CHAR = /[\p{L}\p{N}]/u;

  // 0 exact, 1 prefix, 2 word prefix, 3 substring of the label, 4 match in the hint only, -1 no match.
  function rankOf(item, query) {
    const label = foldText(item.label);
    if (label === query) return 0;
    if (label.startsWith(query)) return 1;
    for (let at = label.indexOf(query, 1); at !== -1; at = label.indexOf(query, at + 1)) {
      if (!WORD_CHAR.test(label[at - 1])) return 2;
    }
    if (label.includes(query)) return 3;
    return foldText(item.hint).includes(query) ? 4 : -1;
  }

  // Best hits first, stable within a rank, at most MAX_HITS. An empty query lists the views.
  function rankHits(query, entries) {
    const items = list(entries).filter((item) => isObject(item) && !Array.isArray(item));
    const text = foldText(query).trim().replace(/\s+/g, " ");
    if (!text) return items.filter((item) => item.kind === "view").slice(0, MAX_HITS);
    const ranked = [];
    items.forEach((item, index) => {
      const rank = rankOf(item, text);
      if (rank >= 0) ranked.push({ item, rank, index });
    });
    ranked.sort((a, b) => a.rank - b.rank || a.index - b.index);
    return ranked.slice(0, MAX_HITS).map((row) => row.item);
  }

  const encode = (id) => encodeURIComponent(id);

  // The views with an entry right now: an advanced one (the matrix) only in the advanced view of the project.
  function viewEntries() {
    return views().filter(([name]) => !NAV || NAV.isVisible(name)).map(([name, label]) => ({ kind: "view", label, hint: t("View"), href: `#${name}` }));
  }

  // Every object node of the tree with its parent entry, parents first. Iterative: a deep tree must not overflow the call stack.
  function treeEntries(tree) {
    const found = [];
    const stack = list(tree).map((node) => ({ node, parent: null })).reverse();
    while (stack.length) {
      const { node, parent } = stack.pop();
      if (!isObject(node)) continue;
      const here = { node, parent };
      found.push(here);
      for (const child of list(node.spaces).slice().reverse()) stack.push({ node: child, parent: here }); // slice: never reorder the caller's data
    }
    return found;
  }

  // Rooms with the names of their containers as hint.
  function roomEntries(tree) {
    return treeEntries(tree).filter(({ node }) => isText(node.id) && !STRUCTURAL.has(node.type)).map(roomEntry);
  }

  function roomEntry({ node, parent }) {
    const path = [];
    for (let up = parent; up; up = up.parent) if (isObject(up.node) && isText(up.node.name)) path.unshift(up.node.name.trim());
    return { kind: "room", label: textOr(node.name, t("Unnamed room")), hint: [t("Room"), path.join(" › ")].filter(Boolean).join(" · "),
      href: `#rooms/${encode(node.id)}`, id: node.id };
  }

  function deviceEntries(devices) {
    return list(devices).filter((device) => isObject(device) && isText(device.id)).map((device) => {
      const where = list(device.location).filter(isText).join(" › ");
      return { kind: "device", label: textOr(device.name, textOr(device.hardware, t("Device"))),
        hint: [isText(device.address) ? device.address.trim() : "", where].filter(Boolean).join(" · ") || t("Device"),
        href: `#parameters/${encode(device.id)}`, id: device.id };
    });
  }

  function addressEntries(gas) {
    return list(gas).filter((ga) => isObject(ga) && isText(ga.address)).map((ga) => {
      const address = ga.address.trim();
      return { kind: "ga", label: textOr(ga.name, address), hint: isText(ga.dpt) ? `${address} · DPT ${ga.dpt.trim()}` : address,
        href: "#matrix", id: address };
    });
  }

  // Room id -> its whole path ("Haus › EG › Küche"), for the hint of a function.
  function roomPaths(tree) {
    const paths = new Map();
    for (const entry of treeEntries(tree)) {
      if (!isText(entry.node.id)) continue;
      const names = [];
      for (let up = entry; up; up = up.parent) if (isText(up.node.name)) names.unshift(up.node.name.trim());
      paths.set(entry.node.id, names.join(" › "));
    }
    return paths;
  }

  // Function units (GET /api/functions): the focus view takes the unit id. The hint says where the function is.
  function functionEntries(units, tree) {
    const paths = roomPaths(tree);
    return list(units).filter((unit) => isObject(unit) && isText(unit.id)).map((unit) => {
      const where = unit.scope === "central" ? t("Across areas") : paths.get(unit.room_id) || "";
      return { kind: "function", label: textOr(unit.name, t("Function")), hint: [where, unit.planned === true ? t("in the draft") : ""].filter(Boolean).join(" · ") || t("Function"),
        href: `#focus/${encode(unit.id)}`, id: unit.id };
    });
  }

  // data: {tree, devices, gas, functions}, each part optional. The views are always there.
  function buildEntries(data) {
    const source = isObject(data) ? data : {};
    return [...viewEntries(), ...roomEntries(source.tree), ...deviceEntries(source.devices), ...addressEntries(source.gas),
      ...functionEntries(source.functions, source.tree)];
  }

  // --- dialog ---

  const fallbackError = () => t("An error occurred.");
  // The request names stay literal calls of the request function: the contract coverage test finds them by that text.
  function requestSources() {
    return [
      { key: "tree", pick: (data) => data && data.tree, answer: root.Api.request("project.get") },
      { key: "devices", pick: (data) => data, answer: root.Api.request("devices.list") },
      { key: "gas", pick: (data) => data, answer: root.Api.request("group-addresses.list") },
      { key: "functions", pick: (data) => data, answer: root.Api.request("functions.list") },
    ];
  }

  function createDialog(kit) {
    const { el } = kit;
    const input = el("input", { id: "palette-input", class: "palette-input", type: "text", role: "combobox", autocomplete: "off", spellcheck: "false",
      "aria-autocomplete": "list", "aria-expanded": "true", "aria-controls": "palette-list", placeholder: t("View, room, device or address") });
    const status = el("p", { class: "palette-status", role: "status", "aria-live": "polite" });
    const alertBox = el("div", { class: "palette-alert state state-error", role: "alert" });
    const results = el("ul", { id: "palette-list", class: "palette-list", role: "listbox", "aria-label": t("Hits") });
    const close = el("button", { type: "button", class: "button" }, t("Close"));
    const box = el("div", { class: "palette-box" }, el("label", { for: "palette-input", text: t("Search and jump") }), input,
      el("p", { class: "hint palette-help", text: t("Arrow keys choose, Enter opens, Escape closes.") }), status, alertBox, results,
      el("div", { class: "palette-actions" }, close));
    const dialog = el("dialog", { class: "palette", "aria-label": t("Command palette") }, box);
    document.body.append(dialog);
    return { dialog, input, status, alertBox, results, close };
  }

  function setup() {
    const kit = root.Kit;
    const state = { ui: null, trigger: null, entries: buildEntries(null), cache: null, hits: [], active: 0, loading: false, loadId: 0, generation: 0 };
    const ui = () => state.ui || (state.ui = wire(createDialog(kit)));

    function showHits() {
      const { input, status, results } = ui();
      state.hits = rankHits(input.value, state.entries);
      state.active = Math.min(state.active, Math.max(0, state.hits.length - 1));
      results.replaceChildren(...state.hits.map((hit, index) => kit.el("li", { id: `palette-option-${index}`, class: "palette-option", role: "option",
        "aria-selected": "false", "data-index": String(index) }, kit.el("span", { class: "palette-kind", text: kindLabel(hit.kind) }),
        kit.el("span", { class: "palette-label", text: textOr(hit.label, t("Entry")) }), kit.el("span", { class: "palette-hint", text: textOr(hit.hint, "") }))));
      status.textContent = statusText(state.hits.length, state.loading);
      markActive();
    }

    function markActive() {
      const { input, results } = ui();
      for (const option of results.children) option.setAttribute("aria-selected", option.dataset.index === String(state.active) ? "true" : "false");
      const current = results.children[state.active];
      if (current) { input.setAttribute("aria-activedescendant", current.id); current.scrollIntoView({ block: "nearest" }); }
      else input.removeAttribute("aria-activedescendant");
    }

    function move(step) {
      if (!state.hits.length) return;
      state.active = (state.active + step + state.hits.length) % state.hits.length;
      markActive();
    }

    function follow(index) {
      const hit = state.hits[index];
      if (!hit || !isText(hit.href)) return;
      ui().dialog.close();
      if (location.hash !== hit.href) location.hash = hit.href; // the router moves the focus to <main> afterwards
    }

    function showAlert(text) {
      const { alertBox } = ui();
      if (!text) { alertBox.replaceChildren(); return; }
      const retry = kit.el("button", { type: "button", class: "button" }, t("Try again"));
      retry.addEventListener("click", () => { load(); ui().input.focus(); });
      alertBox.replaceChildren(kit.el("p", { text }), retry);
    }

    // Reads the four sources through Kit.api. A failed part is reported inside the dialog, the others still count.
    async function load() {
      const id = ++state.loadId;
      const generation = state.generation;
      state.loading = true;
      showAlert("");
      showHits();
      const sources = requestSources();
      const failure = () => ({ ok: false, error: { message: fallbackError() } });
      const answers = await Promise.all(sources.map((source) => Promise.resolve(source.answer).catch(failure)));
      if (id !== state.loadId) return;
      state.loading = false;
      const data = {};
      sources.forEach((source, index) => { if (answers[index] && answers[index].ok) data[source.key] = source.pick(answers[index].data); });
      state.entries = buildEntries(data);
      const failed = answers.find((answer) => !answer || !answer.ok);
      if (failed) showAlert(t("The search data could not be loaded completely: {error}", { error: textOr(failed.error && failed.error.message, fallbackError()) }));
      else if (generation === state.generation) state.cache = state.entries;
      showHits();
    }

    function open(seed = "") {
      const { dialog, input } = ui();
      if (!dialog.open) {
        const active = document.activeElement;
        state.trigger = active && active !== document.body ? active : document.getElementById("search-input");
        state.active = 0;
        dialog.showModal();
        if (state.cache) { state.entries = state.cache; state.loading = false; showAlert(""); }
        else load();
      }
      input.value = seed;
      showHits();
      input.focus();
    }

    function wire(parts) {
      const { dialog, input, results, close } = parts;
      input.addEventListener("input", () => { state.active = 0; showHits(); });
      input.addEventListener("keydown", (event) => {
        if (event.key === "ArrowDown") { event.preventDefault(); move(1); }
        else if (event.key === "ArrowUp") { event.preventDefault(); move(-1); }
        else if (event.key === "Enter") { event.preventDefault(); follow(state.active); }
      });
      results.addEventListener("mousedown", (event) => event.preventDefault()); // the input keeps the focus
      results.addEventListener("click", (event) => {
        const option = event.target.closest("[data-index]");
        if (option) follow(Number(option.dataset.index));
      });
      close.addEventListener("click", () => dialog.close());
      dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
      dialog.addEventListener("keydown", (event) => kit.trapTab(event, dialog));
      dialog.addEventListener("close", returnFocus);
      return parts;
    }

    function returnFocus() {
      const trigger = state.trigger && state.trigger.isConnected ? state.trigger : document.getElementById("search-input");
      if (trigger) trigger.focus({ preventScroll: true });
    }

    function invalidate() { state.cache = null; state.generation += 1; }

    document.addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k") { event.preventDefault(); open(); }
    });
    document.addEventListener("draftchange", invalidate);
    window.addEventListener("hashchange", invalidate);
    wireHeaderSearch(open);
  }

  // The header field only opens the palette (click, Enter, or the first typed characters); it never opens on focus,
  // because closing the palette returns the focus to it.
  function wireHeaderSearch(open) {
    const form = document.getElementById("global-search");
    const field = document.getElementById("search-input");
    if (!form || !field) return;
    field.setAttribute("aria-haspopup", "dialog");
    field.setAttribute("aria-keyshortcuts", "Control+K Meta+K");
    form.addEventListener("submit", (event) => { event.preventDefault(); open(); });
    field.addEventListener("click", () => open());
    field.addEventListener("input", () => { const seed = field.value; field.value = ""; open(seed); });
  }

  if (typeof document !== "undefined" && root.Kit) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", setup);
    else setup();
  }

  return { rankHits, buildEntries, foldText, statusText, kindLabel, views };
});
