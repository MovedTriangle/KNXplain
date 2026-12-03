"use strict";

// Pure part of the device list (#devices, Räume → Geräte): one row per device of devices.list with links to its parameters and its room,
// the product, and the age of its stored reading as text (never only a colour). Sorted by address, numbers as numbers; a text filter looks in
// name, address, product and room. No DOM, no server call, never throws; the file also loads in Node (`require`). The DOM part is
// devices-view.js. The list only reads.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  // Keyed by the reading states of the server; the keys are ids, not texts.
  const readingTexts = () => ({ fresh: t("current"), stale: t("older than 24 hours"), missing: t("missing"), invalid: t("unusable") });
  const NO_ROOM_HREF = "#rooms/ohne-raum"; // i18n-ok: route id of the room view
  const broken = () => t("The devices could not be read.");

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value.trim() : "");

  function row(device) {
    const id = text(device.id);
    const location = Array.isArray(device.location) ? device.location.map(text).filter(Boolean) : [];
    const spaceId = text(device.space_id);
    return { id, name: text(device.name) || t("Device without a name"), href: `#parameters/${encodeURIComponent(id)}`, address: text(device.address),
      product: text(device.hardware) || t("no product data"), room: location.length ? location.join(" › ") : t("No room"),
      roomHref: spaceId ? `#rooms/${encodeURIComponent(spaceId)}` : NO_ROOM_HREF,
      readingText: readingTexts()[device.reading] || t("unknown"), reading: text(device.reading) };
  }

  // "1.1.10" after "1.1.2": the parts as numbers. A device without address comes last.
  function byAddress(a, b) {
    if (!a.address || !b.address) return (a.address ? 0 : 1) - (b.address ? 0 : 1);
    const left = a.address.split(".").map(Number);
    const right = b.address.split(".").map(Number);
    for (let index = 0; index < Math.max(left.length, right.length); index += 1) {
      const diff = (left[index] || 0) - (right[index] || 0);
      if (diff) return diff;
    }
    return 0;
  }

  // View model of devices.list. state: "ready" | "empty" | "error".
  function deviceListModel(answer) {
    if (!isObject(answer) || answer.ok !== true || !Array.isArray(answer.data)) {
      const message = isObject(answer) && isObject(answer.error) ? text(answer.error.message) : "";
      return { state: "error", rows: [], message: message || broken() };
    }
    const rows = answer.data.filter((device) => isObject(device) && text(device.id)).map(row).sort(byAddress);
    return { state: rows.length ? "ready" : "empty", rows, message: "" };
  }

  function filterRows(rows, query) {
    const wanted = text(query).toLowerCase();
    if (!wanted) return rows;
    return rows.filter((item) => [item.name, item.address, item.product, item.room].some((value) => value.toLowerCase().includes(wanted)));
  }

  const devices = { deviceListModel, filterRows, readingTexts };
  if (typeof module === "object" && module.exports) module.exports = devices;
  else globalThis.DeviceList = devices;
}
