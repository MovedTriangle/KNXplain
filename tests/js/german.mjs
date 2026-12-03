// Test helper of the bilingual interface: the code holds English, German comes from src/knxplain/i18n/de.json (as /i18n.js serves
// it). Importing this module switches the tests of a file to German with the real catalog, so their German expectations check the
// catalog too. inEnglish(fn) runs fn without a catalog, as a page without /i18n.js.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const CATALOG = fileURLToPath(new URL("../../src/knxplain/i18n/de.json", import.meta.url));
export const GERMAN = { language: "de", locale: "de-DE", catalog: JSON.parse(readFileSync(CATALOG, "utf8")) };

globalThis.KNXPLAIN_I18N = GERMAN;

export function inEnglish(fn) {
  delete globalThis.KNXPLAIN_I18N;
  try {
    return fn();
  } finally {
    globalThis.KNXPLAIN_I18N = GERMAN;
  }
}
