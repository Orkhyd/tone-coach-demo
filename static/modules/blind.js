"use strict";

const blindConfig = {
  pollMs: 300,
  ordinals: ["1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th"],
  hiddenTitle: "listen · 声调 Shēngdiào",
  staffHiddenLabel: "Pitch staff, hidden while you listen",
};

const blindState = {
  phase: "off",
  item: null,
  answers: [],
  onComplete: null,
  completed: false,
  earCorrect: false,
};

function blindActive() {
  return blindState.phase !== "off";
}

function blindSetFlag(value) {
  if (els.stage) els.stage.dataset.blind = value;
  if (document.body) document.body.dataset.blind = value;
  if (els.record) els.record.inert = value === "hidden";
  const rail = document.querySelector ? document.querySelector(".rail") : null;
  if (rail) rail.inert = value === "hidden";
}

function blindRestoreTitle() {
  const item = state.current;
  if (item) document.title = `${item.hanzi || spokenPinyin(item)} · 声调 Shēngdiào`;
}

function blindHideStaffLabel() {
  if (!els.staff) return;
  els.staff.removeAttribute("aria-labelledby");
  els.staff.setAttribute("aria-label", blindConfig.staffHiddenLabel);
}

function blindRestoreStaffLabel() {
  if (!els.staff) return;
  els.staff.removeAttribute("aria-label");
  els.staff.setAttribute("aria-labelledby", "scope-caption");
}

function blindRecording() {
  return Boolean(take.session || take.pending);
}

function blindSync() {
  if (els.blindStart) els.blindStart.disabled = !state.current || blindRecording() || state.busy;
  blindSyncSpeak();
}

function blindSchedulePoll() {
  window.setTimeout(() => {
    blindSync();
    blindSchedulePoll();
  }, blindConfig.pollMs);
}

function blindOrdinal(index) {
  return blindConfig.ordinals[index] || `${index + 1}th`;
}

function blindToneOptions(index) {
  return index === 0 ? [1, 2, 3, 4] : [1, 2, 3, 4, 5];
}

function blindChoiceMarkup(row, tone, selected, focusable) {
  const label = tone === 5 ? "neutral" : `T${tone}`;
  const aria = tone === 5 ? "neutral tone" : `tone ${tone}`;
  return `<button type="button" class="blind-choice" role="radio" aria-checked="${selected}" aria-label="${aria}" tabindex="${focusable ? 0 : -1}" data-row="${row}" data-tone="${tone}">${toneLetterSvg(tone, tone === 5 ? "neutral" : "canonical")}<span class="blind-choice-text">${label}</span></button>`;
}

function blindRowMarkup(item, index) {
  const options = blindToneOptions(index);
  const choices = options.map((tone) => blindChoiceMarkup(index, tone, false, tone === options[0])).join("");
  return `<div class="blind-row" role="radiogroup" aria-labelledby="blind-label-${index}"><span class="blind-row-label" id="blind-label-${index}">${blindOrdinal(index)} syllable</span><div class="blind-choices" data-count="${options.length}">${choices}</div></div>`;
}

function blindSlotsMarkup(item) {
  return `<div class="blind-slots" aria-hidden="true">${item.syllables.map(() => `<span class="blind-slot"></span>`).join("")}</div>`;
}

function blindQuizMarkup(item) {
  return `
    ${blindSlotsMarkup(item)}
    <h2 class="blind-heading">what did you hear?</h2>
    <button type="button" class="key blind-replay" data-action="replay">
      <svg class="icon" aria-hidden="true"><use href="#icon-speaker"/></svg>
      <span>play again</span>
    </button>
    <div class="blind-rows">${item.syllables.map((_, index) => blindRowMarkup(item, index)).join("")}</div>
    <div class="blind-actions">
      <button type="button" class="key key-primary blind-check" data-action="check" disabled>check</button>
      <button type="button" class="key key-ghost" data-action="exit">exit listen first</button>
    </div>
  `;
}

function blindRender() {
  const item = blindState.item;
  if (!item || !els.blindPanel) return;
  els.blindPanel.innerHTML = blindQuizMarkup(item);
  els.blindPanel.hidden = false;
}

function blindUpdateChoices() {
  if (!els.blindPanel) return;
  const buttons = els.blindPanel.querySelectorAll(".blind-choice");
  buttons.forEach((button) => {
    const row = Number(button.dataset.row);
    const tone = Number(button.dataset.tone);
    const answer = blindState.answers[row];
    const selected = answer === tone;
    button.setAttribute("aria-checked", String(selected));
    button.dataset.selected = String(selected);
    const first = answer === null ? blindToneOptions(row)[0] : answer;
    button.tabIndex = tone === first ? 0 : -1;
  });
  const check = els.blindPanel.querySelector("[data-action=check]");
  if (check) check.disabled = blindState.answers.some((answer) => answer === null);
}

function blindSetAnswer(row, tone) {
  if (blindState.phase !== "hidden") return;
  if (!blindToneOptions(row).includes(tone)) return;
  blindState.answers[row] = tone;
  blindUpdateChoices();
}

function blindMoveChoice(button, delta) {
  const group = button.closest("[role=radiogroup]");
  if (!group) return;
  const buttons = Array.from(group.querySelectorAll("[role=radio]"));
  const index = buttons.indexOf(button);
  const next = buttons[(index + delta + buttons.length) % buttons.length];
  if (!next) return;
  blindSetAnswer(Number(next.dataset.row), Number(next.dataset.tone));
  next.focus();
}

function blindEarSentence(item, answers) {
  const wrong = item.syllables
    .map((syllable, index) => ({ heard: answers[index], actual: syllable.spoken_tone }))
    .filter((entry) => entry.heard !== entry.actual);
  if (!wrong.length) {
    const count = item.syllables.length;
    if (count === 1) return "Your ear caught the tone.";
    if (count === 2) return "Your ear caught both tones.";
    return `Your ear caught all ${count} tones.`;
  }
  const label = (tone) => (tone === 5 ? "neutral" : `T${tone}`);
  const parts = wrong.map((entry) => `${label(entry.heard)} where it was ${label(entry.actual)}`);
  return `Your ear heard ${parts.join(", and ")}.`;
}

function blindResultMarkup(syllable, index, answer) {
  const actual = syllable.spoken_tone;
  const correct = answer === actual;
  const variant = actual === 5 ? "neutral" : syllable.tone_variant === "half3" ? "half3" : "canonical";
  const actualLabel = actual === 5 ? "neutral" : `T${actual}`;
  const heardLabel = answer === 5 ? "neutral" : `T${answer}`;
  const text = correct ? "heard right" : `it was ${actualLabel}`;
  const yours = correct ? "" : `<span class="blind-result-yours">you heard ${heardLabel}</span>`;
  return `<li class="blind-result" data-correct="${correct}"><span class="blind-result-syllable"><span class="blind-result-han" lang="zh-Hans">${escapeHtml(syllable.hanzi || "")}</span><span class="blind-result-pinyin">${escapeHtml(syllable.pinyin_spoken)}</span></span>${toneLetterSvg(actual, variant)}<span class="blind-result-text">${escapeHtml(text)}</span>${yours}</li>`;
}

function blindRevealMarkup(item, answers) {
  const chips = item.syllables.map((syllable, index) => blindResultMarkup(syllable, index, answers[index])).join("");
  return `
    <h2 class="blind-heading">what you heard</h2>
    <ul class="blind-results">${chips}</ul>
    <p class="blind-ear" role="status" data-correct="${blindState.earCorrect}">${escapeHtml(blindEarSentence(item, answers))}</p>
    <div class="blind-actions">
      <button type="button" class="key key-primary blind-speak" data-action="speak" aria-pressed="false">
        <svg class="icon blind-speak-icon" aria-hidden="true"><use href="#icon-mic"/></svg>
        <span class="blind-speak-label">now speak it</span>
      </button>
      <button type="button" class="key key-ghost" data-action="exit">exit listen first</button>
    </div>
  `;
}

function blindSyncSpeak() {
  if (!els.blindPanel || blindState.phase !== "revealed") return;
  const button = els.blindPanel.querySelector("[data-action=speak]");
  if (!button) return;
  const recording = blindRecording();
  const label = button.querySelector(".blind-speak-label");
  const icon = button.querySelector(".blind-speak-icon use");
  if (label) label.textContent = recording ? "stop" : "now speak it";
  if (icon) icon.setAttribute("href", recording ? "#icon-stop" : "#icon-mic");
  button.setAttribute("aria-pressed", String(recording));
  button.disabled = state.busy && !recording;
}

function blindCheck() {
  if (blindState.phase !== "hidden") return;
  if (blindState.answers.some((answer) => answer === null)) return;
  const item = blindState.item;
  blindState.earCorrect = item.syllables.every((syllable, index) => blindState.answers[index] === syllable.spoken_tone);
  blindState.phase = "revealed";
  blindSetFlag("revealed");
  blindRestoreTitle();
  blindRestoreStaffLabel();
  els.blindPanel.innerHTML = blindRevealMarkup(item, blindState.answers);
  blindSyncSpeak();
  const speak = els.blindPanel.querySelector("[data-action=speak]");
  if (speak) speak.focus();
}

function blindSpeak() {
  if (take.session || take.pending) finishTake();
  else beginTake();
  blindSyncSpeak();
}

function blindExit() {
  const finished = blindState.phase === "revealed" ? blindState.onComplete : null;
  const payload = { item: blindState.item, earCorrect: blindState.earCorrect, answers: blindState.answers.slice(), result: null };
  blindStop();
  if (finished) finished(payload);
}

function blindStop() {
  blindState.phase = "off";
  blindState.item = null;
  blindState.answers = [];
  blindState.onComplete = null;
  blindState.completed = false;
  blindState.earCorrect = false;
  blindSetFlag("off");
  blindRestoreStaffLabel();
  if (els.blindPanel) {
    els.blindPanel.hidden = true;
    els.blindPanel.innerHTML = "";
  }
  blindRestoreTitle();
}

function blindStart(item = state.current, { onComplete } = {}) {
  if (!item || blindRecording()) return;
  if (typeof duelActive === "function" && duelActive() && !onComplete) duelStop();
  if (blindState.phase === "hidden" && blindState.item === item && !onComplete) {
    playNative();
    return;
  }
  if (blindState.phase !== "off") blindStop();
  selectItem(item);
  if (state.current !== item) return;
  blindState.phase = "hidden";
  blindState.item = item;
  blindState.answers = item.syllables.map(() => null);
  blindState.onComplete = typeof onComplete === "function" ? onComplete : null;
  blindState.completed = false;
  blindState.earCorrect = false;
  blindSetFlag("hidden");
  blindHideStaffLabel();
  blindRender();
  document.title = blindConfig.hiddenTitle;
  try {
    playNative();
  } catch {
    blindState.completed = false;
  }
}

function blindOnPanelClick(event) {
  const target = event.target;
  const choice = target.closest?.(".blind-choice");
  if (choice) {
    blindSetAnswer(Number(choice.dataset.row), Number(choice.dataset.tone));
    return;
  }
  const action = target.closest?.("[data-action]");
  if (!action) return;
  const name = action.dataset.action;
  if (name === "replay") playNative();
  else if (name === "check") blindCheck();
  else if (name === "speak") blindSpeak();
  else if (name === "exit") blindExit();
}

function blindOnPanelKeydown(event) {
  const target = event.target;
  if (!target.closest || !target.closest("[role=radiogroup]")) return;
  const button = target.closest("[role=radio]");
  if (!button) return;
  const delta = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
  if (!delta) return;
  event.preventDefault();
  event.stopPropagation();
  blindMoveChoice(button, delta);
}

function blindOnKeydown(event) {
  if (blindState.phase !== "hidden") return;
  if (anyDialogOpen() || isTypingTarget(event.target)) return;
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  const target = event.target;
  const isRadio = Boolean(target.closest && target.closest("[role=radio]"));
  const isButton = Boolean(target.closest && target.closest("button"));
  if (event.code === "Space") {
    event.preventDefault();
    event.stopPropagation();
    if (isRadio && !event.repeat) target.closest("[role=radio]").click();
    return;
  }
  if (event.key === "Enter") {
    if (isButton && !isRadio) return;
    event.preventDefault();
    blindCheck();
    return;
  }
  if (/^[1-5]$/.test(event.key)) {
    event.preventDefault();
    const row = blindState.answers.findIndex((answer) => answer === null);
    if (row >= 0) blindSetAnswer(row, Number(event.key));
  }
}

function blindOnAnalysis(payload) {
  if (blindState.phase !== "revealed" || blindState.completed) return;
  if (!payload || payload.item !== blindState.item) return;
  blindState.completed = true;
  const callback = blindState.onComplete;
  const outcome = {
    item: blindState.item,
    earCorrect: blindState.earCorrect,
    answers: blindState.answers.slice(),
    result: payload.result,
  };
  if (callback) {
    callback(outcome);
    return;
  }
  blindStop();
}

function blindInit() {
  if (!els.blindStart || !els.blindPanel) return;
  blindSetFlag("off");
  els.blindStart.addEventListener("click", () => blindStart());
  els.blindPanel.addEventListener("click", blindOnPanelClick);
  els.blindPanel.addEventListener("keydown", blindOnPanelKeydown);
  document.addEventListener("keydown", blindOnKeydown, true);
  onHook("select", (payload) => {
    if (blindState.phase !== "off" && payload.item !== blindState.item) blindStop();
    blindSync();
  });
  onHook("analysis", (payload) => {
    blindOnAnalysis(payload);
    blindSync();
  });
  onHook("curriculum", blindSync);
  blindSync();
  blindSchedulePoll();
}
