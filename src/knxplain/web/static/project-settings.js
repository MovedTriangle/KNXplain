"use strict";

// Pure part of the project settings view of KNXplain (#project): the form model of the answer of project.details.get, the request body of
// project.details.put, the check of the input and the list of the changes. No DOM, no server call. Every function never throws and the
// file also loads in Node (`require`). The DOM part is project-settings-view.js. The server stays the judge of the input (it also checks the
// gateway name); here only what is obviously wrong is caught before the call. Texts are English and go through t() (translate.js).
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const NAME_MAX = 120; // editing.MAX_NAME_LENGTH
  const FIELD_MAX = 120; // details.MAX_TEXT_LENGTH
  const ADDRESS_KEYS = ["street", "postal_code", "city", "country"];

  // The address fields with their labels, translated when asked (the language is known once /i18n.js ran).
  const addressFields = () => [["street", t("Street and number")], ["postal_code", t("Postal code")], ["city", t("City")], ["country", t("Country")]];
  // The groups of the page in their order: the id of the section and its heading, also the entry of the jump navigation.
  const sections = () => [["ps-sec-project", t("Project")], ["ps-sec-address", t("Address")], ["ps-sec-bus", t("Bus connection")],
    ["ps-sec-view", t("View")], ["ps-sec-products", t("Product data and manuals")], ["ps-sec-setup", t("Setup")]];

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value : "");
  const oneLine = (value) => text(value).split(/\s+/).filter(Boolean).join(" ");

  // View model of the answer of project.details.get. state: "ready" | "error". Never throws.
  function detailsModel(payload) {
    if (!isObject(payload) || typeof payload.name !== "string") return { state: "error", message: t("The project settings could not be read."), form: null };
    const address = isObject(payload.address) ? payload.address : {};
    const communication = isObject(payload.communication) ? payload.communication : null;
    const form = { name: payload.name, address: Object.fromEntries(ADDRESS_KEYS.map((key) => [key, text(address[key])])), host: communication ? text(communication.host) : "",
      advanced: payload.advanced_view === true };
    return { state: "ready", message: "", form, fixed: payload.gateway_fixed_by_environment === true, connected: payload.connected === true };
  }

  const clean = (form) => ({ name: oneLine(form && form.name), address: Object.fromEntries(ADDRESS_KEYS.map((key) => [key, oneLine(form && form.address && form.address[key])])), host: text(form && form.host).trim(),
    advanced: Boolean(form && form.advanced === true) });

  // Body of project.details.put: an empty gateway removes the bus connection (communication null).
  function requestBody(form) {
    const cleaned = clean(form);
    return { name: cleaned.name, address: cleaned.address, communication: cleaned.host ? { type: "ip", host: cleaned.host } : null, advanced_view: cleaned.advanced };
  }

  // Whether the gateway differs from what the server sent: saving then ends the old connection.
  const gatewayChanged = (form, original) => clean(form).host !== clean(original).host;

  // The changes against what the server sent, as lines in the language of the page; empty when nothing differs.
  function changes(form, original) {
    const now = clean(form);
    const before = clean(original);
    return [now.name !== before.name ? t("Project name") : "", ADDRESS_KEYS.some((key) => now.address[key] !== before.address[key]) ? t("Address") : "",
      now.host !== before.host ? (now.host ? t("Gateway") : t("Bus connection")) : "",
      now.advanced !== before.advanced ? t("Advanced view") : ""].filter(Boolean);
  }

  // Why the form cannot be saved yet, or "".
  function problem(form, original) {
    const now = clean(form);
    if (!now.name) return t("The project name must not be empty.");
    if (now.name.length > NAME_MAX) return t("The project name may be at most {max} characters long.", { max: NAME_MAX });
    if (ADDRESS_KEYS.some((key) => now.address[key].length > FIELD_MAX)) return t("An address field may be at most {max} characters long.", { max: FIELD_MAX });
    if (/\s/.test(now.host)) return t("The gateway must not contain spaces.");
    return changes(form, original).length ? "" : t("There is nothing to change.");
  }

  function failureText(result) {
    const message = isObject(result) && isObject(result.error) && typeof result.error.message === "string" ? result.error.message.trim() : "";
    return message || (isObject(result) && result.status === 409 ? t("The project is read-only or a job is running.") : t("The request failed."));
  }

  // The text after a save: what was changed, and whether the bus link now stands.
  function savedText(answer) {
    const messages = isObject(answer) && Array.isArray(answer.messages) ? answer.messages.filter((line) => typeof line === "string" && line.trim()) : [];
    return messages.length ? t("Saved: {messages}.", { messages: messages.join("; ") }) : t("Saved.");
  }

  const settings = { detailsModel, requestBody, changes, gatewayChanged, problem, failureText, savedText, addressFields, sections, NAME_MAX };
  if (typeof module === "object" && module.exports) module.exports = settings;
  else globalThis.ProjectSettings = settings;
}
