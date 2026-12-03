"use strict";

// Shell of KNXplain: view registry, hash router, header and the live region.
// Views register themselves with Views.register(name, render). `render(arg, context)` fills <main id="main">
// (App.main) and may throw: the router shows a readable alert with "Reload" instead of a blank page.
// `context.isCurrent()` turns false when another view was opened meanwhile: a view checks it after every await
// before it writes into App.main, so a late answer never overwrites the newer view.
// All server calls go through Api.request (api.js, loaded before this file).

const DEFAULT_ROUTE = "rooms";
const { el, t } = Kit; // kit.js is loaded before this file
// The fixed texts of index.html (data-i18n) at once: this script stands at the end of <body>, the page is parsed.
Translate.applyToPage(document);

const Views = (() => {
  const registry = new Map();
  return {
    register(name, render) {
      if (typeof name !== "string" || !name || typeof render !== "function") throw new TypeError(t("View without a name or a function."));
      registry.set(name, render);
    },
    get: (name) => registry.get(name),
    names: () => [...registry.keys()],
  };
})();

function parseRoute(hash) {
  const text = (hash || "").replace(/^#/, "");
  const slash = text.indexOf("/");
  const name = slash < 0 ? text : text.slice(0, slash);
  const rest = slash < 0 ? "" : text.slice(slash + 1);
  try { return { name: name || DEFAULT_ROUTE, arg: decodeURIComponent(rest) }; }
  catch { return { name: name || DEFAULT_ROUTE, arg: rest }; } // malformed %-escape: keep the raw text
}

function describeError(error) {
  if (typeof error === "string" && error) return error;
  if (error instanceof Error && error.message) return error.message;
  if (error && typeof error.message === "string" && error.message) return error.message;
  return t("Something went wrong. Please reload.");
}

const App = {
  main: document.getElementById("main"),
  announce(text) {
    const region = document.getElementById("live-region");
    region.textContent = "";
    // A changed text node is announced reliably, an identical repeat is not: clear first, set in the next task.
    setTimeout(() => { region.textContent = text; }, 50);
  },
  describeError,
  refreshHeader: () => loadHeader(),
};

let generation = 0;

// Errors are role="alert" (announced at once, also when rendered after an await), loading and info texts role="status".
function showState(kind, text, retry) {
  const box = el("div", { class: `state state-${kind}`, role: kind === "error" ? "alert" : "status" }, el("p", { text }));
  if (retry) {
    const button = el("button", { type: "button", class: "button" }, t("Reload"));
    button.addEventListener("click", retry);
    box.append(button);
  }
  App.main.replaceChildren(box);
}

// Draws the navigation for the route `name` from the model of nav.js: the categories in the header (the active one is aria-current="true")
// and, in the second bar, the views of the active category (the open one is aria-current="page"). No active category hides the second bar.
function markCurrentNavigation(name) {
  const model = Nav.navModel(name);
  const link = (item, current) => el("li", {}, el("a", { href: item.href, "aria-current": item.current ? current : null, text: item.label }));
  document.querySelector("#main-nav ul").replaceChildren(...model.groups.map((group) => link(group, "true")));
  const sub = document.getElementById("sub-nav");
  sub.hidden = !model.sub;
  if (!model.sub) return sub.querySelector("ul").replaceChildren();
  sub.setAttribute("aria-label", t("Views: {category}", { category: model.sub.label }));
  sub.querySelector("ul").replaceChildren(...model.sub.items.map((item) => link(item, "page")));
}

async function route({ focus = true } = {}) {
  const current = ++generation;
  if (!location.hash) history.replaceState(null, "", `#${DEFAULT_ROUTE}`);
  const { name, arg } = parseRoute(location.hash);
  markCurrentNavigation(name);
  document.title = `${name} · KNXplain`;
  const render = Views.get(name);
  if (!render) {
    showState("info", t("This view is not available yet.")); // one announcement: the role="status" box, no extra live text
  } else {
    showState("info", t("Loading …"));
    try { await render(arg, { isCurrent: () => current === generation }); }
    catch (error) {
      if (current === generation) showState("error", describeError(error), () => route({ focus: false }));
    }
  }
  if (focus && current === generation) App.main.focus({ preventScroll: true });
}

// Project name of the header. A failed call shows "not available" and is announced.
// The advanced view of the project (the matrix for experts) comes with it: the navigation is drawn again with or without it.
async function loadHeader() {
  const name = document.getElementById("project-name");
  const project = await Api.request("project.get");
  if (project.ok) name.textContent = project.data.info.name || t("Unnamed");
  else { name.textContent = t("not available"); App.announce(t("Project name: {error}", { error: project.error.message })); }
  Nav.setAdvanced(project.ok && project.data.advanced_view === true);
  markCurrentNavigation(parseRoute(location.hash).name);
}

// The header search field opens the command palette (palette.js wires it): nothing to do for it here. The open changes are shown by the
// change bar (Kit.refreshChangeBar owns the draft call), not in the header.
// Another tab or a view may have changed the draft: every navigation reads the open changes again.
// The gate of the transfer belongs to the view of one device: every navigation removes it, the next view sets its own.
// The setup bar follows every route: its step may link the view just opened.
window.addEventListener("hashchange", () => { Kit.setTransferGate(null); route(); Kit.refreshChangeBar(); if (window.SetupView) SetupView.refreshBar(); });
// "load" fires after every later view script has registered itself, so the first route finds its view.
window.addEventListener("load", () => {
  const host = document.getElementById("change-bar-host");
  Kit.changeBar(host, {});
  Kit.refreshChangeBar(host);
  if (window.SetupView) SetupView.refreshBar();
  // The first route waits for the header: it knows whether the matrix belongs to the navigation
  loadHeader().finally(() => route({ focus: false }));
});
