"use strict";

const sprintState = {
  active: false,
  phase: "idle",
  title: "daily 10",
  steps: [],
  index: 0,
  results: [],
  token: 0,
  timer: 0,
  awaitItem: null,
  starting: false,
};

const sprintModes = { listen_echo: "listen, then echo", speak: "speak", duel: "duel" };
const sprintAdvanceDelayMs = 2200;

function sprintActive() {
  return sprintState.active;
}

function sprintReducedMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function sprintEma(itemId) {
  const entry = masteryEntry(itemId);
  return entry ? entry.ema : -1;
}

function sprintLocalPlan(length) {
  const groups = Array.from(state.pairGroups.entries())
    .map(([key, items]) => {
      const summary = pairSummary(key);
      return {
        ordered: items.slice().sort((a, b) => sprintEma(a.id) - sprintEma(b.id)),
        weight: summary && summary.ema !== null ? summary.ema : -1,
      };
    })
    .sort((a, b) => a.weight - b.weight);
  const steps = [];
  if (!groups.length) {
    state.items.slice(0, length).forEach((item) => steps.push({ mode: "speak", item_id: item.id, reason: "weakest pair" }));
    return steps;
  }
  for (let depth = 0; steps.length < length; depth += 1) {
    let added = false;
    for (const group of groups) {
      if (steps.length >= length) break;
      const item = group.ordered[depth];
      if (!item) continue;
      steps.push({ mode: "speak", item_id: item.id, reason: "weakest pair" });
      added = true;
    }
    if (!added) break;
  }
  return steps;
}

function sprintNormalizeSteps(steps) {
  return (Array.isArray(steps) ? steps : []).filter((step) => step && state.byId.has(step.item_id));
}

function sprintDuelFor(step) {
  const listed = step.duel_id ? state.duels.find((duel) => duel.id === step.duel_id) : null;
  if (listed) return listed;
  if (step.item_b_id && state.byId.has(step.item_b_id)) {
    return { id: step.duel_id || `${step.item_id}-${step.item_b_id}`, title: "", note: "", item_a_id: step.item_id, item_b_id: step.item_b_id };
  }
  return null;
}

function sprintHaltModes() {
  if (typeof blindActive === "function" && blindActive() && typeof blindStop === "function") blindStop();
  if (typeof duelActive === "function" && duelActive() && typeof duelStop === "function") duelStop();
  if (typeof humActive === "function" && humActive() && typeof humStop === "function") humStop();
}

function sprintStatus(record) {
  if (!record || record.skipped) return "skipped";
  if (Number.isFinite(record.score)) return statusForScore(record.score);
  if (record.earCorrect === true) return "great";
  if (record.earCorrect === false) return "off";
  return "skipped";
}

function sprintCountSyllables(result) {
  const syllables = result && Array.isArray(result.syllables) ? result.syllables : [];
  const judged = syllables.filter((syllable) => !syllable.unsure);
  const total = judged.length;
  if (!total) return { matched: 0, total: 0 };
  if (result.all_tones_matched) return { matched: total, total };
  const matched = judged.filter((syllable) => syllable.expected_tone !== undefined && syllable.detected_tone === syllable.expected_tone).length;
  return { matched, total };
}

function sprintRecordFromResults(mode, results, earCorrect) {
  const present = results.filter(Boolean);
  const scores = present.map((result) => result.overall_score).filter((score) => Number.isFinite(score));
  const counts = present.map(sprintCountSyllables);
  return {
    mode,
    skipped: false,
    score: scores.length ? Math.round(scores.reduce((sum, score) => sum + score, 0) / scores.length) : null,
    matched: counts.reduce((sum, count) => sum + count.matched, 0),
    total: counts.reduce((sum, count) => sum + count.total, 0),
    earCorrect: typeof earCorrect === "boolean" ? earCorrect : null,
  };
}

function sprintPipsMarkup(frozen) {
  const total = sprintState.steps.length;
  const pips = sprintState.steps.map((step, index) => {
    const record = sprintState.results[index];
    let pipState = "todo";
    let status = "";
    if (record) {
      pipState = "done";
      status = sprintStatus(record);
    } else if (!frozen && index === sprintState.index) {
      pipState = "current";
    }
    const text = record ? `step ${index + 1}: ${status}` : `step ${index + 1}`;
    return `<li class="sprint-pip" data-state="${pipState}" data-status="${status}"><span class="visually-hidden">${escapeHtml(text)}</span></li>`;
  });
  return `<ol class="sprint-pips" aria-label="Sprint progress, ${total} steps">${pips.join("")}</ol>`;
}

function sprintRunMarkup() {
  const step = sprintState.steps[sprintState.index];
  const total = sprintState.steps.length;
  const between = sprintState.phase === "between";
  const last = sprintState.index >= total - 1;
  const reason = step.reason ? `<span class="sprint-reason">${escapeHtml(String(step.reason))}</span>` : "";
  const mode = sprintModes[step.mode] || "speak";
  const lead = between
    ? `<button class="key key-primary sprint-lead" type="button" data-sprint="next">${last ? "Finish" : "Next"}</button>`
    : `<button class="key key-ghost sprint-lead" type="button" data-sprint="skip">Skip</button>`;
  return `<div class="sprint-run">
    <div class="sprint-line">
      <span class="sprint-title">${escapeHtml(sprintState.title)}</span>
      ${sprintPipsMarkup(false)}
      <span class="sprint-count">${sprintState.index + 1} / ${total}</span>
    </div>
    <div class="sprint-step">
      <p class="sprint-step-text" role="status"><span class="sprint-mode">${escapeHtml(mode)}</span>${reason}</p>
      <div class="sprint-actions">
        <button class="key key-ghost" type="button" data-sprint="end">End sprint</button>
        ${lead}
      </div>
    </div>
  </div>`;
}

function sprintSummaryStats() {
  const taken = sprintState.results.filter((record) => record && !record.skipped);
  const scores = taken.map((record) => record.score).filter((score) => Number.isFinite(score));
  const matchedRecords = taken.filter((record) => record.total > 0);
  const ear = taken.filter((record) => typeof record.earCorrect === "boolean");
  return {
    average: scores.length ? Math.round(scores.reduce((sum, score) => sum + score, 0) / scores.length) : null,
    matched: matchedRecords.reduce((sum, record) => sum + record.matched, 0),
    total: matchedRecords.reduce((sum, record) => sum + record.total, 0),
    earRight: ear.filter((record) => record.earCorrect).length,
    earCount: ear.length,
    perfect: matchedRecords.length > 0 && matchedRecords.every((record) => record.matched === record.total),
  };
}

function sprintSummaryMarkup() {
  const stats = sprintSummaryStats();
  const streak = state.server && state.server.streak ? Number(state.server.streak.current_days) || 0 : 0;
  const readout = (value, label) => `<div class="sprint-readout"><dt>${label}</dt><dd>${value}</dd></div>`;
  const seal = stats.perfect
    ? `<div class="seal" role="img" aria-label="All tones matched"><span lang="zh-Hans" aria-hidden="true">准</span></div>`
    : "";
  return `<section class="sprint-summary" aria-labelledby="sprint-summary-title">
    <div class="sprint-summary-head">
      <h2 class="sprint-summary-title" id="sprint-summary-title">${escapeHtml(sprintState.title)} done</h2>
      ${seal}
    </div>
    <dl class="sprint-readouts">
      ${readout(stats.average === null ? "–" : String(stats.average), "average score")}
      ${readout(stats.total ? `${stats.matched}/${stats.total}` : "–", "tones matched")}
      ${readout(stats.earCount ? `${stats.earRight}/${stats.earCount}` : "–", "ear checks")}
    </dl>
    ${streak > 0 ? `<p class="sprint-streak">${streak}-day streak</p>` : ""}
    ${sprintPipsMarkup(true)}
    <div class="sprint-actions sprint-summary-actions">
      <button class="key" type="button" data-sprint="close">Close</button>
      <button class="key key-primary" type="button" data-sprint="again" id="sprint-again">Go again</button>
    </div>
  </section>`;
}

function sprintRender() {
  if (!els.sprintBar) return;
  els.sprintBar.hidden = false;
  els.sprintBar.dataset.phase = sprintState.phase;
  els.sprintBar.innerHTML = sprintState.phase === "summary" ? sprintSummaryMarkup() : sprintRunMarkup();
  sprintSyncNext();
}

function sprintSyncNext() {
  if (!els.itemNextLabel) return;
  const running = sprintState.active && sprintState.phase !== "summary";
  const between = sprintState.phase === "between";
  const last = sprintState.index >= sprintState.steps.length - 1;
  els.itemNextLabel.textContent = !running ? "Next" : !between ? "Skip" : last ? "Finish" : "Next";
  els.itemNext.setAttribute("aria-label", !running ? "Next drill" : !between ? "Skip this step" : last ? "Finish the sprint" : "Next step");
}

function sprintStepOn() {
  if (!sprintState.active || sprintState.phase === "summary") return false;
  if (sprintState.phase === "between") sprintAdvance();
  else sprintSkip();
  return true;
}

function sprintFocus(id) {
  const node = els.sprintBar && els.sprintBar.querySelector ? els.sprintBar.querySelector(`#${id}`) : null;
  if (node) node.focus({ preventScroll: true });
}

function sprintClearTimer() {
  if (sprintState.timer) window.clearTimeout(sprintState.timer);
  sprintState.timer = 0;
}

function sprintComplete(token, record) {
  if (!sprintState.active || token !== sprintState.token || sprintState.phase !== "step") return;
  sprintState.awaitItem = null;
  sprintState.results[sprintState.index] = record;
  sprintState.phase = "between";
  sprintRender();
  if (els.itemNext && typeof els.itemNext.focus === "function") els.itemNext.focus({ preventScroll: true });
  if (!sprintReducedMotion() && sprintStatus(record) === "great") {
    sprintState.timer = window.setTimeout(() => {
      if (sprintState.active && token === sprintState.token && sprintState.phase === "between") sprintAdvance();
    }, sprintAdvanceDelayMs);
  }
}

function sprintStartSpeak(item) {
  sprintState.awaitItem = item;
  selectItem(item, { reveal: true });
  if (state.current !== item) sprintState.awaitItem = null;
}

function sprintBeginStep() {
  sprintClearTimer();
  callModule("shellScroll", 0);
  sprintState.token += 1;
  const token = sprintState.token;
  sprintState.phase = "step";
  sprintState.awaitItem = null;
  sprintHaltModes();
  const step = sprintState.steps[sprintState.index];
  const item = state.byId.get(step.item_id);
  sprintRender();
  if (step.mode === "listen_echo" && typeof blindStart === "function") {
    blindStart(item, {
      onComplete: (payload) => {
        const data = payload || {};
        sprintComplete(token, sprintRecordFromResults("listen_echo", [data.result], data.earCorrect));
      },
    });
    return;
  }
  if (step.mode === "duel" && typeof duelStart === "function") {
    const duel = sprintDuelFor(step);
    if (duel) {
      duelStart(duel, {
        onComplete: (payload) => {
          const data = payload || {};
          sprintComplete(token, sprintRecordFromResults("duel", [data.resultA, data.resultB], null));
        },
      });
      return;
    }
  }
  sprintStartSpeak(item);
}

function sprintAdvance() {
  sprintClearTimer();
  if (!sprintState.active) return;
  sprintState.index += 1;
  if (sprintState.index >= sprintState.steps.length) {
    sprintFinish();
    return;
  }
  sprintBeginStep();
}

function sprintFinish() {
  callModule("shellScroll", 0);
  sprintState.token += 1;
  sprintState.phase = "summary";
  sprintState.awaitItem = null;
  sprintHaltModes();
  sprintState.index = sprintState.steps.length - 1;
  sprintRender();
  sprintFocus("sprint-again");
  if (typeof syncRefresh === "function") {
    const pending = syncRefresh();
    if (pending && typeof pending.then === "function") {
      pending.then(() => {
        if (sprintState.active && sprintState.phase === "summary") sprintRender();
      }).catch(() => undefined);
    }
  }
}

function sprintSkip() {
  if (!sprintState.active || sprintState.phase !== "step") return;
  if (take.session || take.pending) {
    showToast("Finish the take first, then skip.");
    return;
  }
  sprintState.results[sprintState.index] = { mode: sprintState.steps[sprintState.index].mode, skipped: true, score: null, matched: 0, total: 0, earCorrect: null };
  sprintAdvance();
}

function sprintRun(steps, { title = "daily 10" } = {}) {
  const plan = sprintNormalizeSteps(steps);
  if (!plan.length) {
    showToast("No drills available for this sprint yet.");
    return;
  }
  sprintClearTimer();
  sprintState.token += 1;
  sprintHaltModes();
  Object.assign(sprintState, { active: true, phase: "step", title, steps: plan, index: 0, results: [], awaitItem: null });
  els.stage.dataset.sprint = "on";
  revealStage();
  sprintBeginStep();
}

function sprintStop() {
  sprintClearTimer();
  sprintState.token += 1;
  if (sprintState.active && sprintState.phase !== "summary") sprintHaltModes();
  Object.assign(sprintState, { active: false, phase: "idle", steps: [], index: 0, results: [], awaitItem: null });
  if (els.stage) els.stage.dataset.sprint = "off";
  if (els.sprintBar) {
    els.sprintBar.hidden = true;
    els.sprintBar.innerHTML = "";
  }
  sprintSyncNext();
}

async function sprintStart() {
  if (sprintState.starting) return;
  if (sprintState.active && sprintState.phase !== "summary") {
    showToast("Daily 10 is already running.");
    return;
  }
  if (take.session || take.pending) {
    showToast("Finish the take first, then start the sprint.");
    return;
  }
  sprintState.starting = true;
  let steps = null;
  if (typeof syncFetchSprint === "function") {
    try {
      const plan = await syncFetchSprint(10);
      steps = plan && plan.steps;
    } catch {
      steps = null;
    }
  }
  sprintState.starting = false;
  if (!sprintNormalizeSteps(steps).length) steps = sprintLocalPlan(10);
  sprintRun(steps, { title: "daily 10" });
}

function sprintOnAnalysis(payload) {
  if (!sprintState.active || sprintState.phase !== "step" || !sprintState.awaitItem) return;
  if (!payload || payload.item !== sprintState.awaitItem || payload.custom) return;
  const result = payload.result;
  if (!result) return;
  sprintComplete(sprintState.token, sprintRecordFromResults(sprintState.steps[sprintState.index].mode, [result], null));
}

function sprintOnBarClick(event) {
  const button = event.target.closest && event.target.closest("[data-sprint]");
  if (!button) return;
  const action = button.dataset.sprint;
  if (action === "next") sprintAdvance();
  else if (action === "skip") sprintSkip();
  else if (action === "end") sprintStop();
  else if (action === "close") {
    sprintStop();
    callModule("shellBack");
  }
  else if (action === "again") sprintStart();
}

function sprintOnKeydown(event) {
  if (!sprintState.active || sprintState.phase !== "between" || !practiceShown()) return;
  if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
  if (event.key !== "ArrowRight" && event.key !== "Enter") return;
  if (anyDialogOpen() || isTypingTarget(event.target)) return;
  const target = event.target;
  if (event.key === "Enter" && target.closest && target.closest("button, a, summary, [role=button]")) return;
  if (event.key === "ArrowRight" && target.closest && target.closest("[role=tablist], [role=grid], [role=radiogroup]")) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  sprintAdvance();
}

function sprintInit() {
  if (els.sprintBar) els.sprintBar.addEventListener("click", sprintOnBarClick);
  document.addEventListener("keydown", sprintOnKeydown, true);
  onHook("analysis", sprintOnAnalysis);
  if (els.stage) els.stage.dataset.sprint = "off";
}
