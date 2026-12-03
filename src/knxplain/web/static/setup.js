"use strict";

// Pure part of the guided setup of a project (spec Benutzerführung, Stufe 3): the eight steps and the existing view each one opens, the
// offer of a new project, the three start modes with what they drop, the request bodies. No DOM, no server call. Every function never
// throws and the file also loads in Node (`require`). The DOM part is setup-view.js. The server stays the judge of every rule.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t, tPlural } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  // The texts are made when used (never at load), so they follow the language of the page.
  const steps = () => [
    { id: "gateway", title: t("Gateway"), href: "#project", text: t("Enter the IP address of the KNX/IP gateway and save it.") },
    { id: "products", title: t("Product data"), href: "#products", text: t("Upload the product data (.knxprod) of your devices.") },
    { id: "search", title: t("Bus search"), href: "#discovery", text: t("Search the line for devices. The search only reads.") },
    { id: "adopt", title: t("Adopt devices"), href: "#discovery", text: t("Adopt the devices that were found, all or one by one. KNXplain then reads them out.") },
    { id: "start_mode", title: t("Start mode"), href: "#setup/start", text: t("Choose whether KNXplain adopts the existing configuration or starts fresh.") },
    { id: "building", title: t("Building"), href: "#building", text: t("Create floors and rooms.") },
    { id: "assign", title: t("Assign devices"), href: "#rooms", text: t("Move each device to its room.") },
    { id: "functions", title: t("Functions"), href: "#rooms", text: t("Confirm the suggested functions or create new ones.") },
  ];
  // The value is the id of the mode (it goes to the server); only the texts are translated.
  const modes = () => [
    { value: "adopt", title: t("Adopt the existing configuration"), params: t("read out from the devices"),
      links: t("as in the devices, KNXplain suggests functions"), first: t("only later changes"), drops: false },
    { value: "fresh", title: t("Start fresh"), params: t("manufacturer default"), links: t("empty, new addresses by scheme"),
      first: t("every device in full"), drops: true },
    { value: "relink", title: t("Relink, keep parameters"), params: t("from the devices, unchanged"), links: t("empty, new addresses by scheme"),
      first: t("new address tables, parameters unchanged"), drops: true },
  ];

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const count = (value) => (typeof value === "number" && Number.isFinite(value) && value >= 0 ? Math.floor(value) : 0);

  // The step of a running setup: {index (1..8), total, title, text, href, back, next, last}; null when no setup runs.
  function stepModel(state) {
    if (!isObject(state) || state.state !== "running") return null;
    const all = steps();
    const index = Math.max(0, all.findIndex((step) => step.id === state.step));
    const step = all[index];
    return { index: index + 1, total: all.length, id: step.id, title: step.title, text: step.text, href: step.href,
      back: index > 0 ? all[index - 1].id : null, next: index < all.length - 1 ? all[index + 1].id : null, last: index === all.length - 1,
      label: t("Setup · Step {index} of {total}: {title}", { index: index + 1, total: all.length, title: step.title }) };
  }

  // The offer of a project that was never asked: shown once, until the user starts or declines it.
  function offerModel(state) {
    if (!isObject(state) || state.state !== "new") return null;
    return { title: t("Should KNXplain guide you through the setup?"),
      text: t("In eight steps: gateway, product data, bus search, devices, start mode, building, rooms and functions. You can stop at any time and continue later.") };
  }

  // What a new start drops, in words, from the counts of project.setup.get.
  function dropText(counts) {
    const data = isObject(counts) ? counts : {};
    return t("{addresses}, {links} and {functions} will be deleted from the project. KNXplain makes a backup first. The devices do not change until you program their jobs.", {
      addresses: tPlural("{count} group address", "{count} group addresses", count(data.group_addresses)),
      links: tPlural("{count} link", "{count} links", count(data.links)),
      functions: tPlural("{count} function", "{count} functions", count(data.functions)) });
  }

  // The three start modes; a mode that drops the links asks for an explicit confirmation naming what goes.
  function startModes(counts) {
    return modes().map((mode) => ({ ...mode, confirmText: mode.drops ? dropText(counts) : "" }));
  }

  const startBody = (mode, digest, confirmed) => ({ mode: modes().some((m) => m.value === mode) ? mode : "adopt",
    digest: typeof digest === "string" ? digest : "", confirmed: confirmed === true });

  // A new start may be sent: a known mode, and for a mode that drops the links the ticked confirmation.
  function canStart(mode, confirmed) {
    const chosen = modes().find((m) => m.value === mode);
    return Boolean(chosen) && (!chosen.drops || confirmed === true);
  }

  const setup = { steps, stepModel, offerModel, startModes, startBody, canStart };
  if (typeof module === "object" && module.exports) module.exports = setup;
  else globalThis.Setup = setup;
}
