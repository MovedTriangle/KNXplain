"use strict";

// Navigation model of KNXplain, the one source of the views and their order: four categories by task (rooms: shape the rooms and their
// functions, jobs, bus: everything that needs the bus, project: master data and documents) and, below the active one, its views. The
// header shows the categories, a second bar the views of the active category; the command palette lists the same views. A view marked
// `advanced` (the matrix) is listed only when the project has its advanced view on (setAdvanced, read by app.js from project.get). The sub
// routes (a function, its focus, the parameters of a device) are registered views without an entry of their own: they open from a room or a
// function and count to "rooms". Pure apart from the advanced flag: no DOM, no server call, never throws; the file also loads in Node
// (`require`). The DOM part is in app.js.
// One block, not a wrapper function: strict mode keeps the names private.
{
  const { t } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  // The labels are translated when read (a getter): the language is known once /i18n.js ran.
  const groupLabels = () => ({ rooms: t("Rooms"), jobs: t("Jobs"), bus: t("Bus"), project: t("Project") });
  const viewLabels = () => ({ rooms: t("Rooms"), devices: t("Devices"), building: t("Building"), templates: t("Templates"), matrix: t("Matrix"),
    jobs: t("Jobs"), discovery: t("Bus search"), address: t("Assign address"), monitor: t("Monitor"), test: t("Test"), project: t("Settings"),
    products: t("Product data"), trades: t("Trades"), docs: t("Documents") });
  const NAV_GROUPS = [
    { id: "rooms", views: [["rooms"], ["devices"], ["building"], ["templates"], ["matrix", true]] },
    { id: "jobs", views: [["jobs"]] },
    { id: "bus", views: [["discovery"], ["address"], ["monitor"], ["test"]] },
    { id: "project", views: [["project"], ["products"], ["trades"], ["docs"]] },
  ].map((group) => ({ id: group.id, get label() { return groupLabels()[group.id]; },
    views: group.views.map(([name, advanced]) => ({ name, get label() { return viewLabels()[name]; }, advanced: advanced === true })) }));
  // Sub routes and their category: a function, its focus and the parameters of a device open from a room; the guided setup (its start
  // mode) belongs to the project.
  const SUBROUTE_GROUPS = { functions: "rooms", focus: "rooms", parameters: "rooms", setup: "project" };
  const SUBROUTES = Object.keys(SUBROUTE_GROUPS);
  const state = { advanced: false };

  function setAdvanced(on) {
    state.advanced = on === true;
  }

  const advanced = () => state.advanced;
  const viewOf = (name) => NAV_GROUPS.flatMap((group) => group.views).find((view) => view.name === name) || null;

  // A view has an entry: it is in a category and, if it is advanced, the advanced view is on.
  function isVisible(name) {
    const view = typeof name === "string" ? viewOf(name) : null;
    return view !== null && (!view.advanced || state.advanced);
  }

  // The category that holds a view, or null (an unknown name, anything that is no text). A hidden view still belongs to its category.
  function groupOf(name) {
    if (typeof name !== "string") return null;
    if (Object.prototype.hasOwnProperty.call(SUBROUTE_GROUPS, name)) return NAV_GROUPS.find((group) => group.id === SUBROUTE_GROUPS[name]);
    return NAV_GROUPS.find((group) => group.views.some((view) => view.name === name)) || null;
  }

  // What the shell draws for the route `name`: the categories (the active one is `current`, its link goes to its first view) and the
  // visible views of the active category ({label, items}) or null when no category is active. A new object on every call.
  function navModel(name) {
    const active = groupOf(name);
    const items = (group) => group.views.filter((view) => isVisible(view.name))
      .map((view) => ({ name: view.name, label: view.label, href: `#${view.name}`, current: view.name === name }));
    return {
      groups: NAV_GROUPS.map((group) => ({ id: group.id, label: group.label, href: `#${group.views[0].name}`, current: group === active })),
      sub: active ? { label: active.label, items: items(active) } : null,
    };
  }

  const nav = { NAV_GROUPS, SUBROUTES, SUBROUTE_GROUPS, groupOf, navModel, isVisible, setAdvanced, advanced };
  if (typeof module === "object" && module.exports) module.exports = nav;
  else globalThis.Nav = nav;
}
