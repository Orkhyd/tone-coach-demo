"use strict";

const talkConfig = {
  storeKey: "tonestudio.scenarios",
  tutorRefreshMs: 60000,
  maxHint: 3,
  hintKeys: ["Hint: meaning", "Hint: pinyin", "Hint: hanzi", "All shown"],
  hintAria: ["Show the meaning of the accepted replies", "Show the pinyin of the accepted replies", "Show the hanzi of the accepted replies", "All hints are shown"],
  retryAudio: "That audio could not be played. The voice file may still be generating, so try again in a moment.",
};

const talkEls = {};

const talkData = {
  scenarios: [],
  voice: "",
  status: "idle",
  error: "",
  asr: true,
  loading: null,
  free: false,
  tutor: { available: false, model: "", reason: "", checkedAt: 0 },
};

const talkRuntime = {
  mode: "off",
  scenario: null,
  turn: 0,
  phase: "waiting",
  hint: 0,
  misses: 0,
  log: [],
  results: [],
  matched: null,
  notice: null,
  picker: false,
  blob: null,
  token: 0,
  selecting: false,
  returnItem: null,
  freeNpc: null,
  last: null,
  history: [],
  learnerTurns: 0,
  audio: null,
  audioButton: null,
};

function talkActive() {
  return talkRuntime.mode !== "off";
}

function talkRecords() {
  const records = readStore(talkConfig.storeKey, {});
  return records && typeof records === "object" ? records : {};
}

function talkRecordRun(scenarioId, average) {
  if (!Number.isFinite(average)) return;
  const records = talkRecords();
  const previous = records[scenarioId];
  records[scenarioId] = {
    best: previous && Number.isFinite(previous.best) ? Math.max(previous.best, average) : average,
    last: average,
    runs: (previous && Number.isFinite(previous.runs) ? previous.runs : 0) + 1,
  };
  writeStore(talkConfig.storeKey, records);
}

function talkSetFlag(value) {
  const changed = Boolean(els.stage) && els.stage.dataset.talk !== value;
  if (els.stage) els.stage.dataset.talk = value;
  if (changed) renderScope();
  if (!els.staff) return;
  if (value === "hide") {
    els.staff.removeAttribute("aria-labelledby");
    els.staff.setAttribute("aria-label", "Pitch staff, hidden while you answer");
  } else {
    els.staff.removeAttribute("aria-label");
    els.staff.setAttribute("aria-labelledby", "scope-caption");
  }
}

function talkScenarioById(id) {
  return talkData.scenarios.find((scenario) => scenario.id === id) || null;
}

function talkCurrentTurn() {
  const scenario = talkRuntime.scenario;
  return scenario ? scenario.turns[talkRuntime.turn] || scenario.turns[0] : null;
}

function talkCurrentNpc() {
  const scenario = talkRuntime.scenario;
  if (!scenario) return null;
  if (talkRuntime.mode === "free") return talkRuntime.freeNpc || scenario.turns[0].npc;
  if (talkRuntime.phase === "done") return scenario.closing;
  const turn = talkCurrentTurn();
  return turn ? turn.npc : null;
}

function talkRestoreItem() {
  const kept = talkRuntime.returnItem;
  if (kept && kept.category !== "scenario") return kept;
  return state.byId.get(DEFAULT_ITEM_ID) || state.items[0] || null;
}

function talkSay(item, hanzi) {
  return toneBlocks(item.syllables, { hanzi, pinyin: true, className: "talk-blocks" });
}

function talkLineSay(line, hanzi) {
  if (line.item && Array.isArray(line.item.syllables) && line.item.syllables.length) return talkSay(line.item, hanzi);
  return `<span class="talk-syl">${escapeHtml(line.pinyin || "")}</span>`;
}

function talkSayTip() {
  if (!talkActive()) return null;
  if (talkRuntime.mode === "free") return talkRuntime.last ? "Your turn again. Say anything." : "Say anything in reply.";
  if (talkRuntime.phase === "done") return "The scene is over. Play it again or pick another.";
  if (talkRuntime.phase === "matched") return null;
  return "Answer out loud in Mandarin.";
}

function talkOver() {
  return talkRuntime.mode === "scenario" && talkRuntime.phase === "done";
}

function talkRevealLine() {
  const plate = talkEls.stage.querySelector(".talk-turn > .talk-plate");
  if (!plate) return;
  const beside = els.scopePlot.getBoundingClientRect().left >= plate.getBoundingClientRect().right;
  if (beside) talkEls.stage.scrollIntoView({ block: "start" });
  (beside ? talkEls.stage.lastElementChild : plate).scrollIntoView({ block: "nearest" });
}

function talkPlayKey(url, label, extra = "") {
  if (!url) return "";
  return `<button class="key key-small talk-play" type="button" data-talk-play="${escapeHtml(url)}" ${extra} aria-label="${escapeHtml(label)}"><svg class="icon" aria-hidden="true"><use href="#icon-speaker"/></svg><span>Hear it</span></button>`;
}

function talkStopAudio() {
  const audio = talkRuntime.audio;
  if (audio) {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }
  if (talkRuntime.audioButton) talkRuntime.audioButton.dataset.playing = "false";
  talkRuntime.audio = null;
  talkRuntime.audioButton = null;
}

function talkPlay(url, button, { quiet = false } = {}) {
  if (!url || !button) return;
  const same = talkRuntime.audioButton === button;
  talkStopAudio();
  if (same && !quiet) return;
  stopAllAudio();
  const audio = new Audio(url);
  const rate = playbackSpeed();
  audio.playbackRate = rate;
  audio.defaultPlaybackRate = rate;
  talkRuntime.audio = audio;
  talkRuntime.audioButton = button;
  button.dataset.playing = "true";
  audio.addEventListener("ended", () => {
    if (talkRuntime.audio === audio) talkStopAudio();
  });
  audio.addEventListener("error", () => {
    if (talkRuntime.audio !== audio) return;
    talkStopAudio();
    if (!quiet) showToast(talkConfig.retryAudio);
  });
  audio.play().catch(() => {
    if (talkRuntime.audio === audio) talkStopAudio();
  });
}

function talkAutoplay() {
  if (!talkEls.stage) return;
  const button = talkEls.stage.querySelector("[data-talk-npc-play]");
  if (button) talkPlay(button.dataset.talkPlay, button, { quiet: true });
}

function talkRowMarkup(scenario) {
  const record = talkRecords()[scenario.id];
  const best = record && Number.isFinite(record.best) ? Math.round(record.best) : null;
  const current = talkActive() && talkRuntime.scenario && talkRuntime.scenario.id === scenario.id;
  const turns = scenario.turns.length;
  const opening = (scenario.turns[0]?.npc?.item?.syllables || []).map((syllable) => `<i data-tone="${fieldTone(syllable.spoken_tone, syllable.tone_variant)}"></i>`).join("");
  const label = `${scenario.title}, ${scenario.setting}. ${turns} turns. ${best === null ? "not played yet" : `best average ${best}`}`;
  return `<li><button class="drill-row talk-row" type="button" data-scenario-id="${escapeHtml(scenario.id)}" data-current="${Boolean(current)}" aria-label="${escapeHtml(label)}">
    <span class="talk-row-opening" aria-hidden="true">${opening}</span>
    <span class="talk-row-han" lang="zh-Hans">${escapeHtml(scenario.title_hanzi)}</span>
    <span class="drill-row-text"><span class="talk-row-title">${escapeHtml(scenario.title)}</span><span class="drill-row-gloss">${escapeHtml(scenario.setting)}</span></span>
    <span class="talk-row-meta"><span class="mastery-pill" data-mastery="${best === null ? "untried" : statusForScore(best)}">${best === null ? "—" : best}</span><span class="talk-row-turns">${turns} turns</span></span>
  </button></li>`;
}

function talkRenderList() {
  if (!talkEls.list) return;
  if (talkData.status === "loading" || talkData.status === "idle") {
    talkEls.list.innerHTML = `<li><p class="panel-hint">Loading scenes…</p></li>`;
  } else if (talkData.status === "error" || !talkData.scenarios.length) {
    talkEls.list.innerHTML = `<li class="talk-empty"><p class="panel-hint">${escapeHtml(talkData.error || "Conversations are not available on this server yet.")}</p><button class="key key-small" type="button" data-talk-retry>Try again</button></li>`;
  } else {
    talkEls.list.innerHTML = talkData.scenarios.map(talkRowMarkup).join("");
  }
  if (talkEls.hint) {
    talkEls.hint.textContent = talkData.status === "ready" && !talkData.asr
      ? "Speech recognition is off on this server. After each take you pick which reply you said, and it is scored on that line."
      : "Choose a scene and reply out loud in Mandarin.";
  }
  if (talkEls.free) {
    talkEls.free.hidden = !talkData.tutor.available;
    talkEls.freeInput.checked = talkData.free && talkData.tutor.available;
  }
}

function talkLoadScenarios() {
  if (talkData.loading) return talkData.loading;
  const voice = state.prefs.voice;
  talkData.status = "loading";
  talkRenderList();
  talkData.loading = requestJson(`/api/scenarios?voice=${encodeURIComponent(voice)}`)
    .then((data) => {
      talkData.scenarios = Array.isArray(data && data.scenarios) ? data.scenarios.filter((scenario) => scenario && Array.isArray(scenario.turns) && scenario.turns.length) : [];
      talkData.asr = !data || data.asr_available !== false;
      talkData.voice = voice;
      talkData.status = talkData.scenarios.length ? "ready" : "error";
      talkData.error = talkData.scenarios.length ? "" : "The server has no conversations yet.";
      if (talkRuntime.scenario) talkRuntime.scenario = talkScenarioById(talkRuntime.scenario.id) || talkRuntime.scenario;
    })
    .catch((error) => {
      talkData.status = "error";
      talkData.error = error.status === 404 ? "Conversations need the latest Tower update." : error.message;
    })
    .finally(() => {
      talkData.loading = null;
      talkRenderList();
      if (talkActive()) talkRender();
      if (talkData.status === "ready" && talkData.voice !== state.prefs.voice) talkLoadScenarios();
    });
  return talkData.loading;
}

function talkRefreshTutor(force = false) {
  const now = Date.now();
  if (!force && now - talkData.tutor.checkedAt < talkConfig.tutorRefreshMs) return;
  talkData.tutor.checkedAt = now;
  requestJson("/api/tutor/status")
    .then((data) => {
      talkData.tutor = { available: Boolean(data && data.available), model: (data && data.model) || "", reason: (data && data.reason) || "", checkedAt: now };
    })
    .catch(() => {
      talkData.tutor = { available: false, model: "", reason: "", checkedAt: now };
    })
    .finally(() => {
      if (!talkData.tutor.available) talkData.free = false;
      talkRenderList();
    });
}

function talkHaltOtherModes() {
  if (typeof blindActive === "function" && blindActive() && typeof blindStop === "function") blindStop();
  if (typeof duelActive === "function" && duelActive() && typeof duelStop === "function") duelStop();
  if (typeof sprintState !== "undefined" && sprintState.active && typeof sprintStop === "function") sprintStop();
  if (typeof humActive === "function" && humActive() && typeof humStop === "function") humStop();
}

function talkResetInk() {
  state.analysis = null;
  state.analysisError = null;
  renderVerdict();
  renderScope();
  setRecordUi("idle");
  updateScopeMessage();
}

function talkSyncTransport() {
  if (!talkActive()) return;
  const hidden = els.stage.dataset.talk === "hide";
  const free = talkRuntime.mode === "free";
  if (hidden || free) {
    els.playNative.disabled = true;
    els.playHum.disabled = true;
  }
}

function talkStart(scenarioId) {
  const scenario = talkScenarioById(scenarioId);
  if (!scenario || take.session || take.pending) return false;
  talkHaltOtherModes();
  talkStopAudio();
  const wasActive = talkActive();
  talkRuntime.token += 1;
  if (!wasActive) talkRuntime.returnItem = state.current;
  const free = talkData.free && talkData.tutor.available;
  Object.assign(talkRuntime, {
    mode: free ? "free" : "scenario",
    scenario,
    turn: 0,
    phase: "waiting",
    hint: 0,
    misses: 0,
    log: [],
    results: [],
    matched: null,
    notice: null,
    picker: false,
    blob: null,
    freeNpc: null,
    last: null,
    history: [{ speaker: "npc", hanzi: scenario.turns[0].npc.hanzi }],
    learnerTurns: 0,
  });
  talkSetFlag("hide");
  talkEls.stage.hidden = false;
  talkResetInk();
  talkSyncTransport();
  talkRender({ focus: "[data-talk-hint]" });
  talkRenderList();
  talkAutoplay();
  return true;
}

function talkStop({ restore = false } = {}) {
  if (!talkActive()) return;
  talkStopAudio();
  discardTake("talk");
  talkRuntime.token += 1;
  const returnItem = talkRestoreItem();
  Object.assign(talkRuntime, {
    mode: "off",
    scenario: null,
    turn: 0,
    phase: "waiting",
    hint: 0,
    misses: 0,
    log: [],
    results: [],
    matched: null,
    notice: null,
    picker: false,
    blob: null,
    freeNpc: null,
    last: null,
    history: [],
    learnerTurns: 0,
    returnItem: null,
  });
  talkSetFlag("off");
  talkEls.stage.hidden = true;
  talkEls.stage.innerHTML = "";
  talkRenderList();
  if (restore && returnItem && state.current !== returnItem && !take.session && !take.pending) selectItem(returnItem);
  else updateTransport();
}

function talkOnSelect() {
  if (!talkActive() || talkRuntime.selecting) return;
  talkStop();
}

function talkOnPrefs() {
  if (talkData.status === "ready" && talkData.voice !== state.prefs.voice && !talkData.loading) {
    talkLoadScenarios().then(talkRefreshMatchedReference);
  }
}

function talkOnView({ name }) {
  if (talkActive() && name !== "practice") talkStop({ restore: true });
  if (name !== "talk") return;
  if (talkData.status === "error" && !talkData.loading) talkLoadScenarios();
  talkRefreshTutor();
}

async function talkFetchReference(item) {
  const voice = state.prefs.voice;
  const key = `${item.id}|${voice}`;
  if (state.referenceCache.has(key)) return state.referenceCache.get(key);
  try {
    const reference = await requestJson(`/api/scenarios/reference/${encodeURIComponent(item.id)}?voice=${encodeURIComponent(voice)}`);
    state.referenceCache.set(key, reference);
    return reference;
  } catch {
    return null;
  }
}

async function talkRefreshMatchedReference() {
  const matched = talkRuntime.matched;
  if (!talkActive() || talkRuntime.mode !== "scenario" || !matched || state.current !== matched.item) return;
  const token = talkRuntime.token;
  await talkFetchReference(matched.item);
  if (token !== talkRuntime.token || state.current !== matched.item) return;
  state.referenceStatus = "ready";
  if (state.scopeMode !== "live") renderScope();
  updateTransport();
  talkSyncTransport();
  updateScopeMessage();
}

function talkShowInk(item, analysis, blob) {
  talkRuntime.selecting = true;
  try {
    selectItem(item);
  } finally {
    talkRuntime.selecting = false;
  }
  if (blob) {
    if (state.takeUrl) URL.revokeObjectURL(state.takeUrl);
    state.takeUrl = URL.createObjectURL(blob);
  }
  state.analysis = analysis;
  state.analysisError = null;
  renderVerdict();
  renderScope({ animate: true });
  updateTransport();
  updateScopeMessage();
  emitHook("analysis", { item, result: analysis, custom: false });
}

function talkProfileFields(form) {
  if (!state.profile) return;
  form.append("f0_low_hz", String(state.profile.f0_low_hz));
  form.append("f0_high_hz", String(state.profile.f0_high_hz));
  if (state.profile.f0_median_hz) form.append("f0_median_hz", String(state.profile.f0_median_hz));
}

function talkCounts(analysis) {
  const syllables = Array.isArray(analysis && analysis.syllables) ? analysis.syllables : [];
  const judged = syllables.filter((syllable) => !syllable.unsure);
  const matched = analysis && analysis.all_tones_matched
    ? judged.length
    : judged.filter((syllable) => syllable.detected_tone === syllable.expected_tone).length;
  return { matched, total: judged.length };
}

async function scenariosHandleTake(blob) {
  if (!talkActive()) return false;
  talkStopAudio();
  if (talkOver()) {
    setScopeMode("preview");
    setRecordUi("idle");
    showToast("This scene is finished. Restart it or pick another.");
    return true;
  }
  await talkSubmit(blob, null);
  return true;
}

async function talkSubmit(blob, forcedIndex) {
  const token = talkRuntime.token;
  state.busy = true;
  state.analysisError = null;
  setRecordUi("analyzing");
  setScopeMode("preview");
  try {
    if (talkRuntime.mode === "free") await talkSubmitFree(blob, token);
    else await talkSubmitScripted(blob, token, forcedIndex);
  } catch (error) {
    if (token === talkRuntime.token) {
      if (error.status === 503) talkRefreshTutor(true);
      const text = error.status === 502
        ? "The tutor model did not answer. Try the take again."
        : error.status === 503
          ? "The tutor is not available right now. Turn off free talk to use the scripted scenes."
          : error.message;
      talkRuntime.notice = { kind: "error", text };
      talkRuntime.blob = null;
      talkRuntime.picker = false;
      talkRender();
    }
  } finally {
    state.busy = false;
    setRecordUi("idle");
    updateScopeMessage();
    talkSyncTransport();
  }
}

async function talkSubmitScripted(blob, token, forcedIndex) {
  const scenario = talkRuntime.scenario;
  const turn = talkCurrentTurn();
  const form = new FormData();
  form.append("audio", blob, "take.wav");
  form.append("turn", String(turn.index ?? talkRuntime.turn));
  form.append("misses", String(talkRuntime.misses));
  if (forcedIndex !== null && forcedIndex !== undefined) form.append("reply_index", String(forcedIndex));
  talkProfileFields(form);
  form.append("voice", state.prefs.voice);
  const data = await requestJson(`/api/scenarios/${encodeURIComponent(scenario.id)}/turn`, { method: "POST", body: form });
  if (token !== talkRuntime.token) return;
  if (data.status === "matched") {
    await talkApplyMatch(data, blob, token);
    return;
  }
  if (data.status === "asr_unavailable") {
    talkRuntime.picker = true;
    talkRuntime.blob = blob;
    talkRuntime.notice = { kind: "info", text: data.message || "Speech recognition is not available. Pick the reply you said." };
    talkRender({ focus: "[data-talk-pick]" });
    return;
  }
  talkRuntime.picker = false;
  talkRuntime.blob = null;
  talkRuntime.misses = Number.isFinite(data.misses) ? data.misses : talkRuntime.misses + 1;
  talkRuntime.hint = Math.min(talkConfig.maxHint, Math.max(talkRuntime.hint, Number(data.hint_level) || 0));
  talkRuntime.notice = { kind: "miss", transcript: data.transcript || "" };
  talkRender();
}

async function talkApplyMatch(data, blob, token) {
  const item = data.item;
  const analysis = data.analysis;
  if (!item || !analysis) throw new ApiError("The server sent an incomplete result for that turn.", 200);
  const key = `${item.id}|${state.prefs.voice}`;
  if (data.reference) state.referenceCache.set(key, data.reference);
  else await talkFetchReference(item);
  if (token !== talkRuntime.token) return;
  const counts = talkCounts(analysis);
  talkRuntime.matched = {
    item,
    analysis,
    transcript: data.transcript || "",
    forced: Boolean(data.forced),
    replyIndex: data.reply_index,
    nextTurn: data.next_turn,
    done: Boolean(data.done) || data.next_turn === null || data.next_turn === undefined,
  };
  talkRuntime.results[talkRuntime.log.length] = { score: Math.round(analysis.overall_score ?? 0), matched: counts.matched, total: counts.total };
  talkRuntime.phase = "matched";
  talkRuntime.picker = false;
  talkRuntime.blob = null;
  talkRuntime.notice = null;
  talkSetFlag("show");
  talkShowInk(item, analysis, blob);
  talkRender({ focus: "[data-talk-action=next]" });
}

async function talkSubmitFree(blob, token) {
  const scenario = talkRuntime.scenario;
  const form = new FormData();
  form.append("audio", blob, "take.wav");
  form.append("scenario_id", scenario.id);
  form.append("turn", String(talkRuntime.learnerTurns));
  form.append("history", JSON.stringify(talkRuntime.history));
  talkProfileFields(form);
  form.append("voice", state.prefs.voice);
  const data = await requestJson("/api/tutor/turn", { method: "POST", body: form });
  if (token !== talkRuntime.token) return;
  if (data.status !== "ok" || !data.item || !data.analysis) {
    talkRuntime.notice = data.status === "too_long"
      ? { kind: "info", text: "That was too long for one turn. Keep it to a short sentence." }
      : { kind: "miss", transcript: data.transcript || "" };
    talkRender();
    return;
  }
  const reply = data.reply || {};
  const spoken = data.transcript || data.item.hanzi || "";
  talkRuntime.log.push({
    npc: talkCurrentNpc(),
    you: { hanzi: spoken, score: Math.round(data.analysis.overall_score ?? 0) },
  });
  talkRuntime.history.push({ speaker: "learner", hanzi: spoken });
  if (reply.hanzi) talkRuntime.history.push({ speaker: "npc", hanzi: reply.hanzi });
  talkRuntime.freeNpc = reply.hanzi
    ? { hanzi: reply.hanzi, pinyin: reply.pinyin || "", gloss: reply.gloss || "", audio_url: reply.audio_url || "" }
    : talkRuntime.freeNpc;
  talkRuntime.last = { item: data.item, analysis: data.analysis, transcript: spoken, correction: data.correction || null };
  talkRuntime.learnerTurns += 1;
  talkRuntime.notice = null;
  talkSetFlag("show");
  talkShowInk(data.item, data.analysis, blob);
  talkRender();
  talkAutoplay();
}

function talkNext() {
  const matched = talkRuntime.matched;
  if (!talkActive() || talkRuntime.mode !== "scenario" || !matched) return;
  talkStopAudio();
  talkRuntime.log.push({ npc: talkCurrentNpc(), you: { hanzi: matched.item.hanzi, score: talkRuntime.results[talkRuntime.log.length]?.score ?? null } });
  if (matched.done) {
    talkRuntime.phase = "done";
    talkRuntime.matched = null;
    const summary = talkSummary();
    talkRecordRun(talkRuntime.scenario.id, summary.average);
    talkRenderList();
    setRecordUi("idle");
    talkRender({ focus: "[data-talk-action=restart]" });
    talkRevealLine();
    talkAutoplay();
    return;
  }
  talkRuntime.turn = Number.isFinite(matched.nextTurn) ? matched.nextTurn : talkRuntime.turn + 1;
  talkRuntime.phase = "waiting";
  talkRuntime.hint = 0;
  talkRuntime.misses = 0;
  talkRuntime.matched = null;
  talkRuntime.notice = null;
  talkRuntime.picker = false;
  talkSetFlag("hide");
  talkResetInk();
  talkSyncTransport();
  talkRender({ focus: "[data-talk-hint]" });
  talkRevealLine();
  talkAutoplay();
}

function talkSummary() {
  const rows = talkRuntime.results.filter(Boolean);
  const average = rows.length ? Math.round(rows.reduce((sum, row) => sum + row.score, 0) / rows.length) : null;
  const matched = rows.reduce((sum, row) => sum + row.matched, 0);
  const total = rows.reduce((sum, row) => sum + row.total, 0);
  return { replies: rows.length, average, matched, total };
}

function talkLogMarkup() {
  const scenario = talkRuntime.scenario;
  if (!talkRuntime.log.length) return "";
  const items = talkRuntime.log.map((entry) => {
    const score = Number.isFinite(entry.you.score)
      ? `<span class="talk-ex-score" data-status="${statusForScore(entry.you.score)}">${entry.you.score}</span>`
      : "";
    return `<li class="talk-exchange">
      <p class="talk-ex-line" data-role="npc"><span class="talk-legend">${escapeHtml(scenario.npc_role)}</span><span class="talk-ex-han" lang="zh-Hans">${escapeHtml(entry.npc.hanzi)}</span><span class="talk-ex-gloss">${escapeHtml(entry.npc.gloss || "")}</span></p>
      <p class="talk-ex-line" data-role="you"><span class="talk-legend">you</span><span class="talk-ex-han" lang="zh-Hans">${escapeHtml(entry.you.hanzi)}</span>${score}</p>
    </li>`;
  }).join("");
  return `<ol class="talk-log" aria-label="Earlier lines">${items}</ol>`;
}

function talkNpcMarkup(line) {
  const scenario = talkRuntime.scenario;
  if (!line) return "";
  const done = talkOver();
  const legend = done ? `${scenario.npc_role} · closing` : scenario.npc_role;
  return `<article class="talk-plate" data-role="npc" aria-label="${escapeHtml(`${scenario.npc_role} says`)}">
    <header class="talk-plate-head"><span class="talk-legend">${escapeHtml(legend)}</span>${talkPlayKey(line.audio_url, `Hear ${scenario.npc_role} say it`, "data-talk-npc-play")}</header>
    <p class="talk-han" lang="zh-Hans">${escapeHtml(line.hanzi)}</p>
    <p class="talk-pinyin">${talkLineSay(line, false)}</p>
    <p class="talk-gloss">${escapeHtml(line.gloss || "")}</p>
  </article>`;
}

function talkNoticeMarkup() {
  const notice = talkRuntime.notice;
  if (!notice) return `<p class="talk-notice" role="status" hidden></p>`;
  if (notice.kind === "miss") {
    const heard = notice.transcript
      ? `<span class="talk-heard">heard <span lang="zh-Hans">${escapeHtml(notice.transcript)}</span></span>`
      : `<span class="talk-heard">nothing clear heard</span>`;
    return `<p class="talk-notice" role="status" data-kind="miss"><span>Not one of the accepted replies yet.</span>${heard}</p>`;
  }
  return `<p class="talk-notice" role="status" data-kind="${notice.kind}"><span>${escapeHtml(notice.text)}</span></p>`;
}

function talkOptionMarkup(reply, index, level) {
  const gloss = level >= 1 ? `<span class="talk-option-gloss">${escapeHtml(reply.gloss || "")}</span>` : "";
  const pinyin = level >= 2 ? `<span class="talk-option-pinyin">${talkLineSay(reply, false)}</span>` : "";
  const hanzi = level >= 3 ? `<span class="talk-option-han" lang="zh-Hans">${escapeHtml(reply.hanzi)}</span>` : "";
  const play = level >= 3 ? talkPlayKey(reply.audio_url, `Hear reply ${index + 1}`) : "";
  return `<li class="talk-option" data-level="${level}"><span class="talk-option-index">${index + 1}</span><span class="talk-option-body">${hanzi}${pinyin}${gloss}</span>${play}</li>`;
}

function talkPickerMarkup(turn) {
  const buttons = turn.replies.map((reply, index) => `<button class="key talk-pick" type="button" data-talk-pick="${reply.index ?? index}"><span class="talk-pick-han" lang="zh-Hans">${escapeHtml(reply.hanzi)}</span><span class="talk-pick-gloss">${escapeHtml(reply.gloss || "")}</span></button>`).join("");
  return `<div class="talk-picker" role="group" aria-label="Which reply did you say?">${buttons}</div>`;
}

function talkYouWaitingMarkup() {
  const scenario = talkRuntime.scenario;
  const turn = talkCurrentTurn();
  const level = talkRuntime.hint;
  const replies = turn.replies || [];
  const hintKey = `<button class="key key-small talk-hint-key" type="button" data-talk-hint data-talk-action="hint" aria-label="${escapeHtml(talkConfig.hintAria[level])}"${level >= talkConfig.maxHint ? " disabled" : ""}><svg class="icon" aria-hidden="true"><use href="#icon-ear"/></svg><span>${talkConfig.hintKeys[level]}</span></button>`;
  const options = level >= 1
    ? `<ol class="talk-options" aria-label="Accepted replies">${replies.map((reply, index) => talkOptionMarkup(reply, index, level)).join("")}</ol>`
    : `<p class="talk-options-count">${replies.length} accepted ${replies.length === 1 ? "reply" : "replies"} · press record and answer</p>`;
  const picker = talkRuntime.picker ? talkPickerMarkup(turn) : "";
  return `<article class="talk-plate" data-role="you" data-state="waiting" aria-label="Your reply">
    <header class="talk-plate-head"><span class="talk-legend">you · ${escapeHtml(scenario.learner_role)}</span>${hintKey}</header>
    <p class="talk-cue">${escapeHtml(turn.cue || "Reply in Mandarin.")}</p>
    ${options}
    ${talkNoticeMarkup()}
    ${picker}
  </article>`;
}

function talkChipsMarkup(analysis) {
  const syllables = Array.isArray(analysis.syllables) ? analysis.syllables : [];
  return syllables.map((syllable) => {
    const status = syllable.status || statusForScore(syllable.score ?? 0);
    const missed = !syllable.unsure && syllable.detected_tone && syllable.detected_tone !== syllable.expected_tone;
    const heard = syllable.unsure ? "unclear" : missed ? `heard ${fieldName(syllable.detected_tone)}` : fieldWord(status, false);
    const scoreText = syllable.unsure ? "?" : String(Math.round(syllable.score ?? 0));
    const label = syllable.unsure
      ? `${syllable.pinyin_spoken}: aimed for ${toneLabel(syllable.expected_tone, syllable.tone_variant)}, tone unclear, not scored`
      : `${syllable.pinyin_spoken}: aimed for ${toneLabel(syllable.expected_tone, syllable.tone_variant)}, heard ${toneLabel(syllable.detected_tone, "canonical")}, ${status}, ${Math.round(syllable.score ?? 0)} of 100`;
    return `<li class="talk-chip" data-status="${status}" data-tone="${fieldTone(syllable.expected_tone, syllable.tone_variant)}" role="img" aria-label="${escapeHtml(label)}">${toneShape(syllable.expected_tone, syllable.tone_variant)}<span class="talk-chip-pinyin">${escapeHtml(syllable.pinyin_spoken || "")}</span><span class="talk-chip-han" lang="zh-Hans">${escapeHtml(syllable.hanzi || "")}</span><span class="talk-chip-score" aria-hidden="true">${scoreText}</span><span class="talk-chip-heard" aria-hidden="true">${escapeHtml(heard)}</span></li>`;
  }).join("");
}

function talkReadoutMarkup(analysis) {
  const overall = Math.round(analysis.overall_score ?? 0);
  const counts = talkCounts(analysis);
  const seal = analysis.all_tones_matched
    ? `<span class="talk-seal" role="img" aria-label="All tones matched"><span lang="zh-Hans" aria-hidden="true">准</span></span>`
    : "";
  return `<div class="talk-readout"><span class="talk-score" data-status="${statusForScore(overall)}" aria-label="Score ${overall} of 100">${overall}</span><span class="talk-readout-text">${counts.matched} of ${counts.total} tones matched</span>${seal}</div>`;
}

function talkYouMatchedMarkup() {
  const scenario = talkRuntime.scenario;
  const matched = talkRuntime.matched;
  const turn = talkCurrentTurn();
  const reply = (turn.replies || []).find((candidate) => candidate.index === matched.replyIndex);
  const gloss = (reply && reply.gloss) || matched.item.english || "";
  const heard = matched.transcript && !matched.forced
    ? `<p class="talk-heard-line">heard <span lang="zh-Hans">${escapeHtml(matched.transcript)}</span></p>`
    : "";
  const last = matched.done ? "Finish" : "Next line";
  return `<article class="talk-plate" data-role="you" data-state="matched" aria-label="Your reply">
    <header class="talk-plate-head"><span class="talk-legend">you · ${escapeHtml(scenario.learner_role)}${matched.forced ? " · picked" : ""}</span></header>
    <p class="talk-han" lang="zh-Hans">${escapeHtml(matched.item.hanzi || "")}</p>
    <p class="talk-gloss">${escapeHtml(gloss)}</p>
    ${heard}
    ${talkReadoutMarkup(matched.analysis)}
    <ul class="talk-chips" aria-label="Per syllable result">${talkChipsMarkup(matched.analysis)}</ul>
    <div class="talk-actions"><button class="key key-primary" type="button" data-talk-action="next"><span>${last}</span></button></div>
  </article>`;
}

function talkCorrectionMarkup(last) {
  const correction = last.correction;
  if (!correction) return `<p class="talk-correction" data-kind="clean">No tone to fix in that line.</p>`;
  const syllable = Array.isArray(last.analysis.syllables) ? last.analysis.syllables[correction.syllable_index] : null;
  const score = syllable && !syllable.unsure && Number.isFinite(syllable.score) ? `<span class="talk-correction-score" data-status="${statusForScore(syllable.score)}">${Math.round(syllable.score)}</span>` : "";
  const heard = correction.detected_tone ? toneLetter(correction.detected_tone, "canonical", "tone-letter talk-letter") : `<span class="talk-chip-none">–</span>`;
  return `<div class="talk-correction" data-kind="fix">
    <span class="talk-correction-syl"><span class="talk-chip-han" lang="zh-Hans">${escapeHtml(correction.hanzi || "")}</span><span class="talk-chip-pinyin" lang="zh-Hans">${escapeHtml(correction.pinyin_spoken || "")}</span></span>
    <span class="talk-chip-tones" aria-label="aimed for tone ${correction.expected_tone}, heard ${correction.detected_tone ? `tone ${correction.detected_tone}` : "no clear tone"}">${toneLetter(correction.expected_tone, "canonical", "tone-letter talk-letter")}<i>›</i>${heard}</span>
    ${score}
    <span class="talk-correction-note">${escapeHtml(correction.note || "")}</span>
  </div>`;
}

function talkYouFreeMarkup() {
  const scenario = talkRuntime.scenario;
  const last = talkRuntime.last;
  const prompt = last ? "Your turn again. Say anything." : "Say anything in reply. The tutor answers and picks one tone to fix.";
  const lastBlock = last
    ? `<div class="talk-last"><p class="talk-legend">your last line</p><p class="talk-han talk-han-small" lang="zh-Hans">${escapeHtml(last.transcript)}</p>${talkReadoutMarkup(last.analysis)}<ul class="talk-chips" aria-label="Per syllable result">${talkChipsMarkup(last.analysis)}</ul>${talkCorrectionMarkup(last)}</div>`
    : "";
  return `<article class="talk-plate" data-role="you" data-state="free" aria-label="Your reply">
    <header class="talk-plate-head"><span class="talk-legend">you · ${escapeHtml(scenario.learner_role)}</span></header>
    <p class="talk-cue">${prompt}</p>
    ${talkNoticeMarkup()}
    ${lastBlock}
  </article>`;
}

function talkDoneMarkup() {
  const summary = talkSummary();
  const readout = (value, label) => `<div class="talk-summary-readout"><dt>${label}</dt><dd>${value}</dd></div>`;
  return `<section class="talk-summary" aria-label="Scene summary">
    <dl class="talk-summary-readouts">
      ${readout(String(summary.replies), summary.replies === 1 ? "reply" : "replies")}
      ${readout(summary.average === null ? "–" : String(summary.average), "average score")}
      ${readout(summary.total ? `${summary.matched}/${summary.total}` : "–", "tones matched")}
    </dl>
    <div class="talk-actions">
      <button class="key" type="button" data-talk-action="exit">Leave scene</button>
      <button class="key key-primary" type="button" data-talk-action="restart" id="talk-restart"><svg class="icon" aria-hidden="true"><use href="#icon-replay"/></svg><span>Play again</span></button>
    </div>
  </section>`;
}

function talkPrompt() {
  if (talkRuntime.mode !== "scenario") return "";
  return talkCurrentTurn()?.cue || "";
}

function talkRender({ focus } = {}) {
  if (!talkEls.stage || !talkActive()) return;
  const scenario = talkRuntime.scenario;
  const free = talkRuntime.mode === "free";
  const done = !free && talkRuntime.phase === "done";
  const progress = free
    ? "free talk"
    : done
      ? "closing line"
      : `turn ${Math.min(talkRuntime.log.length + 1, scenario.turns.length)} / ${scenario.turns.length}`;
  let youPlate = "";
  if (free) youPlate = talkYouFreeMarkup();
  else if (!done) youPlate = talkRuntime.phase === "matched" && talkRuntime.matched ? talkYouMatchedMarkup() : talkYouWaitingMarkup();
  talkEls.stage.setAttribute("aria-label", `Conversation: ${scenario.title}`);
  talkEls.stage.dataset.phase = free ? "free" : talkRuntime.phase;
  talkEls.stage.innerHTML = `<header class="talk-head">
    <h2 class="talk-title"><span lang="zh-Hans">${escapeHtml(scenario.title_hanzi)}</span><span class="talk-title-latin">${escapeHtml(scenario.title)}</span></h2>
    <span class="talk-progress">${progress}</span>
    <button class="key key-small key-ghost" type="button" data-talk-action="exit">Leave scene</button>
  </header>
  <p class="talk-setting">${escapeHtml(scenario.setting)}</p>
  ${talkLogMarkup()}
  <div class="talk-turn">${talkNpcMarkup(talkCurrentNpc())}${youPlate}</div>
  ${done ? talkDoneMarkup() : ""}`;
  if (scopeClosed() && state.scopeMode !== "live") renderScope();
  if (focus) {
    const node = talkEls.stage.querySelector(focus);
    if (node) node.focus({ preventScroll: true });
  }
}

function talkOnListClick(event) {
  const retry = event.target.closest("[data-talk-retry]");
  if (retry) {
    talkLoadScenarios();
    return;
  }
  const row = event.target.closest("[data-scenario-id]");
  if (!row) return;
  if (talkStart(row.dataset.scenarioId)) revealStage();
}

function talkOnStageClick(event) {
  const play = event.target.closest("[data-talk-play]");
  if (play) {
    talkPlay(play.dataset.talkPlay, play);
    return;
  }
  const pick = event.target.closest("[data-talk-pick]");
  if (pick) {
    const blob = talkRuntime.blob;
    if (blob && !state.busy) talkSubmit(blob, Number(pick.dataset.talkPick));
    return;
  }
  const action = event.target.closest("[data-talk-action]");
  if (!action) return;
  const name = action.dataset.talkAction;
  if (name === "hint") {
    talkRuntime.hint = Math.min(talkConfig.maxHint, talkRuntime.hint + 1);
    talkRender({ focus: talkRuntime.hint >= talkConfig.maxHint ? "[data-talk-play]" : "[data-talk-hint]" });
  } else if (name === "next") {
    talkNext();
  } else if (name === "restart") {
    if (talkRuntime.scenario) talkStart(talkRuntime.scenario.id);
  } else if (name === "exit") {
    talkStop({ restore: true });
  }
}

function talkOnFreeChange() {
  talkData.free = Boolean(talkEls.freeInput.checked) && talkData.tutor.available;
  if (talkActive() && talkRuntime.scenario) talkStart(talkRuntime.scenario.id);
}

function scenariosInit() {
  talkEls.stage = document.getElementById("talk-stage");
  talkEls.list = document.getElementById("list-talk");
  talkEls.free = document.getElementById("talk-free");
  talkEls.freeInput = document.getElementById("talk-free-input");
  talkEls.hint = document.getElementById("talk-hint");
  if (!talkEls.stage || !talkEls.list || !talkEls.freeInput) return;
  els.stage.dataset.talk = "off";
  talkEls.list.addEventListener("click", talkOnListClick);
  talkEls.stage.addEventListener("click", talkOnStageClick);
  talkEls.freeInput.addEventListener("change", talkOnFreeChange);
  onHook("select", talkOnSelect);
  onHook("prefs", talkOnPrefs);
  onHook("view", talkOnView);
  onHook("curriculum", talkRenderList);
  talkRenderList();
  talkLoadScenarios();
  talkRefreshTutor(true);
}
