"use strict";

// DOM part of the editing panel of the device parameter view (#parameters/<device id>, board 2): the intents of the chosen channel
// ("Was soll dieser Kanal tun?"), the copy to other channels of the same kind and "In den Entwurf übernehmen". The pure part is
// parameters.js, the page is parameters-view.js (it creates the panel with ParameterActions.create and tells it the chosen channel
// and the tree groups). State lives in one object `act`, every function at module level gets it as first parameter.
// Proposals are computed by the server and only shown; "In den Entwurf übernehmen" stores the CONFIGURATION DRAFT through
// configuration.put. Nothing here calls a programming route or reaches the bus. Every async action has its own sequence counter
// (act.loads, act.proposals, act.saves); choosing another channel cancels all three, so a late answer never lands on the wrong channel.
// One block, not a wrapper function: strict mode keeps the names private and every function stays small.
{
  const root = window;
  const P = root.Parameters;
  const M = root.Matrix;
  const kit = root.Kit;
  const { el, t } = kit;
  const { actionButton, stateBox, setEnabled } = root.PanelView; // panel-view.js loads before this file
  const chooseChannel = () => t("Choose a channel in the tree to give it an intent or to use it as a template.");
  const proposalOnly = () => t("Proposals are only calculated. Nothing is saved until “Adopt into the draft”, nothing goes to the bus.");
  const noTargets = () => t("There are no other channels at this level.");
  const calculateText = () => t("Calculate proposal");
  const templateText = () => t("Use as template");
  const adoptText = () => t("Adopt into the draft");
  const savedToast = () => t("Saved in the draft.");
  let panels = 0; // unique ids for the radio and checkbox labels of each panel

  // --- intents ---

  function intentRadio(act, option, index) {
    const id = `params-intent-${act.id}-${index}`;
    const input = el("input", { type: "radio", name: `params-intent-${act.id}`, id, value: option.value });
    input.checked = option.checked;
    input.addEventListener("change", () => invalidate(act));
    return el("div", { class: "matrix-check" }, input, el("label", { for: id, text: option.label }));
  }

  function drawIntents(act, view) {
    const { intents } = act.parts;
    if (view.state === "error") return intents.replaceChildren(stateBox("error", view.message, () => loadIntents(act)));
    if (view.state === "empty") return intents.replaceChildren(el("h3", { text: view.legend }), stateBox("info", view.message));
    const group = el("fieldset", { class: "params-filter params-choices" }, el("legend", { text: view.legend }),
      view.hint ? el("p", { class: "hint", text: view.hint }) : "", ...view.options.map((option, index) => intentRadio(act, option, index)));
    intents.replaceChildren(group, actionButton(calculateText(), () => proposeIntent(act, view)));
  }

  async function loadIntents(act) {
    const token = act.loads.start();
    act.parts.intents.replaceChildren(kit.loadingState(t("Intents are loading …")));
    const answer = await kit.api("parameters.intents", { params: P.intentsUrlParams(act.deviceId, act.channel) });
    if (!act.loads.isCurrent(token) || !act.isCurrent()) return;
    if (!answer.ok) return act.parts.intents.replaceChildren(stateBox("error", P.failureText(answer), () => loadIntents(act)));
    drawIntents(act, P.intentView(answer.data));
  }

  function proposeIntent(act, view) {
    const checked = act.parts.intents.querySelector("input[type=radio]:checked");
    const option = checked ? view.options.find((candidate) => candidate.value === checked.value) : null;
    if (!option) return say(act, t("Please choose an intent first."));
    const body = P.intentRequest(act.channel, { parameter_id: view.parameterId, value: option.value });
    propose(act, () => kit.api("parameters.intent", { params: { address: act.deviceId }, body }));
  }

  // --- copy to other channels ---

  function targetBox(act, target, index) {
    const id = `params-copy-${act.id}-${index}`;
    const input = el("input", { type: "checkbox", id });
    input.checked = act.chosen.has(target.key);
    input.addEventListener("change", () => {
      if (input.checked) act.chosen.add(target.key);
      else act.chosen.delete(target.key);
      invalidate(act);
    });
    return el("div", { class: "matrix-check" }, input, el("label", { for: id, text: target.pathText }));
  }

  // Redraws only when the list of targets changed: a new search answer must not reset the boxes the user ticked.
  function drawTargets(act) {
    const targets = P.channelTargets(act.groups, act.channel);
    const key = targets.map((target) => target.key).join("|");
    if (key === act.targetKey && act.parts.copy.childElementCount) return;
    act.targetKey = key;
    if (!targets.length) return act.parts.copy.replaceChildren(el("h3", { class: "panel-title", text: templateText() }), el("p", { class: "hint", text: noTargets() }));
    const delays = el("input", { type: "checkbox", id: `params-delays-${act.id}` });
    delays.addEventListener("change", () => invalidate(act));
    const group = el("fieldset", { class: "params-filter params-choices" }, el("legend", { text: templateText() }),
      ...targets.map((target, index) => targetBox(act, target, index)));
    const options = el("div", { class: "matrix-check" }, delays, el("label", { for: delays.id, text: t("Also adopt delays") }));
    act.parts.copy.replaceChildren(group, options, actionButton(calculateText(),() => proposeCopy(act, targets, delays.checked)));
  }

  function proposeCopy(act, targets, includeDelays) {
    const chosen = targets.filter((target) => act.chosen.has(target.key)).map((target) => target.path);
    if (!chosen.length) return say(act, t("Please choose at least one target channel."));
    const body = P.copyRequest(act.channel, chosen, includeDelays);
    propose(act, () => kit.api("parameters.copy", { params: { address: act.deviceId }, body }));
  }

  // --- the objects of the channel ---

  function objectItem(item) {
    return el("li", {}, el("span", { class: "object-title", text: item.title }), el("span", { class: "hint", text: item.functionText ? `${item.functionText} · ${item.addressText}` : item.addressText }));
  }

  // "Objekte (automatisch)": what the product file shows in the channel under the current values, with the group addresses of the project.
  async function loadObjects(act) {
    const token = act.objectLoads.start();
    const answer = await kit.api("parameters.objects", { params: P.intentsUrlParams(act.deviceId, act.channel) });
    if (!act.objectLoads.isCurrent(token) || !act.isCurrent()) return;
    const host = act.parts.objects;
    if (!answer.ok) return host.replaceChildren(el("h3", { class: "panel-title", text: t("Objects (automatic)") }), stateBox("error", P.failureText(answer), () => loadObjects(act)));
    const view = P.objectsView(answer.data);
    if (view.state !== "ready") return host.replaceChildren(el("h3", { class: "panel-title", text: view.heading }), stateBox(view.state === "error" ? "error" : "info", view.message));
    host.replaceChildren(el("h3", { class: "panel-title", text: `${view.heading} · ${view.countText}` }), el("ul", { class: "params-objects" }, ...view.items.map(objectItem)),
      ...view.notes.map((text) => el("p", { class: "hint", text })));
  }

  // --- the proposal ---

  function say(act, text) {
    act.parts.status.textContent = text;
  }

  // An input changed: a computed (or pending) proposal no longer matches it and must not stay takeable.
  function invalidate(act) {
    const next = P.afterInputChange(act.view || (act.computing ? {} : null));
    act.proposals.cancel(); // a running save is not cancelled: the user confirmed it and the server stores it anyway
    act.computing = false;
    if (!next.clear) return;
    act.proposal = null;
    drawProposal(act, null);
    say(act, next.status);
  }

  function lines(items, className) {
    return items.length ? el("ul", { class: className }, ...items.map((item) => el("li", {}, el("span", { text: item.text }),
      item.mark ? el("span", { class: "params-badge", text: item.mark }) : ""))) : "";
  }

  function drawProposal(act, view) {
    act.view = view;
    setEnabled(act.parts.take, Boolean(view && view.canTake));
    if (!view) return act.parts.proposal.replaceChildren();
    say(act, view.state === "error" ? "" : t("{heading} calculated.", { heading: view.heading }));
    if (view.state === "error") return act.parts.proposal.replaceChildren(stateBox("error", view.message));
    const notes = view.notes.map((text) => el("p", { class: "hint", text }));
    const kept = view.kept.length ? [el("p", { class: "params-label", text: view.keptNote }), lines(view.kept, "params-kept")] : [];
    const removed = view.removed.length ? [el("p", { class: "params-label", text: t("Removed from the draft:") }), lines(view.removed, "params-removed")] : [];
    const skipped = view.skipped.length ? [el("p", { class: "params-label", text: t("Not adopted:") }), lines(view.skipped, "params-skipped")] : [];
    const body = view.state === "empty" ? [el("p", { text: view.message })] : [el("h3", { text: view.heading }), lines(view.changes, "params-changes")];
    act.parts.proposal.replaceChildren(...body, ...kept, ...removed, ...skipped, ...notes);
  }

  async function propose(act, send) {
    const token = act.proposals.start();
    act.saves.cancel();
    drawProposal(act, null);
    say(act, t("Proposal is being calculated …"));
    act.computing = true;
    const answer = await send();
    if (act.proposals.isCurrent(token)) act.computing = false;
    if (!act.proposals.isCurrent(token) || !act.isCurrent()) return;
    if (!answer.ok) {
      say(act, "");
      return act.parts.proposal.replaceChildren(stateBox("error", P.failureText(answer)));
    }
    act.proposal = answer.data;
    drawProposal(act, P.proposalView(answer.data));
  }

  // --- into the configuration draft ---

  // The saved draft (configuration.get) without the values the proposal removes, plus its values and the saved download options,
  // under the PROPOSAL's fingerprint. Not sent when the state changed since the proposal or a retained draft is pending (takePlan).
  async function saveDraft(act, proposal) {
    const current = await kit.api("configuration.get", { params: { address: act.deviceId } });
    if (!current.ok) return current;
    const plan = P.takePlan(current.data, proposal);
    if (!plan.ok) return { ok: false, status: 0, error: { message: plan.message, fields: [] }, clear: plan.clear };
    return kit.api("configuration.put", { params: { address: act.deviceId }, body: plan.body });
  }

  // The saved text stays even when the new search removes the channel (e.g. "not active"): the panel then shows it with the hint.
  // The take button loses its use, so the focus moves to the panel heading instead of dropping to the page start.
  function saved(act) {
    act.proposal = null;
    act.notice = P.savedText();
    drawProposal(act, null);
    say(act, act.notice);
    kit.toast(savedToast(), "ok");
    act.parts.title.focus();
    act.onSaved();
    loadIntents(act);
    loadObjects(act);
  }

  async function takeIntoDraft(act) {
    if (!act.view || !act.view.canTake || act.saving) return;
    const token = act.saves.start();
    act.saving = true;
    setEnabled(act.parts.take, false);
    say(act, t("Saving in the draft …"));
    try {
      const answer = await saveDraft(act, act.proposal);
      if (!act.saves.isCurrent(token) || !act.isCurrent()) return;
      if (answer.ok) return saved(act);
      say(act, "");
      if (answer.clear) act.proposal = null;
      act.parts.proposal.replaceChildren(stateBox("error", P.draftFailureText(answer), () => reload(act)));
    } finally {
      act.saving = false;
    }
  }

  // "Erneut laden" after a refused save: the proposal is stale, the page asks the server again.
  function reload(act) {
    act.proposal = null;
    drawProposal(act, null);
    say(act, "");
    act.onSaved();
    loadIntents(act);
  }

  // --- the panel ---

  function buildParts(act) {
    const status = el("p", { class: "params-status", role: "status", "aria-live": "polite" });
    const take = actionButton(adoptText(), () => takeIntoDraft(act), "button button-primary");
    const parts = { title: el("h2", { class: "panel-title", id: `params-actions-title-${act.id}`, tabindex: "-1" }), intents: el("div", { class: "params-intents" }),
      copy: el("div", { class: "params-copy" }), proposal: el("div", { class: "params-proposal" }), objects: el("div", { class: "params-objects-host" }), status, take };
    parts.body = el("div", { class: "params-actions-body" }, el("p", { class: "hint", text: proposalOnly() }), parts.intents, parts.copy, status,
      parts.proposal, take, parts.objects);
    parts.notice = el("p", { class: "params-status", role: "status", "aria-live": "polite" });
    parts.empty = el("div", {}, parts.notice, el("p", { class: "hint", text: chooseChannel() }));
    act.node = el("section", { class: "params-actions", "aria-labelledby": parts.title.id }, parts.title, parts.empty);
    return parts;
  }

  // A new channel cancels every pending answer and starts again; the root of the tree (no channel) shows only the hint.
  function setChannel(act, channel, groups) {
    for (const sequence of [act.loads, act.proposals, act.saves, act.objectLoads]) sequence.cancel();
    Object.assign(act, { channel: Array.isArray(channel) ? channel : [], groups, chosen: new Set(), targetKey: null, proposal: null, computing: false });
    act.parts.copy.replaceChildren();
    drawProposal(act, null);
    say(act, "");
    const labels = P.groupLabels(groups, act.channel); // the channel holds ids, the title shows its text
    act.parts.title.textContent = act.channel.length ? t("What should “{label}” do?", { label: labels[labels.length - 1] }) : t("Edit channel");
    const hadFocus = act.node.contains(document.activeElement);
    act.node.replaceChildren(act.parts.title, act.channel.length ? act.parts.body : act.parts.empty);
    if (hadFocus) act.parts.title.focus(); // the redraw removed the focused element: keep the keyboard inside the panel
    act.parts.notice.textContent = act.channel.length ? "" : act.notice || "";
    act.notice = act.channel.length ? null : act.notice;
    if (!act.channel.length) return;
    act.parts.objects.replaceChildren();
    drawTargets(act);
    loadIntents(act);
    loadObjects(act);
  }

  function setGroups(act, groups) {
    act.groups = groups;
    if (act.channel.length) drawTargets(act);
  }

  // config: {deviceId, isCurrent() (the page is still shown), onSaved() (the page searches again: "Entwurf" labels appear)}.
  function create(config) {
    panels += 1;
    const act = { id: panels, deviceId: config.deviceId, isCurrent: config.isCurrent, onSaved: config.onSaved, channel: [], groups: [],
      chosen: new Set(), targetKey: null, proposal: null, view: null, saving: false, notice: null, computing: false,
      loads: M.createSequence(), proposals: M.createSequence(), saves: M.createSequence(), objectLoads: M.createSequence() };
    act.parts = buildParts(act);
    setChannel(act, [], []);
    return { node: act.node, setChannel: (channel, groups) => setChannel(act, channel, groups), setGroups: (groups) => setGroups(act, groups) };
  }

  root.ParameterActions = { create };
}
