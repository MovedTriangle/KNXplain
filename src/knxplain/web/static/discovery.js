"use strict";

// Pure part of the bus search view of KNXplain (#discovery): the check of the line, the view model of discovery.get (summary, groups of the
// found devices, whether a device can be adopted) and the texts after a start and an adoption. No DOM, no server call. Every function never
// throws and the file also loads in Node (`require`). The DOM part is discovery-view.js.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t, tPlural, locale } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const POLL_MS = 2000;
  const LINE = /^(\d|1[0-5])\.(\d|1[0-5])$/; // devices/discovery.py _LINE
  const EMPTY_APPLICATION = { number: 65535, version: 255 };
  const broken = () => t("The state of the bus search could not be read.");
  // The status words (new, known, ...) are identifiers of the server; only the heading of a group is shown.
  const groupTable = () => [
    ["new", t("New on the bus, not in the project")],
    ["no_application", t("In the project, but without a loaded application")],
    ["other_application", t("In the project, but with a different application")],
    ["unreadable", t("In the project, application not readable")],
    ["known", t("Found in the project")],
    ["other", t("Other responses")],
  ];
  const phaseTexts = () => ({ search: t("Search"), confirm: t("Confirming project devices"), read: t("Reading devices") });

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value.trim() : "");
  const list = (value) => (Array.isArray(value) ? value : []);

  function lineProblem(value) {
    return LINE.test(text(value)) ? "" : t("The line has the form area.line, for example 1.1 (area and line 0 to 15).");
  }

  const startBody = (value) => ({ line: text(value) });

  function failureText(result) {
    const message = isObject(result) && isObject(result.error) ? text(result.error.message) : "";
    return message || t("The request failed.");
  }

  function dateText(iso) {
    const date = new Date(iso);
    return Number.isNaN(date.getTime()) ? text(iso) : date.toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" });
  }

  function runningSummary(progress) {
    const p = isObject(progress) ? progress : {};
    const values = { phase: phaseTexts()[p.phase] || t("Working"), current: text(p.current), done: Number(p.done) || 0, total: Number(p.total) || 0 };
    return values.current ? t("{phase} ({current}): {done} of {total}", values) : t("{phase}: {done} of {total}", values);
  }

  function summary(data, devices, notFound) {
    if (data.state === "running") return runningSummary(data.progress);
    if (!text(data.finished)) return t("No search has been run yet.");
    const fresh = devices.filter((d) => d.status === "new").length;
    return t("Line {line}: {devices} found, {fresh} of them new, {missing} not found. As of {date}.", {
      line: text(data.line), devices: tPlural("{count} device", "{count} devices", devices.length), fresh,
      missing: tPlural("{count} project device", "{count} project devices", notFound.length), date: dateText(data.finished),
    });
  }

  const noApplication = (d) => d.reason === "not_loaded" || (isObject(d.program) && d.program.number === EMPTY_APPLICATION.number && d.program.version === EMPTY_APPLICATION.version);

  function adoptModel(d, options) {
    if (d.status !== "new") return null;
    const label = isObject(d.application) && d.application.exact !== false ? t("Adopt into the project") : t("Adopt without manufacturer data");
    const blocked = (reason) => ({ allowed: false, label, reason });
    if (!options.editable) return blocked(t("This project is read-only."));
    if (noApplication(d)) return blocked(t("Adoption is not possible: No application is loaded in the device."));
    if (!options.busConnected) return blocked(t("No gateway is set."));
    return { allowed: true, label, reason: "" };
  }

  // Like the label on the device: manufacturer, colon, number. Absent in results of older versions: no line.
  function serialLine(d) {
    if (!("serial_number" in d)) return "";
    const serial = text(d.serial_number).toUpperCase();
    return /^[0-9A-F]{12}$/.test(serial) ? t("Serial number {serial}", { serial: `${serial.slice(0, 4)}:${serial.slice(4)}` }) : t("No serial number read");
  }

  function programLine(d) {
    if (noApplication(d)) return t("No application loaded in the device");
    if (!isObject(d.program)) return t("Application unknown");
    const values = { number: d.program.number, version: d.program.version };
    return isObject(d.application) ? t("Application {number}, version {version}", values) : t("Application {number}, version {version} (no product data found)", values);
  }

  function differenceLine(d) {
    if (d.status !== "known" || typeof d.differences !== "number") return "";
    if (d.differences === 0) return t("The links match the project.");
    return tPlural("{count} difference from the links in the project.", "{count} differences from the links in the project.", d.differences);
  }

  function detailLines(d) {
    return [serialLine(d), programLine(d), text(d.problem), differenceLine(d)].filter(Boolean);
  }

  function itemModel(d, options) {
    const title = text(isObject(d.product) && d.product.name) || text(isObject(d.application) && d.application.name) || t("Unknown product");
    const meta = [d.address, text(d.manufacturer_name) || t("Manufacturer unknown"), t("Mask version {mask}", { mask: text(d.mask) || t("unknown") })].join(" · ");
    return { id: d.observation_id, address: d.address, title, meta, lines: detailLines(d), adopt: adoptModel(d, options) };
  }

  function groupsOf(devices, options) {
    const groups = groupTable();
    const known = new Set(groups.map(([status]) => status));
    const statusOf = (d) => (known.has(d.status) ? d.status : "other");
    return groups.map(([status, label]) => ({ status, label, items: devices.filter((d) => statusOf(d) === status).map((d) => itemModel(d, options)) }))
      .filter((group) => group.items.length);
  }

  // View model of the answer of discovery.get (or discovery.start). state: "ready" | "error". Never throws.
  function snapshotModel(answer, options) {
    if (!isObject(answer) || answer.ok !== true) return { state: "error", message: isObject(answer) && answer.ok === false ? failureText(answer) : broken() };
    const data = answer.data;
    if (!isObject(data) || !Array.isArray(data.devices)) return { state: "error", message: broken() };
    const devices = data.devices.filter((d) => isObject(d) && typeof d.observation_id === "string" && typeof d.address === "string");
    const notFound = list(data.not_found).filter((d) => isObject(d) && typeof d.address === "string").map((d) => ({ address: d.address, name: text(d.name) }));
    const running = data.state === "running";
    const busConnected = data.bus_available === true; // a set gateway: the search connects on demand
    const blocked = !busConnected ? t("No gateway is set. Enter the gateway in the project settings.") : running ? t("A search is running.") : "";
    return {
      state: "ready", running, busConnected, canStart: !blocked, blocked, summary: summary(data, devices, notFound),
      productHint: !isObject(options) || options.productFiles !== 0 ? "" : t("There is no product data (.knxprod) in the project. Devices found are then adopted without parameters."),
      groups: running ? [] : groupsOf(devices, { editable: isObject(options) && options.editable === true, busConnected }),
      notFound: running ? [] : notFound,
    };
  }

  function adoptResult(answer) {
    if (!isObject(answer) || answer.ok !== true || !isObject(answer.data)) return { ok: false, text: isObject(answer) ? failureText(answer) : t("The adoption failed."), href: "" };
    const messages = list(answer.data.messages).map(text).filter(Boolean);
    const id = isObject(answer.data.device) ? text(answer.data.device.id) : "";
    return { ok: true, text: messages.length ? messages.join("; ") : t("Device adopted."), href: id ? `#parameters/${encodeURIComponent(id)}` : "" };
  }

  const discovery = { POLL_MS, lineProblem, startBody, failureText, snapshotModel, adoptResult };
  if (typeof module === "object" && module.exports) module.exports = discovery;
  else globalThis.Discovery = discovery;
}
