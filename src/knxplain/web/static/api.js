"use strict";

// Safety layer between the views and the server. Views call the API only through Api.request(name, {params, body}).
// `name` points to an entry of api-contract.json. The call never throws: it answers
// {ok, status, data, error: {status, message, fields} | null, contractIssues}.
//  - Before sending, the body is checked against the contract (`request`). A guarded call (execute, recover) without
//    its approval fields is not sent at all.
//  - After the answer, the data is checked against the contract (`response`). A missing required field is an error
//    with a readable text. Extra fields and missing optional fields are fine.
//  - Errors of every kind (text, FastAPI list, preview plan, HTML of a proxy, network) become one text in the language of the page.
//  - The header X-Knxplain-Api is compared with the contract version. A mismatch shows a banner.
// The file runs in the browser (global `Api`) and in Node (`require`), without DOM, for the tests.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.Api = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  const CONTRACT_URL = "/api-contract.json";
  const VERSION_HEADER = "X-Knxplain-Api";
  const LOCATION_PREFIXES = new Set(["body", "query", "path", "header", "cookie"]);
  // translate.js is loaded before; the texts are translated when used (Node: require, browser: globalThis.Translate).
  const translation = () => (typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate);
  const t = (text, values) => (translation() ? translation().t(text, values) : text);
  const mismatchText = () => t("Interface and server do not match. Reload the page.");
  const networkText = () => t("Connection to the server interrupted");
  const contractText = () => t("The API contract could not be loaded.");

  // --- shape validation (the same rules and texts as tests/web/test_api_contracts.py) ---

  function kindOf(value) {
    if (value === null || value === undefined) return "null";
    if (Array.isArray(value)) return "array";
    if (typeof value === "number") return Number.isFinite(value) ? "number" : "unknown";
    return ["string", "boolean", "object"].includes(typeof value) ? typeof value : "unknown";
  }

  const isOptional = (shape) => typeof shape === "string" && shape.endsWith("?");
  const wrongType = (path, expected, value) => [t("{path} has the wrong type (expected {expected}, got {actual})", { path, expected, actual: kindOf(value) })];
  const missingText = (path) => t("{path} is missing", { path });

  function validatePrimitive(shape, value, path) {
    const optional = shape.endsWith("?");
    const base = optional ? shape.slice(0, -1) : shape;
    if (value === null || value === undefined) {
      if (optional) return [];
      return base === "any" ? [missingText(path)] : wrongType(path, base, value);
    }
    return base === "any" || kindOf(value) === base ? [] : wrongType(path, base, value);
  }

  function validateObject(fields, value, path) {
    if (kindOf(value) !== "object") return wrongType(path, "object", value);
    const problems = [];
    for (const [name, field] of Object.entries(fields)) {
      if (!Object.prototype.hasOwnProperty.call(value, name)) {
        if (!isOptional(field)) problems.push(missingText(`${path}.${name}`));
        continue;
      }
      problems.push(...validateShape(field, value[name], `${path}.${name}`));
    }
    return problems;
  }

  function validateShape(shape, value, path = "$") {
    if (typeof shape === "string") return validatePrimitive(shape, value, path);
    if (shape && "array" in shape) {
      if (!Array.isArray(value)) return wrongType(path, "array", value);
      return value.flatMap((item, index) => validateShape(shape.array, item, `${path}[${index}]`));
    }
    if (shape && "object" in shape) return validateObject(shape.object, value, path);
    if (shape && "enum" in shape) {
      if (value === null || value === undefined || typeof value === "object") return wrongType(path, "enum", value);
      return shape.open || shape.enum.includes(value) ? [] : [t("{path} has the value {value}, which is not allowed", { path, value: JSON.stringify(value) })];
    }
    if (shape && "const" in shape) return value === shape.const ? [] : [t("{path} must be {value}", { path, value: JSON.stringify(shape.const) })];
    throw new TypeError(t("Unknown shape in the API contract."));
  }

  // "$.confirmed is missing" -> "confirmed is missing", "$[2].id is missing" -> "[2].id is missing", "$ …" -> "Content …"
  function describeIssue(issue) {
    const text = issue.replace(/^\$\.?/, "");
    return text.startsWith(" ") ? `${t("Content")}${text}` : text;
  }

  // --- errors ---

  function parseJson(text) {
    if (typeof text !== "string" || !text.trim()) return null;
    try { return JSON.parse(text); } catch { return null; }
  }

  function listItemText(item) {
    if (typeof item === "string") return { text: item, field: "" };
    if (!item || typeof item !== "object") return { text: "", field: "" };
    const message = [item.msg, item.message, item.text].find((candidate) => typeof candidate === "string" && candidate);
    const loc = Array.isArray(item.loc) ? item.loc.filter((part) => !LOCATION_PREFIXES.has(part)) : [];
    const field = loc.join(".");
    if (!message) return { text: "", field };
    return { text: field ? t("Field {field}: {message}", { field, message }) : message, field };
  }

  function listError(items) {
    const entries = items.map(listItemText).filter((entry) => entry.text);
    if (!entries.length) return null;
    return { message: entries.map((entry) => entry.text).join("; "), fields: entries.map((entry) => entry.field).filter(Boolean) };
  }

  function normalizeError(status, body, rawText) {
    if (status === 0) return { message: networkText(), fields: [] };
    const parsed = body ?? parseJson(rawText);
    const unreachable = { message: t("Server not reachable or error (HTTP {status})", { status }), fields: [] };
    if (kindOf(parsed) !== "object") return unreachable;
    const detail = parsed.detail;
    if (typeof detail === "string" && detail.trim()) {
      return { message: status === 404 && detail === "Not Found" ? t("The requested resource does not exist (HTTP 404).") : detail, fields: [] };
    }
    const list = Array.isArray(detail) ? detail : kindOf(detail) === "object" && Array.isArray(detail.errors) ? detail.errors : Array.isArray(parsed.errors) ? parsed.errors : null;
    // The connection commit refuses with the whole preview as detail: the lines sit in detail.entries[].errors.
    const entryLines = kindOf(detail) === "object" && Array.isArray(detail.entries) ? detail.entries.flatMap((entry) => (kindOf(entry) === "object" && Array.isArray(entry.errors) ? entry.errors : [])) : [];
    const found = (list && listError(list)) || listError(entryLines);
    // A refusal the interface must tell apart carries a code (room-templates: "too_many_functions"): never compare its text.
    const code = kindOf(detail) === "object" && typeof detail.code === "string" ? detail.code : "";
    if (found) return code ? { ...found, code } : found;
    if (status === 409) return { message: t("The project changed, please reload."), fields: [] };
    if (status >= 500) return unreachable;
    return { message: t("The request failed (HTTP {status}).", { status }), fields: [] };
  }

  function checkVersion(headerValue, contractVersion) {
    if (headerValue === null || headerValue === undefined || String(headerValue).trim() === "") return { state: "unknown" };
    return { state: String(headerValue).trim() === String(contractVersion) ? "ok" : "mismatch" };
  }

  // The banner is the only DOM access of this file. Without a document (tests) nothing happens.
  function showVersionBanner() {
    if (typeof document === "undefined" || document.getElementById("version-banner")) return;
    const banner = document.createElement("div");
    banner.id = "version-banner";
    banner.className = "version-banner";
    banner.setAttribute("role", "alert");
    const text = document.createElement("p");
    text.textContent = mismatchText();
    const reload = document.createElement("button");
    reload.type = "button";
    reload.className = "button";
    reload.textContent = t("Reload the page");
    reload.addEventListener("click", () => location.reload());
    banner.append(text, reload);
    document.body.prepend(banner);
  }

  // --- request ---

  function buildUrl(entry, params) {
    const rest = { ...params };
    const missing = [];
    const path = entry.path.replace(/\{(\w+)\}/g, (_, key) => {
      const value = params[key];
      if (value === undefined || value === null || value === "") { missing.push(key); return ""; }
      delete rest[key];
      return encodeURIComponent(String(value));
    });
    const query = new URLSearchParams();
    // A list becomes a repeated parameter (group=A&group=B), an empty list leaves it out.
    for (const [key, value] of Object.entries(rest)) {
      if (value === undefined || value === null) continue;
      for (const item of Array.isArray(value) ? value : [value]) query.append(key, String(item));
    }
    const text = query.toString();
    return { url: text ? `${path}?${text}` : path, missing };
  }

  const failure = (status, message, { fields = [], issues = [], code = "" } = {}) =>
    ({ ok: false, status, data: null, error: { status, message, fields, ...(code ? { code } : {}) }, contractIssues: issues });

  function create({ contract, fetch, onVersionMismatch = showVersionBanner } = {}) {
    let loading = contract ? Promise.resolve(contract) : null;
    const send = (...args) => (fetch || globalThis.fetch)(...args);

    async function loadContract() {
      // no-cache: revalidate, so a server upgrade never leaves an old contract version in the browser cache
      const response = await send(CONTRACT_URL, { cache: "no-cache" });
      const loaded = parseJson(await response.text());
      if (!response.ok || kindOf(loaded) !== "object" || kindOf(loaded.endpoints) !== "object") throw new Error(contractText());
      return loaded;
    }

    function getContract() {
      if (!loading) {
        loading = loadContract();
        loading.catch(() => { loading = null; }); // a later call tries again
      }
      return loading;
    }

    async function perform(name, options) {
      let current;
      try { current = await getContract(); } catch { return failure(0, contractText()); }
      const entry = current.endpoints[name];
      if (!entry) return failure(0, t("Unknown endpoint “{name}” in the API contract.", { name }));
      const { url, missing } = buildUrl(entry, options.params || {});
      if (missing.length) return failure(0, t("Request incomplete: {problems}", { problems: missingText(missing.join(", ")) }), { fields: missing });
      const body = options.body;
      const problems = entry.request ? validateShape(entry.request, body === undefined ? {} : body) : [];
      if (problems.length) {
        return failure(0, t("Request incomplete: {problems}", { problems: problems.map(describeIssue).join("; ") }), { fields: problems.map(describeIssue), issues: problems });
      }
      const init = { method: entry.method, headers: { Accept: "application/json" } };
      if (body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
      let response;
      try { response = await send(url, init); } catch { return failure(0, networkText()); }
      let rawText;
      try { rawText = await response.text(); } catch { return failure(0, networkText()); }
      return interpret(entry, current, response, rawText, onVersionMismatch);
    }

    return {
      async request(name, options = {}) {
        try { return await perform(name, options || {}); }
        catch { return failure(0, t("The request could not be processed.")); }
      },
    };
  }

  function interpret(entry, contract, response, rawText, onVersionMismatch) {
    const header = response.headers && typeof response.headers.get === "function" ? response.headers.get(VERSION_HEADER) : null;
    if (checkVersion(header, contract.version).state === "mismatch") {
      onVersionMismatch(header);
      return failure(response.status, mismatchText());
    }
    const body = parseJson(rawText);
    if (!response.ok) {
      const { message, fields, code } = normalizeError(response.status, body, rawText);
      return failure(response.status, message, { fields, code });
    }
    if (entry.response === null || entry.response === undefined) return { ok: true, status: response.status, data: null, error: null, contractIssues: [] };
    const issues = validateShape(entry.response, body);
    if (issues.length) {
      return failure(response.status, t("The answer format of {path} changed: {issues}", { path: entry.path, issues: issues.map(describeIssue).join("; ") }), { issues });
    }
    return { ok: true, status: response.status, data: body, error: null, contractIssues: [] };
  }

  const defaultClient = create();
  return { create, request: defaultClient.request, validateShape, normalizeError, checkVersion, describeIssue };
});
