// Virtual test device page. Talks only to /api/virtual/* of the isolated virtual server.
// Texts are English and go through t() (translate.js, loaded before; /i18n.js brings the language). This page has no Kit.
const { t, tPlural } = globalThis.Translate;
globalThis.Translate.applyToPage(document); // the fixed texts of virtual.html (data-i18n)
const $ = (id) => document.getElementById(id);
const PARAMETERS = ["switch", "mode", "delay"];
let fingerprint;
let reviewed = null;
let baseline = {};
let busy = false;

function detailText(detail, status) {
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail)) {
    const lines = detail.map((item) => (typeof item?.msg === "string" ? item.msg : "")).filter(Boolean);
    if (lines.length) return lines.join(" ");
  }
  return t("The request failed (response {status}).", { status });
}

async function api(path, body) {
  let response;
  try {
    response = await fetch(`/api/virtual/${path}`, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
  } catch { throw new Error(t("The server cannot be reached.")); }
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(detailText(data?.detail, response.status));
  if (data === null || typeof data !== "object") throw new Error(t("The server sent an unexpected response."));
  return data;
}

function invalidate() {
  reviewed = null;
  $("execute").disabled = true;
  $("comparison").hidden = true;
}

function show(data) {
  const modes = Array.isArray(data.download_modes) ? data.download_modes : ["full"];
  for (const option of $("download-mode").options) option.disabled = !modes.includes(option.value);
  const config = data.configuration;
  if (!config || typeof config !== "object") throw new Error(t("The virtual server did not deliver a device state."));
  fingerprint = typeof config.fingerprint === "string" ? config.fingerprint : "";
  const available = Boolean(config.reading?.available);
  $("basis").textContent = available ? t("Secured reading available · 32 bytes in four model regions.") : t("Read the model state first.");
  $("fields").disabled = !available;
  $("preview").disabled = !available;
  if (!available) return;
  for (const row of Array.isArray(config.parameters) ? config.parameters : []) {
    if (!PARAMETERS.includes(row?.name)) continue;
    $(row.name).value = row.device_value;
    baseline[row.name] = row.device_value;
  }
  $("link").value = "";
}

// One operation at a time. The status line is a live region, so every outcome is read out.
async function action(callback) {
  if (busy) return;
  busy = true;
  $("status").className = "";
  $("status").textContent = t("Virtual operation running …");
  for (const id of ["read", "preview", "execute", "reset"]) $(id).disabled = true;
  try {
    await callback();
    $("status").textContent = t("Virtual operation finished.");
  } catch (error) {
    invalidate();
    $("status").className = "error";
    // A TypeError comes from an unexpected answer and has a browser text in the language of the browser: show one of ours instead.
    $("status").textContent = error instanceof TypeError ? t("The response from the virtual server is incomplete.")
      : error instanceof Error && error.message ? error.message : t("Something went wrong.");
  } finally {
    busy = false;
    $("read").disabled = false;
    $("reset").disabled = false;
    $("preview").disabled = $("fields").disabled;
    $("execute").disabled = !reviewed;
  }
}

function renderComparison(review) {
  $("regions").replaceChildren(...(Array.isArray(review.regions) ? review.regions : []).map((row) => {
    const tr = document.createElement("tr");
    for (const text of [t("Object {number}", { number: row?.object_index ?? "?" }), row?.before_hex ?? "", row?.candidate_hex ?? ""]) {
      const code = document.createElement("code");
      code.textContent = String(text);
      const td = document.createElement("td");
      td.append(code);
      tr.append(td);
    }
    return tr;
  }));
  $("candidate").textContent = t("Reviewed draft {hash}", { hash: String(review.image_sha256 ?? "").slice(0, 16) });
  $("changes").textContent = tPlural(
    "{count} requested change. Selected model regions: {regions}. Other regions are checked to confirm they stay unchanged.",
    "{count} requested changes. Selected model regions: {regions}. Other regions are checked to confirm they stay unchanged.",
    (review.changes ?? []).length, { regions: (review.selected_objects ?? [1, 2, 3, 4]).join(", ") });
  $("comparison").hidden = false;
}

function renderResult(result) {
  $("outcome").textContent = result.success
    ? t("Success: freshly read back values and memory regions match.")
    : t("Execution or read-back check failed. The model state may be changed. Read it again.");
  const workflow = result.workflow ?? {};
  $("report").textContent = JSON.stringify({
    [t("before")]: result.before_values, [t("after")]: result.after_values, [t("links")]: result.after_links,
    [t("byte_preservation")]: result.unrequested_bits_preserved, [t("tables_checked")]: result.table_allocations_verified,
    [t("state_uncertain")]: result.simulated_state_uncertain,
    [t("error")]: workflow.error || workflow.cleanup_error || result.readback_error,
  }, null, 2);
}

$("read").addEventListener("click", () => action(async () => {
  invalidate();
  show(await api("read", { fingerprint }));
}));

$("reset").addEventListener("click", () => action(async () => {
  invalidate();
  show(await api("reset", { fingerprint }));
  $("outcome").textContent = t("Model reset. Read the initial state again.");
  $("report").textContent = "";
}));

$("draft").addEventListener("input", invalidate);
$("draft").addEventListener("submit", (event) => {
  event.preventDefault();
  action(async () => {
    const parameters = {};
    for (const name of PARAMETERS) if ($(name).value !== baseline[name]) parameters[name] = $(name).value;
    const link = $("link").value.trim();
    const scope = $("download-mode").value;
    reviewed = await api("preview", {
      fingerprint, parameters, table_additions: link ? [[1, link]] : null,
      ...(scope === "full" ? {} : { download_mode: scope }),
    });
    renderComparison(reviewed);
  });
});

$("execute").addEventListener("click", () => action(async () => {
  const candidate = reviewed;
  reviewed = null;
  renderResult(await api("execute", { fingerprint: candidate.fingerprint, candidate_id: candidate.candidate_id, image_sha256: candidate.image_sha256 }));
  invalidate();
  show(await api("configuration"));
}));

action(async () => show(await api("configuration")));
