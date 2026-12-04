"use strict";

// Pure part of the product files page of KNXplain (#products): the view model of project.product-files.list (one block per device type,
// its product database and its manuals), the kind of a chosen file and the bodies of the calls. No DOM, no server call, never throws; the
// file also loads in Node (`require`). The DOM part and the dialog are product-files-view.js. The server decides what may be deleted.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const { t, tPlural } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const missingText = () => t("No product data. The bus search cannot take it over.");
  const TYPE_TEXT = { knxprod: ".knxprod", pdf: "PDF" }; // file formats, keyed by the kind of the server

  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value) => (typeof value === "string" ? value : "");
  const count = (value) => (Number.isInteger(value) && value > 0 ? value : 0);

  function failureText(answer) {
    const message = isObject(answer) && isObject(answer.error) ? text(answer.error.message).trim() : "";
    return message || t("The product data could not be read.");
  }

  // "delete", "locked" (a device needs the product database) or "none" (read-only project).
  function action(file, editable) {
    if (!editable) return "none";
    if (file.kind === "pdf" || file.deletable === true) return "delete";
    return count(file.used_by) ? "locked" : "none";
  }

  function fileRow(file, editable) {
    const row = { kind: file.kind, id: text(file.id), name: text(file.name), href: text(file.href), typeText: TYPE_TEXT[file.kind], action: action(file, editable) };
    // Dative in German ("von 2 Geräten"), so the pair has its own keys.
    return row.action === "locked" ? { ...row, usedCount: count(file.used_by), lockText: tPlural("Needed by {count} device", "Needed by {count} devices", count(file.used_by)) } : row;
  }

  const files = (list, editable) => (Array.isArray(list) ? list : []).filter((file) => isObject(file) && TYPE_TEXT[file.kind]).map((file) => fileRow(file, editable));

  function blockTitle(block) {
    const devices = tPlural("{count} device", "{count} devices", count(block.devices));
    const meta = [text(block.manufacturer), text(block.order_number), devices].filter(Boolean).join(" · ");
    return { title: text(block.label), meta };
  }

  function blockModel(block, editable) {
    return { applicationId: text(block.application_id), ...blockTitle(block), missing: block.missing === true, files: files(block.files, editable) };
  }

  // View model of project.product-files.list. state: "ready" | "empty" | "error".
  function overviewModel(answer) {
    const data = isObject(answer) && answer.ok === true && isObject(answer.data) ? answer.data : null;
    if (!data || !Array.isArray(data.products)) return { state: "error", blocks: [], unassigned: [], editable: false, message: failureText(answer) };
    const editable = data.editable === true;
    const blocks = data.products.filter(isObject).map((block) => blockModel(block, editable));
    const unassigned = files(isObject(data.unassigned) ? data.unassigned.files : [], editable);
    return { state: blocks.length || unassigned.length ? "ready" : "empty", blocks, unassigned, editable, message: "" };
  }

  function fileKind(filename) {
    const name = text(filename).trim().toLowerCase();
    if (name.endsWith(".knxprod")) return "knxprod";
    return name.endsWith(".pdf") ? "pdf" : null;
  }

  // Body of project.manuals.assign when a manual is added to one block: the products it already helps stay.
  const assignmentBody = (existingIds, applicationId) => ({ application_ids: [...new Set([...(Array.isArray(existingIds) ? existingIds : []), applicationId])].sort() });

  const uploadBody = (file) => ({ filename: text(isObject(file) ? file.name : "").trim(), content_base64: text(isObject(file) ? file.base64 : "") });

  function uploadText(answer) {
    if (isObject(answer) && answer.ok === true && isObject(answer.data) && typeof answer.data.message === "string") return answer.data.message;
    const message = isObject(answer) && isObject(answer.error) ? text(answer.error.message).trim() : "";
    return message || t("The file could not be added.");
  }

  const productFiles = { overviewModel, blockTitle, fileKind, assignmentBody, uploadBody, uploadText, failureText, missingText };
  if (typeof module === "object" && module.exports) module.exports = productFiles;
  else globalThis.ProductFiles = productFiles;
}
