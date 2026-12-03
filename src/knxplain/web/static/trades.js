"use strict";

// Pure part of the Gewerke view of KNXplain (#trades): the functional main groups (Beleuchtung, Beschattung, Heizung und Klima …) with their
// entries (name and data point type). The model of the answer of function-groups.list, the form of one Gewerk, the checks before a save and
// the request bodies of create, update and delete. No DOM, no server call. Every function never throws and the file also loads in Node
// (`require`). The DOM part is trades-view.js. The server stays the judge (known data point type, unique number); here only what is obviously
// wrong is caught before the call. A Gewerk is a definition: it creates no group address and changes no link or function.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t, tPlural, language } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const MAIN_MAX = 31; // FunctionGroup.main_group: 0 to 31
  const NAME_MAX = 120;
  const DPT_FORMAT = /^\d{1,5}\.\d{1,5}$/;

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const textOr = (value, fallback) => (isText(value) ? value.trim() : fallback);
  const list = (value) => (Array.isArray(value) ? value : []);
  const oneLine = (value) => (typeof value === "string" ? value.split(/\s+/).filter(Boolean).join(" ") : "");
  const plural = (count, one, many) => `${count} ${count === 1 ? one : many}`;

  function groupView(group) {
    const entries = list(group.entries).filter((entry) => isObject(entry) && isText(entry.name)).map((entry) => ({ id: textOr(entry.id, ""), name: entry.name.trim(), dpt: textOr(entry.dpt, "") }));
    return { id: group.id, name: textOr(group.name, t("Unnamed trade")), mainGroup: group.main_group, fingerprint: textOr(group.fingerprint, ""), entries };
  }

  // View model of the answer of function-groups.list. state: "ready" | "empty" | "error". Never throws.
  function groupsModel(payload) {
    if (!Array.isArray(payload)) return { state: "error", message: t("The trades could not be read."), groups: [], summary: "" };
    const groups = payload.filter((group) => isObject(group) && isText(group.id) && Number.isInteger(group.main_group)).map(groupView).sort((a, b) => a.mainGroup - b.mainGroup);
    const entries = groups.reduce((sum, group) => sum + group.entries.length, 0);
    const tradeText = tPlural("{count} trade", "{count} trades", groups.length);
    const entryText = tPlural("{count} entry", "{count} entries", entries);
    return { state: groups.length ? "ready" : "empty", message: groups.length ? "" : t("No trade created yet."), groups, summary: t("{trades} and {entries}", { trades: tradeText, entries: entryText }) };
  }

  // The smallest number from 0 to 31 that no Gewerk uses yet, or "" when all are taken.
  function nextNumber(groups) {
    const used = new Set(list(groups).map((group) => group.mainGroup));
    for (let number = 0; number <= MAIN_MAX; number += 1) if (!used.has(number)) return String(number);
    return "";
  }

  const formOf = (group) => ({ name: group.name, mainGroup: String(group.mainGroup), entries: group.entries.map((entry) => ({ id: entry.id, name: entry.name, dpt: entry.dpt })) });
  const emptyForm = (groups) => ({ name: "", mainGroup: nextNumber(groups), entries: [] });

  const cleanEntry = (entry) => ({ id: textOr(entry && entry.id, ""), name: oneLine(entry && entry.name), dpt: textOr(entry && entry.dpt, "") });

  // Why the form cannot be saved yet, or "". `current` is the group being edited (null: a new one).
  function problem(form, groups, current) {
    const name = oneLine(form && form.name);
    if (!name) return t("Please enter a name for the trade.");
    if (name.length > NAME_MAX) return t("The name may be at most {max} characters long.", { max: NAME_MAX });
    const number = Number(form.mainGroup);
    if (!isText(form.mainGroup) || !Number.isInteger(number) || number < 0 || number > MAIN_MAX) return t("The number must be an integer from 0 to {max}.", { max: MAIN_MAX });
    const clash = list(groups).find((group) => group.mainGroup === number && (!current || group.id !== current.id));
    if (clash) return t("The number {number} already belongs to \"{name}\".", { number, name: clash.name });
    const entries = list(form.entries).map(cleanEntry);
    const bad = entries.findIndex((entry) => !entry.name);
    if (bad >= 0) return t("Entry {count}: Please enter a name.", { count: bad + 1 });
    const wrong = entries.findIndex((entry) => !DPT_FORMAT.test(entry.dpt));
    if (wrong >= 0) return t("Entry {count} (\"{name}\"): Please enter a data point type like 1.001.", { count: wrong + 1, name: entries[wrong].name });
    return "";
  }

  // The body of create (and, with `expected`, of update): an entry without an id is new.
  function requestBody(form) {
    return { name: oneLine(form.name), main_group: Number(form.mainGroup), entries: list(form.entries).map(cleanEntry).map(({ id, name, dpt }) => (id ? { id, name, dpt } : { name, dpt })) };
  }

  const updateBody = (form, group) => ({ ...requestBody(form), expected: group.fingerprint });
  const deleteBody = (group) => ({ expected: group.fingerprint });

  // Whether the form differs from the saved group (name, number or entries).
  function changed(form, group) {
    return JSON.stringify(requestBody(form)) !== JSON.stringify(requestBody(formOf(group)));
  }

  // What removing says before it happens: only the definition goes.
  const removalText = (group) => {
    const entryCount = tPlural("{count} entry", "{count} entries", group.entries.length);
    return t("The trade \"{name}\" with {entries} will be removed immediately. Existing group addresses, links and functions remain.", { name: group.name, entries: entryCount });
  };

  // The data point types for the choice: [{id, label}] from the answer of datapoint-types.list. The label is the German label_de in
  // German ("1.001 · Schalten") and the name of the standard in English ("1.001 · DPT_Switch"). Never throws.
  function dptChoices(payload) {
    const name = (entry) => (language() === "de" ? textOr(entry.label_de, textOr(entry.name, "")) : textOr(entry.name, textOr(entry.label_de, "")));
    return list(isObject(payload) ? payload.entries : []).filter((entry) => isObject(entry) && isText(entry.id)).map((entry) => ({ id: entry.id, label: `${entry.id} · ${name(entry)}` }));
  }

  function failureText(result) {
    const message = isObject(result) && isObject(result.error) ? textOr(result.error.message, "") : "";
    if (message) return message;
    return isObject(result) && result.status === 409 ? t("The trade has been changed in the meantime. Please reload.") : t("The request failed.");
  }

  const trades = { groupsModel, nextNumber, formOf, emptyForm, problem, requestBody, updateBody, deleteBody, changed, removalText, dptChoices, failureText, MAIN_MAX, NAME_MAX };
  if (typeof module === "object" && module.exports) module.exports = trades;
  else globalThis.Trades = trades;
}
