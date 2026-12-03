// Inventory of web/static: no file lies there unused, and every view is reachable. Plain `node --test`, no DOM.
import "./german.mjs"; // the texts run in German with the real catalog
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const STATIC = fileURLToPath(new URL("../../src/knxplain/web/static/", import.meta.url));
const Nav = require(`${STATIC}nav.js`);
const files = readdirSync(STATIC).filter((name) => !name.startsWith("."));
const read = (name) => readFileSync(`${STATIC}${name}`, "utf8");

// Files that no HTML page loads, each with the reason it is there.
const NOT_IN_HTML = {
  "api-contract.json": "api.js fetches it at run time (CONTRACT_URL)",
  "index.html": "the page itself",
  "landing.html": "the page itself (project list of the launcher)",
  "virtual.html": "the virtual device page, served by web/virtual.py",
  "virtual.js": "loaded by virtual.html, served by web/virtual.py",
  "fonts": "Open Sans (SIL OFL), loaded by the @font-face rules of style.css",
};

const loadedBy = (html) => new Set([...html.matchAll(/(?:src|href)="\/([^"?#]+)/g)].map((match) => match[1]));

test("every static file is loaded by index.html or landing.html", () => {
  const loaded = new Set([...loadedBy(read("index.html")), ...loadedBy(read("landing.html"))]);
  const unused = files.filter((name) => !loaded.has(name) && !(name in NOT_IN_HTML));
  assert.deepEqual(unused, []);
  const generated = new Set(["projects", "i18n.js"]); // the launcher builds them: the project list and the language with its catalog
  const missing = [...loaded].filter((name) => !files.includes(name) && !generated.has(name));
  assert.deepEqual(missing, []);
});

const registered = () => files.filter((name) => name.endsWith("-view.js"))
  .flatMap((name) => [...read(name).matchAll(/Views\.register\("([^"]+)"/g)].map((match) => match[1]));

test("every registered view is in the navigation or a subroute", () => {
  const reachable = new Set([...Nav.NAV_GROUPS.flatMap((group) => group.views.map((view) => view.name)), ...Nav.SUBROUTES]);
  const views = registered();
  assert.deepEqual(views.filter((name) => !reachable.has(name)), []);
  assert.equal(new Set(views).size, views.length, "a view is registered twice");
});

test("every navigation view is registered", () => {
  const views = new Set(registered());
  const named = [...Nav.NAV_GROUPS.flatMap((group) => group.views.map((view) => view.name)), ...Nav.SUBROUTES];
  assert.deepEqual(named.filter((name) => !views.has(name)), []);
});
