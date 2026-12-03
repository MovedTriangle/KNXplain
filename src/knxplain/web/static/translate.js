"use strict";

// Translation of the interface of KNXplain. The code holds English texts; /i18n.js (served by the server, loaded first) sets
// globalThis.KNXPLAIN_I18N = {language, locale, catalog} with the German catalog (English text -> German text). A text without an
// entry stays English, so the page works without /i18n.js too. Placeholders are named: the text holds {names}, the call passes
// { names } as values.
// Pure: no DOM, never throws, loads in Node (`require`). Kit offers the same functions.
{
  const DEFAULT_LOCALE = "en-US";
  const PLACEHOLDER = /\{(\w+)\}/g;

  const settings = () => {
    const found = globalThis.KNXPLAIN_I18N;
    return found !== null && typeof found === "object" ? found : {};
  };

  function fill(text, values) {
    if (values === null || typeof values !== "object") return text;
    return text.replace(PLACEHOLDER, (whole, name) => (Object.prototype.hasOwnProperty.call(values, name) ? String(values[name]) : whole));
  }

  // `text` in the language of KNXplain, with the named placeholders of `values` filled in.
  function t(text, values) {
    if (typeof text !== "string") return "";
    const catalog = settings().catalog;
    const found = catalog !== null && typeof catalog === "object" && typeof catalog[text] === "string" ? catalog[text] : text;
    return fill(found, values);
  }

  // The form for one or for many by `count`; {count} is filled in too. The same rule holds for English and German.
  const tPlural = (one, many, count, values) => t(count === 1 ? one : many, { ...(values || {}), count });

  // The locale for dates and numbers: "de-DE" or "en-US".
  const locale = () => (typeof settings().locale === "string" ? settings().locale : DEFAULT_LOCALE);

  // The language of KNXplain: "de" or "en" (also without /i18n.js). For data that carries its own German field, such as label_de.
  const language = () => (settings().language === "de" ? "de" : "en");

  // The fixed texts of an HTML page: an element with data-i18n gets its English text translated, an attribute named in
  // data-i18n-<attribute> (aria-label, title, placeholder, alt) too. `root` needs only querySelectorAll (a document or a fake).
  const ATTRIBUTES = ["aria-label", "title", "placeholder", "alt"];
  function applyToPage(root) {
    if (!root || typeof root.querySelectorAll !== "function") return;
    for (const node of root.querySelectorAll("[data-i18n]")) node.textContent = t(String(node.textContent).trim());
    for (const name of ATTRIBUTES) {
      for (const node of root.querySelectorAll(`[data-i18n-${name}]`)) node.setAttribute(name, t(node.getAttribute(name) || ""));
    }
  }

  const translate = { t, tPlural, locale, language, applyToPage };
  if (typeof module === "object" && module.exports) module.exports = translate;
  else globalThis.Translate = translate;
}
