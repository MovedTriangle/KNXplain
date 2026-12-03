"use strict";

// DOM part of changing and removing one function (#functions/<function id>), drawn into the function view (function-new-view.js, which
// loads first and offers its shared pieces). The server edits the name, the room, the objects of every role and the address and data point
// type of a role. A room in another address area gives every address a new value: the preview warns, and the change needs two confirmations
// (the checkbox of the preview and the question after "Änderung übernehmen"). A planned function is replaced in the open plans; a saved
// function changes in the project file at once, not on the bus. Removing asks first. The pure part is function-new.js.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const F = root.FunctionNew;
  const kit = root.Kit;
  const { el, t, tPlural } = kit;
  const { actionButton, stateBox } = root.PanelView;
  const shared = () => root.FunctionNewView.shared;

  function textInput(s, id, value, onInput, max) {
    const node = el("input", { id, type: "text", autocomplete: "off", maxlength: String(max), value });
    node.addEventListener("input", () => { onInput(node.value); shared().changed(s); });
    return node;
  }

  // An adopted function keeps its addresses: they are shown, not edited.
  function adoptedRoles(model) {
    if (!model.roles.length) return null;
    return el("fieldset", { class: "params-filter fn-role" }, el("legend", { text: t("Group addresses (adopted from the devices)") }),
      el("ul", { class: "rv-list" }, ...model.roles.map((role) => el("li", {}, el("span", { text: `${role.label}: ` }), el("code", { text: role.address }),
        el("span", { class: "hint", text: ` ${role.dpt} · ${objectsText(role.objects)}` })))),
      el("p", { class: "hint", text: t("Adopted functions keep their addresses and links. Here you change the name and the room.") }));
  }

  const objectsText = (count) => tPlural("{count} object", "{count} objects", count);

  function roleFields(s, role) {
    const { field } = shared();
    const address = textInput(s, `fe-${role.id}-address`, role.address, (value) => { s.form.roles[role.id].address = value; }, 20);
    const dpt = textInput(s, `fe-${role.id}-dpt`, role.dpt, (value) => { s.form.roles[role.id].dpt = value; }, 12);
    return el("fieldset", { class: "params-filter fn-role" }, el("legend", { text: `${role.label} · ${objectsText(role.objects)}` }),
      field(`fe-${role.id}-address`, t("Group address of the role"), address, t("You confirm an address outside the reserved block in the preview.")), field(`fe-${role.id}-dpt`, t("Data type"), dpt));
  }

  // --- removing ---

  async function remove(s, model) {
    let answer;
    if (model.planned) {
      const drafts = await kit.api("draft.list");
      const planId = drafts.ok ? F.planIdOf(drafts.data, model.id) : "";
      if (!planId) return kit.toast(t("The planned change was not found. Please reload."), "error");
      answer = await kit.api("draft.remove", { params: { plan_id: planId } });
    } else {
      answer = await kit.api("functions.delete", { params: { function_id: model.id } });
    }
    if (!s.context.isCurrent()) return;
    if (!answer.ok) return kit.toast(F.failureText(answer), "error");
    kit.toast(model.planned ? t("The function was taken out of the change list.") : t("The function was removed."), "ok");
    await kit.refreshChangeBar();
    root.location.hash = model.roomId ? `#rooms/${encodeURIComponent(model.roomId)}` : "#rooms";
  }

  function removal(s, model) {
    const host = el("div", { class: "fn-remove" });
    const ask = actionButton(t("Remove function …"), () => {
      host.replaceChildren(el("fieldset", { class: "matrix-reservation", role: "alert" }, el("legend", { text: t("Really remove?") }), el("p", { text: F.removalText(model) }),
        actionButton(t("Yes, remove"), () => remove(s, model), "button button-primary"), actionButton(t("Cancel"), () => host.replaceChildren(ask))));
      host.querySelector("button").focus();
    });
    host.append(ask);
    return el("section", { class: "fn-removal", "aria-label": t("Remove function") }, el("h2", { class: "panel-title", text: t("Remove") }), host);
  }

  // --- changing ---

  // The second confirmation of an area move: a question in place of the commit button. Only "Ja" sends, "Abbrechen" brings the button back.
  function askMove(s, model) {
    const step = s.parts.aside.querySelector(".fn-commit-step");
    if (!step) return;
    const keep = [...step.childNodes];
    const yes = actionButton(t("Yes, change addresses"), () => send(s, model), "button button-primary");
    const no = actionButton(t("Cancel"), () => { step.replaceChildren(...keep); step.querySelector("button").focus(); });
    const effect = tPlural("The group address gets a new value.", "All {count} group addresses get new values.", s.preview.addressMove.roles.length);
    step.replaceChildren(el("fieldset", { class: "matrix-reservation", role: "alert" }, el("legend", { text: t("Really change all addresses?") }),
      el("p", { text: `${effect} ${t("The devices must be reprogrammed afterwards.")}` }), yes, no));
    yes.focus();
  }

  function commit(s, model) {
    if (!F.canCommit(s.preview, [...s.confirmed], s.moveConfirmed === true)) return;
    return s.preview.addressMove ? askMove(s, model) : send(s, model);
  }

  async function send(s, model) {
    if (s.sending || !F.canCommit(s.preview, [...s.confirmed], s.moveConfirmed === true)) return;
    s.sending = true;
    const answer = await kit.api("functions.edit", { params: { function_id: model.id }, body: F.editCommitBody(s.form, model, s.preview, [...s.confirmed], s.moveConfirmed === true) });
    s.sending = false;
    if (!s.context.isCurrent()) return;
    if (!answer.ok) {
      s.preview = null;
      shared().drawPreview(s);
      return kit.toast(F.failureText(answer), "error");
    }
    kit.toast(t("The function “{name}” was changed.", { name: s.form.name.trim() }), "ok");
    await kit.refreshChangeBar();
    return root.FunctionNewView.render(s.arg, s.context);
  }

  // The room of a function with a room. A room in another address area says so in its name, so the warning of the preview is no surprise.
  function roomField(s, model) {
    const options = F.roomOptions(s.model, model);
    if (!options.length) return null;
    const { field, select, drawRole } = shared();
    const room = select("fe-room", options.map((item) => [item.id, item.otherArea ? t("{room} (other address area: new addresses)", { room: item.label }) : item.label]), s.form.roomId,
      (value) => { s.form.roomId = value; for (const role of model.pickRoles) drawRole(s, role); shared().changed(s); });
    return field("fe-room", t("Room"), room, model.adopted ? t("The room changes only the assignment, no address.")
      : t("A room in another address area gives all group addresses of this function new values."));
  }

  function objectNodes(s, model) {
    if (!model.pickRoles.length) return [];
    return [el("h2", { class: "panel-title", text: t("Which devices belong to it?") }),
      el("p", { class: "hint", text: t("Add or remove objects. A removed object only loses its link to the address of this role.") }),
      el("div", { class: "fn-roles" }, ...model.pickRoles.map((role) => shared().rolePicker(s, role)))];
  }

  function mainNodes(s, model) {
    const { field } = shared();
    const name = textInput(s, "fe-name", s.form.name, (value) => { s.form.name = value; }, F.NAME_MAX);
    s.parts.reason = el("p", { class: "hint", role: "status" });
    s.parts.preview = actionButton(t("Calculate preview"), () => shared().showPreview(s), "button button-primary");
    const form = el("form", { class: "fn-form", "aria-label": t("Change function") }, field("fe-name", t("Name of the function"), name), roomField(s, model),
      ...(model.adopted ? [adoptedRoles(model)] : model.roles.map((role) => roleFields(s, role))), ...objectNodes(s, model), s.parts.reason, s.parts.preview);
    form.addEventListener("submit", (event) => { event.preventDefault(); shared().showPreview(s); });
    const state = model.adopted ? t("adopted") : model.planned ? t("pending") : t("saved");
    return [el("div", { class: "view-title" }, el("h1", { text: t("Function: {name}", { name: model.name }) }), el("span", { class: `badge${model.planned ? " badge-warn" : ""}`, text: state }),
      model.unbound ? el("span", { class: "badge", text: t("without devices") }) : null),
      shared().backLink(model.roomId), el("p", { class: "view-intro", text: `${model.kindName} · ${model.room || t("without a room")}.` }),
      model.unbound ? el("p", { class: "note", text: t("This function has no devices yet. Its group address is reserved. Choose the objects below.") }) : null,
      el("p", {}, el("a", { href: `#focus/${encodeURIComponent(model.id)}`, text: t("View in focus") })), form, removal(s, model)];
  }

  function draw(s) {
    const V = shared();
    const unit = s.units.find((item) => item.id === s.arg);
    if (!unit) return V.paint(s, [V.title(), V.backLink(null), stateBox("info", t("This function does not exist (any more). Choose another one in the room."))]);
    const model = F.editModel(unit, s.model);
    s.form = F.editForm(model);
    s.problem = () => F.editProblem(s.form, model);
    s.ask = () => kit.api("functions.edit.preview", { params: { function_id: model.id }, body: F.editBody(s.form, model) });
    s.commit = () => commit(s, model);
    s.commitLabel = t("Apply change");
    s.readyText = model.planned ? t("The preview is ready. The planned function is replaced in the change list.")
      : t("The preview is ready. The saved function changes in the project at once, not on the bus.");
    V.paint(s, mainNodes(s, model));
    V.drawPreview(s);
    V.drawReason(s);
  }

  root.FunctionEditView = { draw };
}
