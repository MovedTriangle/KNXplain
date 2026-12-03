// Tests of web/static/translate.js: t, tPlural and locale read globalThis.KNXPLAIN_I18N (served as /i18n.js). Plain `node --test`.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { afterEach, test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const T = require(fileURLToPath(new URL("../../src/knxplain/web/static/translate.js", import.meta.url)));
const Kit = require(fileURLToPath(new URL("../../src/knxplain/web/static/kit.js", import.meta.url)));

const GERMAN = { language: "de", locale: "de-DE", catalog: { Save: "Speichern", "Saved: {names}.": "Gespeichert: {names}.",
  "{count} device": "{count} Gerät", "{count} devices": "{count} Geräte" } };

afterEach(() => { delete globalThis.KNXPLAIN_I18N; });

test("without /i18n.js the text stays English and placeholders are filled", () => {
  assert.equal(T.t("Save"), "Save");
  assert.equal(T.t("Open {name}", { name: "Haus" }), "Open Haus");
  assert.equal(T.tPlural("{count} device", "{count} devices", 2), "2 devices");
  assert.equal(T.locale(), "en-US");
});

test("with German the catalog translates, a missing entry stays English", () => {
  globalThis.KNXPLAIN_I18N = GERMAN;
  assert.equal(T.t("Save"), "Speichern");
  assert.equal(T.t("Saved: {names}.", { names: "A" }), "Gespeichert: A.");
  assert.equal(T.t("Not yet"), "Not yet");
  assert.equal(T.tPlural("{count} device", "{count} devices", 1), "1 Gerät");
  assert.equal(T.tPlural("{count} device", "{count} devices", 0), "0 Geräte");
  assert.equal(T.locale(), "de-DE");
});

test("odd values never throw and an unknown placeholder stays as it is", () => {
  globalThis.KNXPLAIN_I18N = { language: 5, catalog: null };
  assert.equal(T.t("Save"), "Save");
  assert.equal(T.t("Hello {who}"), "Hello {who}");
  assert.equal(T.t(null), "");
  assert.equal(T.locale(), "en-US");
});

test("the fixed texts of a page are translated where data-i18n marks them", () => {
  globalThis.KNXPLAIN_I18N = { language: "de", locale: "de-DE", catalog: { "Skip to content": "Zum Inhalt springen", Search: "Suche" } };
  const text = { textContent: "  Skip to content " };
  const field = { value: { placeholder: "Search" }, getAttribute(name) { return this.value[name]; }, setAttribute(name, v) { this.value[name] = v; } };
  const page = { querySelectorAll: (selector) => (selector === "[data-i18n]" ? [text] : selector === "[data-i18n-placeholder]" ? [field] : []) };
  T.applyToPage(page);
  assert.equal(text.textContent, "Zum Inhalt springen");
  assert.equal(field.value.placeholder, "Suche");
  T.applyToPage(null);
});

test("the kit offers the same functions", () => {
  globalThis.KNXPLAIN_I18N = GERMAN;
  assert.equal(Kit.t("Save"), "Speichern");
  assert.equal(Kit.tPlural("{count} device", "{count} devices", 3), "3 Geräte");
  assert.equal(Kit.locale(), "de-DE");
});
