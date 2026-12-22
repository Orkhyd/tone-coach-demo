"use strict";

const duelConfig = {
  storeKey: "tonestudio.duels",
  empty: "Contrast duels arrive with the Tower curriculum update.",
};

const duelOutcomes = {
  apart: { headline: "kept apart", mark: "分", pill: "kept apart", mastery: "great", rank: 2 },
  unclear: { headline: "unclear", mark: "疑", pill: "unclear", mastery: "close", rank: 1 },
  blurred: { headline: "blurred together", mark: "混", pill: "blurred", mastery: "off", rank: 0 },
};

const duelRuntime = {
  duel: null,
  itemA: null,
  itemB: null,
  phase: "off",
  resultA: null,
  resultB: null,
  verdict: null,
  onComplete: null,
};

function duelsInit() {
  els.stage.dataset.duel = "off";
  els.listDuels.addEventListener("click", duelsOnRowClick);
  els.duelStage.addEventListener("click", duelOnStageClick);
  onHook("analysis", duelOnAnalysis);
  onHook("select", duelOnSelect);
  onHook("curriculum", duelsRender);
}

function duelActive() {
  return duelRuntime.phase !== "off";
}

function duelRecords() {
  const records = readStore(duelConfig.storeKey, {});
  return records && typeof records === "object" ? records : {};
}

function duelRecordOutcome(duelId, outcome) {
  const records = duelRecords();
  const previous = records[duelId];
  const previousRank = previous && duelOutcomes[previous.best] ? duelOutcomes[previous.best].rank : -1;
  records[duelId] = {
    best: previousRank > duelOutcomes[outcome].rank ? previous.best : outcome,
    last: outcome,
    attempts: (previous && Number.isFinite(previous.attempts) ? previous.attempts : 0) + 1,
  };
  writeStore(duelConfig.storeKey, records);
}

function duelWordLabel(item) {
  return item.hanzi || spokenPinyin(item);
}

function duelWordMarkup(item) {
  return `<span class="duel-row-word">${toneBlocks(item.syllables, { shape: true, pinyin: true, className: "duel-row-han" })}</span>`;
}

function duelsRowMarkup(duel) {
  const itemA = state.byId.get(duel.item_a_id);
  const itemB = state.byId.get(duel.item_b_id);
  if (!itemA || !itemB) return "";
  const record = duelRecords()[duel.id];
  const outcome = record && duelOutcomes[record.best] ? duelOutcomes[record.best] : null;
  const current = duelActive() && duelRuntime.duel && duelRuntime.duel.id === duel.id;
  const best = outcome ? `best contrast: ${outcome.pill}` : "not tried yet";
  const label = `${duelWordLabel(itemA)} ${spokenPinyin(itemA)} versus ${duelWordLabel(itemB)} ${spokenPinyin(itemB)}. ${duel.note || ""} ${best}`;
  return `<li><button class="drill-row duel-row" type="button" data-duel-id="${escapeHtml(duel.id)}" data-current="${Boolean(current)}" aria-label="${escapeHtml(label)}">
    <span class="duel-row-words">
      ${duelWordMarkup(itemA)}
      ${duelWordMarkup(itemB)}
    </span>
    <span class="mastery-pill duel-pill" data-mastery="${outcome ? outcome.mastery : "untried"}">${outcome ? outcome.pill : "—"}</span>
    <span class="drill-row-gloss duel-row-note">${escapeHtml(duel.note || "")}</span>
  </button></li>`;
}

function duelsRender() {
  const duels = state.duels || [];
  if (!duels.length) {
    els.listDuels.innerHTML = `<li><p class="panel-hint">${escapeHtml(duelConfig.empty)}</p></li>`;
    return;
  }
  els.listDuels.innerHTML = duels.map(duelsRowMarkup).join("");
}

function duelsOnRowClick(event) {
  const row = event.target.closest("[data-duel-id]");
  if (!row) return;
  const duel = (state.duels || []).find((candidate) => candidate.id === row.dataset.duelId);
  if (!duel) return;
  duelStart(duel);
  if (duelActive()) revealStage();
}

function duelStart(duel, { onComplete } = {}) {
  const itemA = duel ? state.byId.get(duel.item_a_id) : null;
  const itemB = duel ? state.byId.get(duel.item_b_id) : null;
  if (!itemA || !itemB || take.session || take.pending) return;
  if (typeof blindActive === "function" && blindActive() && !onComplete && typeof blindStop === "function") blindStop();
  duelRuntime.duel = duel;
  duelRuntime.itemA = itemA;
  duelRuntime.itemB = itemB;
  duelRuntime.resultA = null;
  duelRuntime.resultB = null;
  duelRuntime.verdict = null;
  duelRuntime.onComplete = typeof onComplete === "function" ? onComplete : null;
  duelRuntime.phase = "a";
  els.stage.dataset.duel = "a";
  els.duelStage.hidden = false;
  duelRenderFrame();
  duelRenderBody();
  selectItem(itemA);
  duelsRender();
}

function duelStop() {
  const wasActive = duelActive();
  duelRuntime.duel = null;
  duelRuntime.itemA = null;
  duelRuntime.itemB = null;
  duelRuntime.resultA = null;
  duelRuntime.resultB = null;
  duelRuntime.verdict = null;
  duelRuntime.onComplete = null;
  duelRuntime.phase = "off";
  els.stage.dataset.duel = "off";
  els.duelStage.hidden = true;
  els.duelStage.innerHTML = "";
  if (wasActive) {
    renderScope();
    duelsRender();
  }
}

function duelOnSelect({ item }) {
  if (!duelActive()) return;
  if (item === duelRuntime.itemA || item === duelRuntime.itemB) return;
  duelStop();
}

function duelOnAnalysis({ item, result, custom }) {
  if (custom || !result) return;
  if (duelRuntime.phase === "a" && item === duelRuntime.itemA) {
    duelRuntime.resultA = result;
    duelRuntime.phase = "b";
    els.stage.dataset.duel = "b";
    duelRenderBody();
    selectItem(duelRuntime.itemB);
    return;
  }
  if (duelRuntime.phase === "b" && item === duelRuntime.itemB) {
    duelRuntime.resultB = result;
    duelRuntime.verdict = duelVerdictFor(duelRuntime.itemA, duelRuntime.itemB, duelRuntime.resultA, result);
    duelRuntime.phase = "done";
    els.stage.dataset.duel = "done";
    duelRecordOutcome(duelRuntime.duel.id, duelRuntime.verdict.outcome);
    duelRenderBody();
    renderScope();
    duelsRender();
    const summary = {
      duel: duelRuntime.duel,
      resultA: duelRuntime.resultA,
      resultB: result,
      verdict: duelRuntime.verdict,
    };
    const callback = duelRuntime.onComplete;
    if (callback) callback(summary);
  }
}

function duelOnStageClick(event) {
  const button = event.target.closest("[data-duel-action]");
  if (!button) return;
  const action = button.dataset.duelAction;
  const { duel, onComplete } = duelRuntime;
  if (action === "exit") {
    duelStop();
    return;
  }
  if (action === "again" && duel) {
    duelStart(duel, { onComplete });
    els.record.focus({ preventScroll: true });
    return;
  }
  if (action === "next" && duel) {
    const duels = state.duels || [];
    const next = duels[(duels.indexOf(duel) + 1) % duels.length];
    if (next) {
      duelStart(next);
      els.record.focus({ preventScroll: true });
    }
  }
}

function duelToneText(tone) {
  return tone ? `T${tone}` : "no clear tone";
}

function duelPositionClause(position, labelA, labelB) {
  const { a, b, status, driftA, driftB } = position;
  if (status === "blurred") {
    const clauses = [];
    if (driftA) clauses.push(`your ${labelA} ${a.pinyin_spoken} drifted toward the T${b.expected_tone} of ${b.hanzi || labelB}`);
    if (driftB) clauses.push(`your ${labelB} ${b.pinyin_spoken} drifted toward the T${a.expected_tone} of ${a.hanzi || labelA}`);
    return clauses.join(" and ");
  }
  return `your ${labelA} ${a.pinyin_spoken} was heard as ${duelToneText(a.detected_tone)} and your ${labelB} ${b.pinyin_spoken} as ${duelToneText(b.detected_tone)}`;
}

function duelVerdictFor(itemA, itemB, resultA, resultB) {
  const syllablesA = Array.isArray(resultA.syllables) ? resultA.syllables : [];
  const syllablesB = Array.isArray(resultB.syllables) ? resultB.syllables : [];
  const labelA = duelWordLabel(itemA);
  const labelB = duelWordLabel(itemB);
  const positions = [];
  for (let index = 0; index < Math.min(syllablesA.length, syllablesB.length); index += 1) {
    const a = syllablesA[index];
    const b = syllablesB[index];
    if (a.expected_tone === b.expected_tone) continue;
    const keptA = a.detected_tone === a.expected_tone;
    const keptB = b.detected_tone === b.expected_tone;
    const driftA = !keptA && a.detected_tone === b.expected_tone;
    const driftB = !keptB && b.detected_tone === a.expected_tone;
    let status = "unclear";
    if (keptA && keptB) status = "apart";
    else if (driftA || driftB) status = "blurred";
    positions.push({ index, a, b, status, driftA, driftB });
  }
  let outcome = "unclear";
  if (positions.length && positions.every((position) => position.status === "apart")) outcome = "apart";
  else if (positions.some((position) => position.status === "blurred")) outcome = "blurred";
  const reported = outcome === "apart" ? positions : positions.filter((position) => position.status !== "apart");
  let sentence = "These two words share every tone, so there is nothing to keep apart.";
  if (outcome === "apart") {
    const tonesA = positions.map((position) => `T${position.a.expected_tone}`).join(" ");
    const tonesB = positions.map((position) => `T${position.b.expected_tone}`).join(" ");
    sentence = `Your ${labelA} stayed ${tonesA} and your ${labelB} stayed ${tonesB}: two distinct shapes.`;
  } else if (reported.length) {
    const joined = reported.map((position) => duelPositionClause(position, labelA, labelB)).join("; ");
    sentence = `${joined.charAt(0).toUpperCase()}${joined.slice(1)}.`;
  }
  return {
    separated: outcome === "apart",
    outcome,
    headline: duelOutcomes[outcome].headline,
    sentence,
    positions: positions.map((position) => ({ index: position.index, status: position.status })),
    scoreA: Math.round(resultA.overall_score ?? 0),
    scoreB: Math.round(resultB.overall_score ?? 0),
  };
}

function duelRoles() {
  if (duelRuntime.phase === "a") return { a: "active", b: "upcoming" };
  if (duelRuntime.phase === "b") return { a: "taken", b: "active" };
  return { a: "taken", b: "taken" };
}

function duelRoleLegend(role, item) {
  if (role === "active") return `Now say ${duelWordLabel(item)}`;
  if (role === "upcoming") return `Then say ${duelWordLabel(item)}`;
  return `You said ${duelWordLabel(item)}`;
}

function duelGroups(currentModel) {
  if (!duelActive()) return null;
  const { itemA, itemB, resultA, resultB } = duelRuntime;
  if (state.current !== itemA && state.current !== itemB) return null;
  const roles = duelRoles();
  const words = [
    { item: itemA, result: resultA, role: roles.a },
    { item: itemB, result: resultB, role: roles.b },
  ];
  return words.map(({ item, result, role }) => {
    const active = item === state.current;
    return { model: active ? currentModel : buildScopeModel({ item, analysis: result }), active, dim: role === "upcoming" };
  });
}

function duelHeardMarkup(result) {
  if (!result) return "";
  const tones = (result.syllables || []).map((syllable) => {
    if (syllable.unsure || !syllable.detected_tone) return `<span class="duel-heard-tone">unclear</span>`;
    return `<span class="duel-heard-tone">${toneLetter(syllable.detected_tone, "canonical", "tone-letter duel-letter")}<span class="duel-heard-name">${escapeHtml(fieldName(syllable.detected_tone))}</span></span>`;
  }).join("");
  return `<span class="duel-heard"><span>heard</span>${tones}</span>`;
}

function duelBeatMarkup(which, item, result, role) {
  return `<div class="duel-beat" data-beat="${which}" data-role="${role}" data-size="${item.syllables.length}">
    <span class="duel-beat-role" lang="en">${escapeHtml(duelRoleLegend(role, item))}</span>
    ${duelHeardMarkup(result)}
  </div>`;
}

function duelVerdictMarkup() {
  const { verdict, itemA, itemB } = duelRuntime;
  if (!verdict) return "";
  const outcome = duelOutcomes[verdict.outcome];
  return `<div class="duel-verdict-line" data-outcome="${verdict.outcome}">
    <span class="duel-seal" lang="zh-Hans" aria-hidden="true">${outcome.mark}</span>
    <div class="duel-verdict-text">
      <p class="duel-verdict-headline">${escapeHtml(outcome.headline)}</p>
      <p class="duel-verdict-sentence">${escapeHtml(verdict.sentence)}</p>
    </div>
    <dl class="duel-verdict-scores">
      <div><dt lang="zh-Hans">${escapeHtml(duelWordLabel(itemA))}</dt><dd data-status="${statusForScore(verdict.scoreA)}">${verdict.scoreA}</dd></div>
      <div><dt lang="zh-Hans">${escapeHtml(duelWordLabel(itemB))}</dt><dd data-status="${statusForScore(verdict.scoreB)}">${verdict.scoreB}</dd></div>
    </dl>
  </div>`;
}

function duelActionsMarkup() {
  const next = (state.duels || []).length > 1 && !duelRuntime.onComplete
    ? `<button class="key" type="button" data-duel-action="next"><span>Next duel</span></button>`
    : "";
  return `<button class="key" type="button" data-duel-action="again"><svg class="icon" aria-hidden="true"><use href="#icon-replay"/></svg><span>Again</span></button>${next}`;
}

function duelRenderFrame() {
  const { itemA, itemB } = duelRuntime;
  const labelA = duelWordLabel(itemA);
  const labelB = duelWordLabel(itemB);
  els.duelStage.setAttribute("aria-label", `Contrast duel: ${labelA} versus ${labelB}`);
  els.duelStage.innerHTML = `<header class="duel-head">
    <h2 class="duel-title" lang="zh-Hans"><span>${escapeHtml(labelA)}</span><svg class="icon duel-title-mark" aria-hidden="true"><use href="#icon-duel"/></svg><span>${escapeHtml(labelB)}</span></h2>
    <button class="key key-small key-ghost" type="button" data-duel-action="exit">Exit duel</button>
  </header>
  <div class="duel-outcome"><div class="duel-verdict" data-slot="verdict" role="status"></div><div class="duel-actions" data-slot="actions"></div></div>
  <div class="duel-beats" data-slot="beats"></div>`;
}

function duelSlot(name) {
  return els.duelStage.querySelector(`[data-slot="${name}"]`);
}

function duelRenderBody() {
  const { itemA, itemB, resultA, resultB, phase } = duelRuntime;
  if (!itemA || !itemB) return;
  const roles = duelRoles();
  const beats = duelSlot("beats");
  const verdict = duelSlot("verdict");
  const actions = duelSlot("actions");
  if (beats) beats.innerHTML = duelBeatMarkup("a", itemA, resultA, roles.a) + duelBeatMarkup("b", itemB, resultB, roles.b);
  if (verdict) verdict.innerHTML = phase === "done" ? duelVerdictMarkup() : "";
  if (actions) actions.innerHTML = phase === "done" ? duelActionsMarkup() : "";
}
