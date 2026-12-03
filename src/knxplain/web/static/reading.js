"use strict";

// Pure part of the reading age of the device parameter view (#parameters/<device id>): the view model of `reading_age` from
// configuration.get (readingAgeView), the source text of a parameter row (sourceLine), the outcome of "Neu auslesen und Entwurf
// prüfen" from the answer of configuration.read (readOutcome) and the request and failure texts of that call. The gate of the
// change bar is Kit.setTransferGate; the refusal itself stays with the server. No DOM, no server call. Every function never
// throws and the file also loads in Node (`require`). The DOM part is reading-view.js.
{
  const { t, tPlural, locale } = typeof module === "object" && module.exports ? require("./translate.js") : globalThis.Translate;
  const isText = (value) => typeof value === "string" && value.trim() !== "";
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const textList = (value) => (Array.isArray(value) ? value.filter(isText).map((text) => text.trim()) : []);
  const BLOCKING = new Set(["stale", "missing", "invalid"]);
  const KNOWN_STATES = new Set(["fresh", ...BLOCKING]);
  const HOURS_PER_DAY = 24;
  const SHOW_DAYS_FROM = 48; // from this many hours on the age is given in days
  const gateReason = () => t("Reading too old for the bus");
  const readAction = () => t("Read again and check the draft");
  const stateTexts = () => ({
    missing: t("There is no stored reading of the device. Read it before writing."),
    invalid: t("The time of the reading is invalid. Read again before writing."),
    unknown: t("The age of the reading is not known."),
  });

  // --- age of the reading ---

  // "11/17/2026, 14:03" in the locale of the page ("17.11.2026, 14:03 Uhr" in German) in the zone of the browser (or `zone`, for
  // tests). Empty text for anything that is no time. The word "Uhr" belongs to the German text "{time}".
  function formatTime(iso, zone) {
    const date = isText(iso) ? new Date(iso) : null;
    if (!date || Number.isNaN(date.getTime())) return "";
    const options = { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false, ...(zone ? { timeZone: zone } : {}) };
    try { return t("{time}", { time: new Intl.DateTimeFormat(locale(), options).format(date) }); } catch { return ""; }
  }

  function ageText(hours) {
    if (typeof hours !== "number" || !Number.isFinite(hours) || hours < 0) return "";
    if (hours < 1) return t("less than 1 h ago");
    if (hours < SHOW_DAYS_FROM) return t("{hours} h ago", { hours: Math.floor(hours) });
    return t("{days} days ago", { days: Math.floor(hours / HOURS_PER_DAY) }); // 2 days at least: no singular needed
  }

  function stateOf(value) {
    return isObject(value) && KNOWN_STATES.has(value.state) ? value.state : "unknown";
  }

  function statusLine(state, time, age) {
    const when = time && age ? `${time} (${age})` : time || age;
    if (state === "fresh") return time ? t("Read from the device on {when}", { when }) : t("Read from the device {when}", { when: age || t("(time unknown)") });
    if (state === "stale") return t("Reading from {when}. It is older than 24 hours: read again before writing.", { when: time ? when : age || t("an unknown time") });
    return stateTexts()[state];
  }

  // The reading age of configuration.get as texts. `blocked`: the gate of the change bar is closed (transfer_allowed is false, or a
  // state that never allows a transfer comes without that field). An unknown state or a missing object is neutral: not blocked, the
  // server decides. `deviceSource` is the source text of a row with a device value ("Gerät gelesen am ..."). Never throws.
  function readingAgeView(readingAge, zone) {
    const data = isObject(readingAge) ? readingAge : {};
    const state = stateOf(data);
    const time = formatTime(data.captured_at, zone);
    const blocked = data.transfer_allowed === false || (BLOCKING.has(state) && data.transfer_allowed !== true);
    return { state, text: statusLine(state, time, ageText(data.age_hours)), blocked, allowed: !blocked, reason: blocked ? gateReason() : "",
      deviceSource: time ? t("Read from the device on {when}", { when: time }) : "", readAction: readAction() };
  }

  // The source text of a row (hit view of parameters.js): the device value carries the time of the reading when it is known.
  function sourceLine(hit, reading) {
    const view = isObject(hit) ? hit : {};
    const source = isObject(reading) && isText(reading.deviceSource) ? reading.deviceSource : "";
    const fromDevice = view.source === "gerät"; // i18n-ok: source word "gerät" of the server
    return fromDevice && source ? source : typeof view.sourceText === "string" ? view.sourceText : "";
  }

  // --- outcome of the new reading ---

  const noDraft = () => t("There was no draft to check.");
  const brokenText = () => t("The reading is complete, but the result could not be read. Please reload the page.");
  const outcomeLabels = () => ({ fulfilled: t("fulfilled"), open: t("stays open"), dropped: t("dropped"), info: "" });

  // The kind of each note about the parameter draft, from draft_outcomes of the server ({kind, text}): fulfilled (the device shows
  // the values already), open or dropped. The text is never read for it. Any other note is "info" and is shown as it is.
  const KINDS = new Set(["fulfilled", "open", "dropped"]);
  function noteKinds(outcomes) {
    const kinds = new Map();
    for (const outcome of Array.isArray(outcomes) ? outcomes : []) {
      if (isObject(outcome) && isText(outcome.text) && KINDS.has(outcome.kind)) kinds.set(outcome.text, outcome.kind);
    }
    return kinds;
  }

  function countText(lines) {
    const count = (kind) => lines.filter((line) => line.kind === kind).length;
    const parts = [[count("fulfilled"), t("{count} fulfilled", { count: count("fulfilled") })], [count("open"), t("{count} stays open", { count: count("open") })],
      [count("dropped"), t("{count} dropped", { count: count("dropped") })]];
    const drafts = parts.filter(([number]) => number > 0).map(([, text]) => text);
    return drafts.length ? t("Drafts: {counts}", { counts: drafts.join(", ") }) : noDraft();
  }

  const brokenOutcome = () => ({ state: "error", message: brokenText(), lines: [], summary: "", droppedText: "" });

  // View model of the answer of configuration.read: one line per note ({kind, label, text}), a summary and the number of plans of
  // the change bar that no longer apply. state: "ready" | "error". Never throws.
  function readOutcome(payload) {
    if (!isObject(payload) || payload.saved !== true) return brokenOutcome();
    const labels = outcomeLabels();
    const kinds = noteKinds(payload.draft_outcomes);
    const lines = textList(payload.object_changes).map((text) => {
      const kind = kinds.get(text) ?? "info";
      return { kind, label: labels[kind], text };
    });
    const dropped = textList(payload.dropped_plans).length;
    return { state: "ready", message: "", lines, summary: countText(lines), droppedText: dropped ? tPlural("{count} change of the change bar no longer applies after the new reading.",
      "{count} changes of the change bar no longer apply after the new reading.", dropped) : "" };
  }

  // --- request and failure ---

  const readRequest = (fingerprint) => ({ fingerprint: isText(fingerprint) ? fingerprint : "" });

  // Text of a failed call of configuration.read or configuration.get (the error text of Kit.api comes from the server). Never empty.
  function readFailureText(result) {
    const message = isObject(result) && isObject(result.error) && isText(result.error.message) ? result.error.message.trim() : "";
    return message || t("The reading failed. The previous reading stays.");
  }

  const reading = { readingAgeView, sourceLine, readOutcome, readRequest, readFailureText, formatTime, ageText, readAction };
  if (typeof module === "object" && module.exports) module.exports = reading;
  else globalThis.Reading = reading;
}
