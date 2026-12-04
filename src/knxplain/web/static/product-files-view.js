"use strict";

// DOM part of the product files page (#products): one block per device type with its product database (.knxprod) and its manuals (PDF),
// and one dialog (native <dialog>, focus trapped, Escape closes, focus back to its button) to upload, to assign a manual and to delete.
// From a block, a PDF is assigned to its product at once; from the page button, the products suggested by order number are confirmed.
// The pure part is product-files.js. The server decides what may be deleted. State lives in one object `s`, the dialog in `d`.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const P = root.ProductFiles;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox } = root.PanelView;
  const intro = () => t("The product databases (.knxprod) and manuals (PDF) for each device type. The bus search needs the .knxprod. The help of a parameter shows the places in the manual.");
  const emptyText = () => t("The project has no devices and no files yet.");
  const ACCEPT = ".knxprod,.pdf,application/pdf";

  const idPart = (value) => String(value || "x").replace(/[^A-Za-z0-9]/g, "-").slice(0, 80);

  function readBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).replace(/^data:[^,]*,/, ""));
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    });
  }

  // --- the page ---

  // A button that opens the dialog. Its id is built from what it acts on, so the focus finds it again after the page was redrawn.
  function trigger(s, label, context, id, className = "button", icon = null) {
    const node = actionButton(label, () => openDialog(s, context, node), className);
    node.id = id;
    if (icon) node.prepend(kit.icon(icon));
    return node;
  }

  // An icon only: the label is the tooltip and the accessible name. Same id and dialog as `trigger`.
  function iconTrigger(s, icon, label, context, id) {
    const node = el("button", { type: "button", class: "icon-button", id, title: label, "aria-label": label }, kit.icon(icon));
    node.addEventListener("click", () => openDialog(s, context, node));
    return node;
  }

  function fileLink(file) {
    const target = file.kind === "pdf" ? { target: "_blank", rel: "noopener" } : { download: file.name };
    return el("a", { href: file.href, ...target, text: file.name });
  }

  function fileAction(s, file, block, key) {
    if (file.action === "locked") { // the sentence is the tooltip and the accessible name, the cell shows the icon and the count
      return el("span", { class: "pf-used", title: file.lockText, role: "img", "aria-label": file.lockText }, kit.icon("hard-drive"), el("span", { "aria-hidden": "true", text: String(file.usedCount) }));
    }
    if (file.action !== "delete") return null;
    const id = `pf-${key}-${idPart(file.id || file.name)}`;
    const assign = file.kind === "pdf" ? iconTrigger(s, "edit", t("Change assignment"), { mode: "assign", file, block }, `${id}-assign`) : null;
    const remove = iconTrigger(s, "trash-2", t("Delete file: {name}", { name: file.name }), { mode: "delete", file, block }, `${id}-delete`);
    return el("div", { class: "pf-actions" }, assign, remove);
  }

  function fileTable(s, title, files, block, key) {
    const rows = files.map((file) => el("tr", {}, el("td", {}, fileLink(file)), el("td", { text: file.typeText }), el("td", {}, fileAction(s, file, block, key))));
    return el("table", { class: "pf-table" }, el("caption", { class: "visually-hidden", text: t("Files: {title}", { title }) }),
      el("thead", {}, el("tr", {}, ...[t("File"), t("File type"), t("Action")].map((head) => el("th", { scope: "col", text: head })))), el("tbody", {}, ...rows));
  }

  function blockSection(s, block, index) {
    const key = `b${index}-${idPart(block.applicationId || block.title)}`;
    const add = s.model.editable && !block.missing
      ? iconTrigger(s, "file-plus", t("Add file: {title}", { title: block.title }), { mode: "upload", block }, `pf-${key}-add`) : null;
    const body = block.missing ? el("p", { class: "hint", text: P.missingText() }) : fileTable(s, block.title, block.files, block, key);
    return el("section", { class: "pf-block", "aria-labelledby": `pf-${key}-title` },
      el("div", { class: "pf-head" }, el("h2", { id: `pf-${key}-title`, text: block.title }), add), el("p", { class: "hint", text: block.meta }), body);
  }

  function unassignedSection(s) {
    if (!s.model.unassigned.length) return null;
    const title = t("Not assigned to a device");
    return el("section", { class: "pf-block", "aria-labelledby": "pf-unassigned-title" }, el("div", { class: "pf-head" }, el("h2", { id: "pf-unassigned-title", text: title })),
      el("p", { class: "hint", text: t("Product databases that no device of the project needs, and manuals without a product of the project.") }),
      fileTable(s, title, s.model.unassigned, null, "unassigned"));
  }

  function paint(s) {
    const upload = s.model.editable ? trigger(s, t("Upload files"), { mode: "upload", block: null }, "pf-upload", "button button-primary icon-start", "upload") : null;
    const state = s.model.state === "error" ? stateBox("error", s.model.message, () => load(s.context)) : s.model.state === "empty" ? el("p", { class: "hint", text: emptyText() }) : null;
    kit.renderMain(el("section", { class: "products-view" }, el("div", { class: "view-title" }, el("h1", { text: t("Product data") }), upload),
      el("p", { class: "view-intro", text: intro() }), state, ...s.model.blocks.map((block, index) => blockSection(s, block, index)), unassignedSection(s)));
  }

  async function load(context) {
    const [files, manuals] = await Promise.all([kit.api("project.product-files.list"), kit.api("project.manuals.list")]);
    if (!context.isCurrent()) return null;
    const s = { context, model: P.overviewModel(files), products: manuals.ok ? manuals.data.products : [], manuals: manuals.ok ? manuals.data.manuals : [] };
    paint(s);
    return s;
  }

  // --- the dialog ---

  function say(d, ...nodes) {
    d.status.replaceChildren(...nodes);
  }

  function productChoices(d, manual, ticked) {
    if (!d.s.products.length) return el("p", { class: "hint", text: t("The project has no devices with product data yet.") });
    const boxes = d.s.products.map((product, index) => {
      const id = `pf-choice-${idPart(manual.id).slice(0, 8)}-${index}`;
      const box = el("input", { type: "checkbox", id, value: product.application_id });
      box.checked = ticked.includes(product.application_id);
      return el("div", { class: "matrix-check" }, box, el("label", { for: id, text: product.order_number ? `${product.label} (${product.order_number})` : product.label }));
    });
    const save = actionButton(t("Save assignment"), async () => {
      const ids = boxes.map((row) => row.querySelector("input")).filter((box) => box.checked).map((box) => box.value);
      const answer = await kit.api("project.manuals.assign", { params: { manual_id: manual.id }, body: { application_ids: ids } });
      if (answer.ok) d.changed = true;
      const applies = tPlural("“{name}” now applies to one product.", "“{name}” now applies to {count} products.", ids.length, { name: manual.name });
      say(d, stateBox(answer.ok ? "ok" : "error", answer.ok ? applies : P.failureText(answer)));
    }, "button button-primary");
    return el("fieldset", { class: "ps-manual-products" }, el("legend", { text: t("Which products does “{name}” apply to?", { name: manual.name }) }), ...boxes, save);
  }

  async function addManual(d, file, base64) {
    const answer = await kit.api("project.manuals.add", { body: P.uploadBody({ name: file.name, base64 }) });
    if (!answer.ok) return el("p", { role: "alert", text: `${file.name}: ${P.failureText(answer)}` });
    d.changed = true;
    const { manual, suggestions } = answer.data;
    if (!d.block) {
      const ticked = manual.application_ids.length ? manual.application_ids : suggestions;
      const lead = suggestions.length ? t("{name} was read. Suggested by order number. Please confirm:", { name: file.name }) : t("{name} was read. Please choose the product:", { name: file.name });
      return el("div", {}, el("p", { text: lead }), productChoices(d, manual, ticked));
    }
    const assigned = await kit.api("project.manuals.assign", { params: { manual_id: manual.id }, body: P.assignmentBody(manual.application_ids, d.block.applicationId) });
    return el("p", { text: assigned.ok ? t("{name} now applies to {title}.", { name: file.name, title: d.block.title }) : `${file.name}: ${P.failureText(assigned)}` });
  }

  async function addFile(d, file) {
    const kind = P.fileKind(file.name);
    if (!kind) return el("p", { role: "alert", text: t("{name}: Please choose a .knxprod or a PDF.", { name: file.name }) });
    const base64 = await readBase64(file);
    if (kind === "pdf") return addManual(d, file, base64);
    const answer = await kit.api("project.product-data.add", { body: P.uploadBody({ name: file.name, base64 }) });
    if (answer.ok) d.changed = true;
    return el("p", answer.ok ? { text: P.uploadText(answer) } : { role: "alert", text: P.uploadText(answer) });
  }

  // One file after the other: every file gets its own line, a failed one never stops the others.
  async function uploadAll(d, input) {
    const files = [...(input.files || [])];
    if (!files.length) return say(d, el("p", { role: "alert", text: t("Please choose files first.") }));
    say(d, kit.loadingState(tPlural("The file is being checked and added …", "{count} files are being checked and added …", files.length)));
    const lines = [];
    for (const file of files) lines.push(await addFile(d, file).catch(() => el("p", { role: "alert", text: t("{name}: The file could not be read.", { name: file.name }) })));
    input.value = "";
    say(d, ...lines);
  }

  function uploadContent(d) {
    const input = el("input", { id: "pf-files", type: "file", accept: ACCEPT, multiple: true });
    const hint = d.block ? t("A PDF then applies to {title}.", { title: d.block.title }) : t("For a PDF, KNXplain suggests the products by order number. You confirm them.");
    return [el("div", { class: "fn-field" }, el("label", { for: "pf-files", text: t("Files (.knxprod or PDF, one or more)") }), input, el("p", { class: "hint", text: hint })),
      actionButton(t("Upload"), () => uploadAll(d, input), "button button-primary")];
  }

  function assignContent(d) {
    const manual = d.s.manuals.find((item) => item.id === d.file.id);
    return manual ? [productChoices(d, manual, manual.application_ids)] : [stateBox("error", t("This manual no longer exists."))];
  }

  async function remove(d) {
    const { file } = d;
    const answer = file.kind === "pdf" ? await kit.api("project.manuals.delete", { params: { manual_id: file.id } })
      : await kit.api("project.product-data.delete", { params: { name: file.name } });
    if (!answer.ok) return say(d, stateBox("error", P.failureText(answer)));
    d.changed = true;
    kit.toast(t("“{name}” deleted.", { name: file.name }), "ok");
    d.dialog.close();
  }

  function deleteContent(d) {
    const { name } = d.file;
    const warning = d.file.kind === "pdf" ? t("“{name}” is deleted from the project. The help of the parameters then no longer shows its places.", { name })
      : t("“{name}” is deleted from the project. No device of the project needs this file.", { name });
    return [el("p", { text: warning }), actionButton(t("Delete"), () => remove(d), "button button-primary")];
  }

  const TITLES = { upload: (d) => (d.block ? t("Add file: {title}", { title: d.block.title }) : t("Upload files")), assign: () => t("Change assignment"), delete: () => t("Delete file") };
  const CONTENT = { upload: uploadContent, assign: assignContent, delete: deleteContent };

  // After a change the page is loaded again; then the focus goes back to the button that opened the dialog, or to the main area.
  async function closed(d) {
    d.dialog.remove();
    if (d.changed) await load(d.s.context);
    const target = document.getElementById(d.triggerId) || document.getElementById("main");
    if (target) target.focus({ preventScroll: true });
  }

  function openDialog(s, context, button) {
    const d = { s, ...context, triggerId: button.id, changed: false };
    d.status = el("div", { class: "pf-status", "aria-live": "polite" });
    const close = actionButton(t("Close"), () => d.dialog.close());
    const box = el("div", { class: "bus-test-box" }, el("h2", { id: "pf-dialog-title", text: TITLES[d.mode](d) }), ...CONTENT[d.mode](d), d.status,
      el("div", { class: "bus-test-actions" }, close));
    d.dialog = el("dialog", { class: "bus-test pf-dialog", "aria-labelledby": "pf-dialog-title" }, box);
    d.dialog.addEventListener("keydown", (event) => kit.trapTab(event, d.dialog));
    d.dialog.addEventListener("close", () => closed(d));
    document.body.append(d.dialog);
    d.dialog.showModal();
  }

  function render(_arg, context) {
    kit.renderMain(kit.loadingState(t("The product data is loading …")));
    return load(context);
  }

  root.ProductFilesView = { render };
  if (typeof Views !== "undefined") Views.register("products", render);
}
