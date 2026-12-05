"use strict";

const duelConfig = {
  storeKey: "tonestudio.duels",
  empty: "Contrast duels arrive with the Tower curriculum update.",
  width: 200,
  height: 88,
  pad: 8,
  low: 0.5,
  high: 5.5,
  halfWidth: 0.5,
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

function duelLetters(syllable) {
  return toneLetterSvg(syllable.spoken_tone, syllable.tone_variant, "tone-letter duel-letter");
}

function duelSayMarkup(item) {
  return item.syllables.map((syllable) => `<span class="duel-syl">${duelLetters(syllable)}<span>${escapeHtml(syllable.pinyin_spoken)}</span></span>`).join("");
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
      <span class="duel-row-word"><span class="duel-row-han" lang="zh-Hans">${escapeHtml(itemA.hanzi)}</span><span class="duel-say">${duelSayMarkup(itemA)}</span></span>
      <span class="duel-row-vs" aria-hidden="true"><svg class="icon"><use href="#icon-duel"/></svg></span>
      <span class="duel-row-word"><span class="duel-row-han" lang="zh-Hans">${escapeHtml(itemB.hanzi)}</span><span class="duel-say">${duelSayMarkup(itemB)}</span></span>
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
  if (duelActive() && stackedLayoutQuery.matches) {
    els.stage.scrollIntoView({ behavior: reduceMotionQuery.matches ? "auto" : "smooth", block: "start" });
  }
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
  if (wasActive) duelsRender();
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
  if (role === "active") return `now: say ${duelWordLabel(item)}`;
  if (role === "upcoming") return `then: ${duelWordLabel(item)}`;
  return "your take";
}

function duelY(chao) {
  const { height, pad, low, high } = duelConfig;
  const level = Math.min(high + 0.3, Math.max(low - 0.3, chao));
  return pad + ((high - level) / (high - low)) * (height - pad * 2);
}

function duelX(norm, view) {
  const span = view.end - view.start;
  return span > 0 ? ((norm - view.start) / span) * duelConfig.width : 0;
}

function duelPath(points) {
  return points.map((point, index) => `${index ? "L" : "M"}${point[0].toFixed(1)} ${point[1].toFixed(1)}`).join("");
}

function duelEvenSpans(count) {
  const margin = 0.06;
  const gap = count > 1 ? 0.05 : 0;
  const width = (1 - margin * 2 - gap * (count - 1)) / count;
  return Array.from({ length: count }, (_, index) => {
    const start = margin + index * (width + gap);
    return { start, end: start + width };
  });
}

function duelResultSpans(result) {
  const spans = result.syllable_spans_norm;
  if (Array.isArray(spans) && spans.length === result.syllables.length) return spans;
  const points = result.contour_points || [];
  const total = Math.max(...points.map((point) => point.t ?? 0), ...result.syllables.map((syllable) => syllable.end_s ?? 0), 1e-6);
  return result.syllables.map((syllable) => ({ start: (syllable.start_s ?? 0) / total, end: (syllable.end_s ?? 0) / total }));
}

function duelNormalizedPoints(points) {
  if (!Array.isArray(points) || !points.length) return [];
  const maxT = Math.max(...points.map((point) => point.t ?? 0));
  const scale = maxT > 1.0001 ? maxT : 1;
  return points.map((point) => ({
    x: (point.t ?? 0) / scale,
    chao: Number.isFinite(point.chao) ? point.chao : null,
  }));
}

function duelViewAround(spans) {
  if (!spans.length) return { start: 0, end: 1 };
  const start = Math.min(...spans.map((span) => span.start));
  const end = Math.max(...spans.map((span) => span.end));
  const pad = Math.max(0.04, (end - start) * 0.06);
  return { start: Math.max(0, start - pad), end: Math.min(1, end + pad) };
}

function duelBeatModel(item, result) {
  if (result && Array.isArray(result.syllables) && result.syllables.length) {
    const spans = duelResultSpans(result);
    const syllables = result.syllables.map((syllable, index) => ({
      span: spans[index],
      status: syllable.status || statusForScore(syllable.score ?? 0),
      target: Array.isArray(syllable.target_chao) && syllable.target_chao.length
        ? syllable.target_chao
        : targetCurve(syllable.expected_tone, syllable.tone_variant, result.syllables[index - 1]?.expected_tone),
    }));
    return { syllables, voice: duelNormalizedPoints(result.contour_points), view: duelViewAround(spans) };
  }
  const spans = duelEvenSpans(item.syllables.length);
  const syllables = item.syllables.map((syllable, index) => ({
    span: spans[index],
    status: null,
    target: targetCurve(syllable.spoken_tone, syllable.tone_variant, item.syllables[index - 1]?.spoken_tone),
  }));
  return { syllables, voice: [], view: { start: 0, end: 1 } };
}

function duelStrokeSegments(model) {
  const segments = [];
  let current = null;
  let previous = null;
  model.voice.forEach((point) => {
    if (point.chao === null) {
      current = null;
      previous = null;
      return;
    }
    const index = model.syllables.findIndex((syllable) => point.x >= syllable.span.start && point.x <= syllable.span.end);
    if (!current || current.index !== index) {
      current = { index, status: index >= 0 ? model.syllables[index].status || "close" : "between", points: previous ? [previous] : [] };
      segments.push(current);
    }
    current.points.push(point);
    previous = point;
  });
  return segments.filter((segment) => segment.points.length > 1);
}

function duelCorridorMarkup(syllable, view) {
  const x0 = duelX(syllable.span.start, view);
  const x1 = duelX(syllable.span.end, view);
  const target = syllable.target;
  const step = (x1 - x0) / Math.max(1, target.length - 1);
  const upper = target.map((chao, index) => [x0 + index * step, duelY(chao + duelConfig.halfWidth)]);
  const lower = target.map((chao, index) => [x0 + index * step, duelY(chao - duelConfig.halfWidth)]).reverse();
  return `<path class="duel-corridor" d="${duelPath([...upper, ...lower])}Z"/>`;
}

function duelStoneMarkup(which, item, result) {
  const { width, height } = duelConfig;
  const model = duelBeatModel(item, result);
  const clip = `duel-clip-${which}`;
  const lines = [5, 4, 3, 2, 1].map((level) => {
    const y = duelY(level).toFixed(1);
    return `<line class="duel-staff" x1="0" x2="${width}" y1="${y}" y2="${y}"/>`;
  }).join("");
  const corridors = model.syllables.map((syllable) => duelCorridorMarkup(syllable, model.view)).join("");
  const strokes = duelStrokeSegments(model).map((segment) => {
    const path = duelPath(segment.points.map((point) => [duelX(point.x, model.view), duelY(point.chao)]));
    return `<path class="duel-stroke" data-status="${escapeHtml(segment.status)}" d="${path}"/>`;
  }).join("");
  const label = result
    ? `Your pitch for ${duelWordLabel(item)} over its target corridors, score ${Math.round(result.overall_score ?? 0)} of 100.`
    : `Target pitch corridors for ${duelWordLabel(item)}.`;
  return `<svg class="duel-stone" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="${escapeHtml(label)}"><defs><clipPath id="${clip}"><rect x="0" y="0" width="${width}" height="${height}"/></clipPath></defs>${lines}<g clip-path="url(#${clip})">${corridors}${strokes}</g></svg>`;
}

function duelHeardMarkup(result) {
  const tones = (result.syllables || []).map((syllable) => {
    if (syllable.unsure) return `<span class="duel-heard-tone" data-match="unclear">unclear</span>`;
    if (!syllable.detected_tone) return `<span class="duel-heard-tone" data-match="false">unclear</span>`;
    const match = syllable.detected_tone === syllable.expected_tone;
    return `<span class="duel-heard-tone" data-match="${match}">${toneLetterSvg(syllable.detected_tone, "canonical", "tone-letter duel-letter")}T${syllable.detected_tone}</span>`;
  }).join("");
  return `${tones}<span class="duel-heard-label">heard</span>`;
}

function duelFootMarkup(result) {
  if (!result) return `<span class="duel-score" data-status="none">—</span><span class="duel-heard"><span class="duel-heard-label">not recorded yet</span></span>`;
  const score = Math.round(result.overall_score ?? 0);
  return `<span class="duel-score" data-status="${statusForScore(score)}">${score}</span><span class="duel-heard">${duelHeardMarkup(result)}</span>`;
}

function duelBeatMarkup(which, item, result, role) {
  return `<div class="duel-beat" data-beat="${which}" data-role="${role}">
    <div class="duel-beat-top"><span class="duel-legend">beat ${which}</span><span class="duel-legend duel-legend-role">${escapeHtml(duelRoleLegend(role, item))}</span></div>
    <p class="duel-han" lang="zh-Hans">${escapeHtml(duelWordLabel(item))}</p>
    <p class="duel-pinyin">${duelSayMarkup(item)}</p>
    ${duelStoneMarkup(which, item, result)}
    <div class="duel-beat-foot">${duelFootMarkup(result)}</div>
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
    ? `<button class="key" type="button" data-duel-action="next"><span>next duel</span><svg class="icon" aria-hidden="true"><use href="#icon-next"/></svg></button>`
    : "";
  return `<button class="key" type="button" data-duel-action="again"><svg class="icon" aria-hidden="true"><use href="#icon-replay"/></svg><span>run it again</span></button>${next}`;
}

function duelRenderFrame() {
  const { itemA, itemB } = duelRuntime;
  const labelA = duelWordLabel(itemA);
  const labelB = duelWordLabel(itemB);
  els.duelStage.setAttribute("aria-label", `Contrast duel: ${labelA} versus ${labelB}`);
  els.duelStage.innerHTML = `<header class="duel-head">
    <h2 class="duel-title" lang="zh-Hans"><span>${escapeHtml(labelA)}</span><svg class="icon duel-title-mark" aria-hidden="true"><use href="#icon-duel"/></svg><span>${escapeHtml(labelB)}</span></h2>
    <button class="key key-small key-ghost" type="button" data-duel-action="exit">exit duel</button>
  </header>
  <div class="duel-beats" data-slot="beats"></div>
  <div class="duel-verdict" data-slot="verdict" role="status"></div>
  <div class="duel-actions" data-slot="actions"></div>`;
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
