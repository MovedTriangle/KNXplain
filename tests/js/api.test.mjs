// Tests of web/static/api.js: shape validation (shared vectors with Python), send guard, tolerant reading,
// error normalisation and the version check. Plain `node --test`, no DOM and no packages: fetch is faked.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { inEnglish } from "./german.mjs";

const require = createRequire(import.meta.url);
const STATIC = new URL("../../src/knxplain/web/static/", import.meta.url);
const Api = require(fileURLToPath(new URL("api.js", STATIC)));
const contract = JSON.parse(readFileSync(new URL("api-contract.json", STATIC), "utf8"));
const vectors = JSON.parse(readFileSync(new URL("validate-vectors.json", import.meta.url), "utf8"));

test("in English the errors speak the texts of the code", () => {
  inEnglish(() => {
    assert.deepEqual(Api.validateShape({ object: { id: "string" } }, {}), ["$.id is missing"]);
    assert.equal(Api.normalizeError(0, null, "").message, "Connection to the server interrupted");
    assert.equal(Api.normalizeError(418, {}, "").message, "The request failed (HTTP 418).");
  });
});

function reply(status, body, { headers = {}, text } = {}) {
  const raw = text ?? (body === undefined ? "" : JSON.stringify(body));
  const lower = Object.fromEntries(Object.entries(headers).map(([key, value]) => [key.toLowerCase(), value]));
  return { ok: status >= 200 && status < 300, status, headers: { get: (name) => lower[name.toLowerCase()] ?? null }, text: async () => raw };
}

function fakeFetch(answer) {
  const calls = [];
  const fn = async (url, init) => {
    calls.push({ url, init });
    return typeof answer === "function" ? answer(url, init) : answer;
  };
  fn.calls = calls;
  return fn;
}

const client = (fetch, extra = {}) => Api.create({ contract, fetch, ...extra });
const EXECUTE = { review_token: "x", approval_digest: "y", confirmed: true };

for (const vector of vectors) {
  test(`vector: ${vector.name}`, () => {
    assert.deepEqual(Api.validateShape(vector.shape, vector.value, vector.path), vector.errors);
  });
}

test("an execute request without approval_digest is not sent", async () => {
  const fetch = fakeFetch(reply(202, {}));
  const result = await client(fetch).request("programming.execute", { params: { address: "d1" }, body: { review_token: "x", confirmed: true } });
  assert.equal(result.ok, false);
  assert.match(result.error.message, /Anfrage unvollständig: .*approval_digest/);
  assert.equal(fetch.calls.length, 0);
});

test("a batch execute request needs its token, digest and confirmation", async () => {
  const fetch = fakeFetch(reply(202, {}));
  const result = await client(fetch).request("programming.batch.execute", { body: { batch_token: "t", confirmed: true } });
  assert.equal(result.ok, false);
  assert.match(result.error.message, /batch_digest/);
  assert.equal(fetch.calls.length, 0);
});

test("a batch execute request is refused unless confirmed is exactly true, and the server is never called", async () => {
  const fetch = fakeFetch(reply(202, {}));
  for (const confirmed of [false, undefined, "yes"]) {
    const result = await client(fetch).request("programming.batch.execute", { body: { batch_token: "t", batch_digest: "d", confirmed } });
    assert.equal(result.ok, false);
  }
  assert.equal(fetch.calls.length, 0);
});

test("a complete execute request is sent as JSON to the filled path", async () => {
  const fetch = fakeFetch(reply(202, { job_id: "j1", status: "queued" }));
  const result = await client(fetch).request("programming.execute", { params: { address: "d1" }, body: EXECUTE });
  assert.equal(result.ok, true);
  assert.equal(result.status, 202);
  assert.equal(result.data.job_id, "j1");
  assert.equal(fetch.calls.length, 1);
  assert.equal(fetch.calls[0].url, "/api/devices/d1/programming/execute");
  assert.equal(fetch.calls[0].init.method, "POST");
  assert.deepEqual(JSON.parse(fetch.calls[0].init.body), EXECUTE);
  assert.equal(fetch.calls[0].init.headers["Content-Type"], "application/json");
});

test("a valid 200 answer is ok", async () => {
  const result = await client(fakeFetch(reply(200, { gateway: null, available: false, connected: false }))).request("status");
  assert.deepEqual([result.ok, result.status, result.error, result.contractIssues], [true, 200, null, []]);
  assert.deepEqual(result.data, { gateway: null, available: false, connected: false });
});

test("a 200 answer without a required field fails with a readable message", async () => {
  const result = await client(fakeFetch(reply(200, { gateway: null, available: false }))).request("status");
  assert.equal(result.ok, false);
  assert.equal(result.error.message, "Antwortformat von /api/status hat sich geändert: connected fehlt");
  assert.deepEqual(result.contractIssues, ["$.connected fehlt"]);
});

test("extra fields and missing optional fields are no error", async () => {
  const result = await client(fakeFetch(reply(200, { available: true, connected: true, brandNew: [1, 2] }))).request("status");
  assert.equal(result.ok, true);
  assert.equal(result.data.brandNew.length, 2);
});

test("an answer that is not JSON although JSON is expected fails readably", async () => {
  const result = await client(fakeFetch(reply(200, undefined, { text: "<html>proxy</html>" }))).request("status");
  assert.equal(result.ok, false);
  assert.match(result.error.message, /^Antwortformat von \/api\/status hat sich geändert: /);
});

test("409 with a text keeps the text of the server", async () => {
  const result = await client(fakeFetch(reply(409, { detail: "Der Projektstand hat sich geändert. Bitte eine neue Vorschau erstellen." }))).request("status");
  assert.deepEqual([result.ok, result.status, result.error.message], [false, 409, "Der Projektstand hat sich geändert. Bitte eine neue Vorschau erstellen."]);
});

test("409 without a text says that the state changed", async () => {
  const result = await client(fakeFetch(reply(409, {}))).request("status");
  assert.equal(result.error.message, "Der Projektstand hat sich geändert, bitte neu laden.");
});

test("422 with a list names the fields", async () => {
  const detail = [{ type: "missing", loc: ["body", "name"], msg: "Field required", input: {} }, { loc: ["body", "entries", 0, "kind"], msg: "Input should be 'connection'" }];
  const result = await client(fakeFetch(reply(422, { detail }))).request("projects.create", { body: { name: "x" } });
  assert.equal(result.ok, false);
  assert.equal(result.error.message, "Feld name: Field required; Feld entries.0.kind: Input should be 'connection'");
  assert.deepEqual(result.error.fields, ["name", "entries.0.kind"]);
  assert.ok(!result.error.message.includes("[object Object]"));
});

test("422 with a preview plan (ok false and errors) shows the errors", async () => {
  const detail = { ok: false, errors: ["Name fehlt.", { message: "Adresse belegt." }] };
  const result = await client(fakeFetch(reply(422, { detail }))).request("status");
  assert.equal(result.error.message, "Name fehlt.; Adresse belegt.");
});

test("a 502 with an HTML body does not leak the HTML", async () => {
  const result = await client(fakeFetch(reply(502, undefined, { text: "<html><body>Bad Gateway</body></html>" }))).request("status");
  assert.deepEqual([result.ok, result.status, result.error.message], [false, 502, "Server nicht erreichbar oder Fehler (HTTP 502)"]);
});

test("a network failure becomes a message and no exception", async () => {
  const fetch = async () => { throw new TypeError("Failed to fetch"); };
  const result = await client(fetch).request("status");
  assert.deepEqual([result.ok, result.status, result.error.message], [false, 0, "Verbindung zum Server unterbrochen"]);
});

test("a body that cannot be read does not throw", async () => {
  const broken = { ok: true, status: 200, headers: { get: () => null }, text: async () => { throw new Error("aborted"); } };
  const result = await client(fakeFetch(broken)).request("status");
  assert.equal(result.ok, false);
});

test("an unknown endpoint name is a failed result and sends nothing", async () => {
  const fetch = fakeFetch(reply(200, {}));
  const result = await client(fetch).request("does.not.exist");
  assert.equal(result.ok, false);
  assert.match(result.error.message, /does\.not\.exist/);
  assert.equal(fetch.calls.length, 0);
});

test("path parameters are encoded and a missing one is reported", async () => {
  const fetch = fakeFetch(reply(200, { active: "a b" }));
  await client(fetch).request("projects.open", { params: { slug: "a b/c" } });
  assert.equal(fetch.calls[0].url, "/api/projects/a%20b%2Fc/open");
  const missing = await client(fetch).request("projects.open");
  assert.match(missing.error.message, /^Anfrage unvollständig: .*slug/);
  assert.equal(fetch.calls.length, 1);
});

test("a 204 answer has no data and is ok", async () => {
  const fetch = fakeFetch(reply(204, undefined, { text: "" }));
  const result = await client(fetch).request("draft.remove", { params: { plan_id: "p1" } });
  assert.deepEqual([result.ok, result.status, result.data, result.error], [true, 204, null, null]);
  assert.equal(fetch.calls[0].init.method, "DELETE");
  assert.equal(fetch.calls[0].init.body, undefined);
});

test("other params become a query string", async () => {
  const small = { version: 1, endpoints: { "x.list": { app: "project", method: "GET", path: "/api/x", status: 200, response: "array" } } };
  const fetch = fakeFetch(reply(200, []));
  await Api.create({ contract: small, fetch }).request("x.list", { params: { page: 2, q: "a b", skip: null } });
  assert.equal(fetch.calls[0].url, "/api/x?page=2&q=a+b");
});

test("a list param becomes a repeated query parameter, an empty list leaves it out", async () => {
  const small = { version: 1, endpoints: { "x.list": { app: "project", method: "GET", path: "/api/x", status: 200, response: "array" } } };
  const fetch = fakeFetch(reply(200, []));
  const api = Api.create({ contract: small, fetch });
  await api.request("x.list", { params: { group: ["Kanal A", "Zeiten & mehr"], q: "x" } });
  await api.request("x.list", { params: { group: [], q: "x" } });
  assert.equal(fetch.calls[0].url, "/api/x?group=Kanal+A&group=Zeiten+%26+mehr&q=x");
  assert.equal(fetch.calls[1].url, "/api/x?q=x");
});

test("checkVersion compares the header with the contract version", () => {
  assert.deepEqual(Api.checkVersion("2", 1), { state: "mismatch" });
  assert.deepEqual(Api.checkVersion("1", 1), { state: "ok" });
  assert.deepEqual(Api.checkVersion(null, 1), { state: "unknown" });
  assert.deepEqual(Api.checkVersion(undefined, 1), { state: "unknown" });
  assert.deepEqual(Api.checkVersion("", 1), { state: "unknown" });
});

test("a different server version fails the request and reports the mismatch", async () => {
  const seen = [];
  const fetch = fakeFetch(reply(200, { available: true, connected: true }, { headers: { "X-Knxplain-Api": "2" } }));
  const result = await client(fetch, { onVersionMismatch: (value) => seen.push(value) }).request("status");
  assert.equal(result.ok, false);
  assert.equal(result.error.message, "Oberfläche und Server passen nicht zusammen. Seite neu laden.");
  assert.deepEqual(seen, ["2"]);
});

test("the matching version and a missing header work as before", async () => {
  const seen = [];
  const matching = await client(fakeFetch(reply(200, { available: true, connected: true }, { headers: { "x-knxplain-api": String(contract.version) } })), { onVersionMismatch: (value) => seen.push(value) }).request("status");
  const without = await client(fakeFetch(reply(200, { available: true, connected: true })), { onVersionMismatch: (value) => seen.push(value) }).request("status");
  assert.deepEqual([matching.ok, without.ok, seen], [true, true, []]);
});

test("normalizeError covers text, list, plan, non-JSON and network", () => {
  assert.deepEqual(Api.normalizeError(404, { detail: "Not Found" }, ""), { message: "Die angeforderte Ressource gibt es nicht (HTTP 404).", fields: [] });
  assert.deepEqual(Api.normalizeError(400, { detail: "Kaputt." }, ""), { message: "Kaputt.", fields: [] });
  assert.deepEqual(Api.normalizeError(422, { detail: [{ loc: ["query", "page"], msg: "zu klein" }] }, ""), { message: "Feld page: zu klein", fields: ["page"] });
  assert.deepEqual(Api.normalizeError(422, { detail: { ok: false, errors: ["a", "b"] } }, ""), { message: "a; b", fields: [] });
  assert.deepEqual(Api.normalizeError(422, { detail: { errors: ["zu viele"], code: "too_many_functions" } }, ""),
    { message: "zu viele", fields: [], code: "too_many_functions" });
  assert.deepEqual(Api.normalizeError(500, null, "<html>"), { message: "Server nicht erreichbar oder Fehler (HTTP 500)", fields: [] });
  assert.deepEqual(Api.normalizeError(0, null, ""), { message: "Verbindung zum Server unterbrochen", fields: [] });
  assert.deepEqual(Api.normalizeError(418, { detail: { odd: 1 } }, ""), { message: "Die Anfrage ist fehlgeschlagen (HTTP 418).", fields: [] });
  assert.deepEqual(Api.normalizeError(422, { detail: [] }, ""), { message: "Die Anfrage ist fehlgeschlagen (HTTP 422).", fields: [] });
});

test("normalizeError keeps a German server text of a 404, a 422 and a 5xx, only the stock 404 text is replaced", () => {
  assert.equal(Api.normalizeError(404, { detail: "Diese Funktion gibt es nicht." }, "").message, "Diese Funktion gibt es nicht.");
  assert.equal(Api.normalizeError(422, { detail: "Die Tiefe muss 1 oder 2 sein." }, "").message, "Die Tiefe muss 1 oder 2 sein.");
  assert.equal(Api.normalizeError(502, { detail: "Keine sichere Sendebestätigung." }, "").message, "Keine sichere Sendebestätigung.");
});

test("normalizeError says the project changed for a 409 without a usable detail", () => {
  for (const body of [{}, { detail: "" }, { detail: { ok: false } }]) {
    assert.equal(Api.normalizeError(409, body, "").message, "Der Projektstand hat sich geändert, bitte neu laden.", JSON.stringify(body));
  }
});

test("normalizeError reads the lines of a connection commit refusal from detail.entries[].errors", () => {
  const detail = { ok: false, preview_token: "c".repeat(64), entries: [{ kind: "connection", ok: false, errors: ["Bereits verbunden über 1/1/1 „Küche-Licht“."], warnings: [] }] };
  assert.equal(Api.normalizeError(422, { detail }, "").message, "Bereits verbunden über 1/1/1 „Küche-Licht“.");
});

test("a 422 dict without any usable line never prints an object", () => {
  for (const detail of [{}, { ok: false }, { ok: false, entries: [{}, null, { errors: [] }] }, { errors: [] }]) {
    const error = Api.normalizeError(422, { detail }, "");
    assert.equal(error.message, "Die Anfrage ist fehlgeschlagen (HTTP 422).", JSON.stringify(detail));
  }
});

test("the default client loads the contract once and uses the global fetch", async () => {
  const original = globalThis.fetch;
  const urls = [];
  globalThis.fetch = async (url) => {
    urls.push(url);
    return url === "/api-contract.json" ? reply(200, contract) : reply(200, { gateway: null, available: false, connected: false });
  };
  try {
    const first = await Api.request("status");
    const second = await Api.request("status");
    assert.deepEqual([first.ok, second.ok], [true, true]);
    assert.deepEqual(urls, ["/api-contract.json", "/api/status", "/api/status"]);
  } finally {
    globalThis.fetch = original;
  }
});

test("the contract is fetched with cache no-cache so an upgraded server is noticed", async () => {
  const original = globalThis.fetch;
  const seen = [];
  globalThis.fetch = async (url, init) => {
    seen.push({ url, init });
    return url === "/api-contract.json" ? reply(200, contract) : reply(200, { available: true, connected: true });
  };
  try {
    assert.equal((await Api.create({}).request("status")).ok, true);
    const loads = seen.filter((call) => call.url === "/api-contract.json");
    assert.equal(loads.length, 1);
    assert.equal(loads[0].init.cache, "no-cache");
  } finally {
    globalThis.fetch = original;
  }
});

test("a contract that cannot be loaded gives a failed result and is retried later", async () => {
  const original = globalThis.fetch;
  let broken = true;
  globalThis.fetch = async (url) => (url === "/api-contract.json"
    ? (broken ? reply(500, undefined, { text: "oops" }) : reply(200, contract))
    : reply(200, { available: true, connected: true }));
  try {
    const api = Api.create({});
    const failed = await api.request("status");
    assert.equal(failed.ok, false);
    assert.match(failed.error.message, /Vertrag/);
    broken = false;
    assert.equal((await api.request("status")).ok, true);
  } finally {
    globalThis.fetch = original;
  }
});

