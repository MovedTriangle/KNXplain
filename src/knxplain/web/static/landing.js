"use strict";

// Project list: list, create and open (contract entries projects.*). A project is opened only after an explicit click.
// Import follows in a later task.
// Texts are English and go through t() (translate.js, loaded before; /i18n.js brings the language).

const { t, tPlural, locale } = Translate;
const projectsHost = document.getElementById("projects");
const notice = document.getElementById("notice");
const problem = document.getElementById("problem");
Translate.applyToPage(document); // the fixed texts of landing.html (data-i18n)

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "text") node.textContent = value;
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

// Api.request (api.js) checks the contract and turns every error into a readable text.
// Here a failed result becomes an Error, so that every action ends in the alert region (`fail`).
function unwrap(result) {
  if (!result.ok) throw new Error(result.error.message);
  return result.data;
}

function fail(error, retry) {
  notice.replaceChildren();
  const box = el("div", { class: "state state-error" }, el("p", { text: error instanceof Error && error.message ? error.message : t("Something went wrong.") }));
  if (retry) {
    const again = el("button", { type: "button" }, t("Reload"));
    again.addEventListener("click", retry);
    box.append(again);
  }
  problem.replaceChildren(box);
}

function succeed(text) {
  problem.replaceChildren();
  notice.replaceChildren(el("div", { class: "state state-ok" }, el("p", { text })));
}

function dateText(iso) {
  const date = new Date(iso);
  return iso && !Number.isNaN(date.getTime()) ? date.toLocaleDateString(locale()) : t("unknown");
}

// Wraps an action on a button: no double click while it runs, errors land in the alert region.
function guarded(button, action) {
  button.addEventListener("click", async () => {
    if (button.getAttribute("aria-busy") === "true") return;
    button.setAttribute("aria-busy", "true");
    try { await action(); }
    catch (error) { fail(error); }
    finally { button.removeAttribute("aria-busy"); }
  });
  return button;
}

// Without an open project the server shows this page at "/" too. From there "/#rooms" changes only the hash and loads nothing,
// so the page must reload to get the project app.
function goToProject() {
  const target = "/#rooms";
  if (location.pathname !== "/") return location.assign(target);
  history.replaceState(null, "", target);
  location.reload();
}

async function openProject(slug) {
  unwrap(await Api.request("projects.open", { params: { slug } }));
  goToProject();
}

// The accessible name of a button starts with its visible text (WCAG 2.5.3 Label in Name) and adds the project.
function projectActions(project, active) {
  if (project.error || !project.slug) return null;
  const name = project.name;
  if (active) {
    const enter = el("a", { class: "button button-primary", href: "/#rooms", "aria-label": t("To the project “{name}”", { name }) }, t("To the project"));
    enter.addEventListener("click", (event) => { event.preventDefault(); goToProject(); });
    return el("div", { class: "project-actions project-footer" }, enter);
  }
  const open = guarded(el("button", { type: "button", class: "button-primary", "aria-label": t("Open project: “{name}”", { name }) },
    t("Open project")), () => openProject(project.slug));
  return el("div", { class: "project-actions project-footer" }, open);
}

// A line of the card facts: a Feather icon (kit.js, decorative) in front of the text that carries the meaning.
const metaLine = (name, text) => el("p", {}, Kit.icon(name, 18), el("span", { text }));

// An entry may lack any field or be no object at all: defaults and a neutral text, never a TypeError.
function projectCard(entry, active) {
  const project = entry && typeof entry === "object" ? entry : {};
  const slug = typeof project.slug === "string" ? project.slug : "";
  const name = typeof project.name === "string" && project.name ? project.name : slug || t("Unnamed");
  const failed = typeof project.error === "string" && project.error ? project.error : "";
  const badge = failed ? el("span", { class: "badge badge-error", text: t("Not readable") }) : null;
  const devices = Number.isInteger(project.devices) ? project.devices : 0;
  const meta = failed ? el("p", { class: "project-meta", text: failed }) : el("div", { class: "project-meta" },
    metaLine("hard-drive", tPlural("{count} device", "{count} devices", devices)),
    metaLine("clock", t("changed on {date}", { date: dateText(project.modified) })));
  return el("li", { class: `project-card${active ? " is-active" : ""}` },
    el("h2", { text: name }), badge, meta, projectActions({ slug, name, error: failed }, active));
}

const projectEntries = (data) => (Array.isArray(data?.projects) ? data.projects : []);

function projectList(data) {
  const projects = projectEntries(data);
  if (!projects.length) return el("p", { class: "state", text: t("There is no project yet. Create a new one below.") });
  return el("ul", { class: "project-list" }, projects.map((project) => projectCard(project, Boolean(data.active) && project?.slug === data.active)));
}

// The form for a new project. `onError` shows an error where the user can see it (the page region, or inside an open dialog),
// `cancel` is an optional second button next to "Create project".
function newProjectForm({ onError = fail, cancel = null } = {}) {
  const name = el("input", { type: "text", id: "new-name", autocomplete: "off", required: "", maxlength: "120" });
  const create = el("button", { type: "submit", class: "button-primary" }, t("Create project"));
  const form = el("form", { class: "new-project", novalidate: "" },
    el("h2", { id: "new-project-title", text: t("New project") }), el("label", { for: "new-name" }, t("Project name")), name,
    el("p", { class: "hint", text: t("The new project is empty and is not opened.") }),
    el("div", { class: "project-actions" }, create, cancel));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const wanted = name.value.trim();
    if (!wanted) return onError(new Error(t("Please enter a project name.")));
    if (create.getAttribute("aria-busy") === "true") return;
    create.setAttribute("aria-busy", "true");
    try {
      unwrap(await Api.request("projects.create", { body: { name: wanted } }));
      await refresh(t("The project “{name}” is created. It is not open yet.", { name: wanted }));
    } catch (error) { onError(error); }
    finally { create.removeAttribute("aria-busy"); }
  });
  return form;
}

// showModal blocks the page behind the dialog, but Tab can still leave for the browser bar: wrap inside the dialog.
function trapTab(event, dialog) {
  if (event.key !== "Tab") return;
  const items = [...dialog.querySelectorAll("input, button")].filter((node) => !node.disabled);
  const first = items[0];
  const last = items[items.length - 1];
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
}

// With at least one project the form is not on the page: a button at the bottom right opens it in a modal dialog.
// Both belong to the project area, so the next refresh replaces them (also after a successful create).
function newProjectDialog(trigger) {
  const error = el("div", { role: "alert" });
  const cancel = el("button", { type: "button" }, t("Cancel"));
  const form = newProjectForm({
    onError: (problemOrText) => error.replaceChildren(el("div", { class: "state state-error" },
      el("p", { text: problemOrText instanceof Error && problemOrText.message ? problemOrText.message : t("Something went wrong.") }))),
    cancel });
  const dialog = el("dialog", { class: "new-project-dialog", "aria-labelledby": "new-project-title" }, error, form);
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("keydown", (event) => trapTab(event, dialog));
  dialog.addEventListener("close", () => { dialog.remove(); if (trigger.isConnected) trigger.focus(); });
  return dialog;
}

function newProjectButton() {
  const button = el("button", { type: "button", class: "button-primary new-project-fab" }, t("New project"));
  button.addEventListener("click", () => {
    const dialog = newProjectDialog(button);
    projectsHost.append(dialog);
    dialog.showModal();
    dialog.querySelector("input").focus();
  });
  return button;
}

async function refresh(message) {
  const data = unwrap(await Api.request("projects.list"));
  projectsHost.replaceChildren(projectList(data), projectEntries(data).length ? newProjectButton() : newProjectForm());
  if (message) succeed(message);
  else { problem.replaceChildren(); notice.replaceChildren(); }
}

function load() {
  refresh().catch((error) => {
    projectsHost.replaceChildren();
    fail(error, load);
  });
}

load();
