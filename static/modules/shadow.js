"use strict";

const shadowConfig = {
  modes: [
    { id: "overlap", label: "speak along", hint: "Speak together with the example voice. Wear headphones, or the microphone hears the example voice too." },
    { id: "echo", label: "echo", hint: "Listen to the whole phrase, then repeat it right after the example voice stops." },
  ],
  countSteps: 3,
  countStepMs: 650,
  overlapMarginMs: 800,
  echoTrimPadMs: 80,
  echoMaxFactor: 1.6,
  echoMaxPadMs: 1800,
  echoSilenceMs: 1100,
  echoVoiceRms: 0.02,
  echoMinVoiceMs: 150,
  readyTimeoutMs: 3500,
  playingTimeoutMs: 400,
  staffHeight: 260,
  stripHeight: 182,
  laneGap: 30,
  laneMinSpacing: 40,
  barTop: 10,
  barHalf: 30,
  barMaxRatio: 2,
  verdictLabels: { even: "even", rushed: "rushed", dragged: "dragged" },
  pauseLabels: { extra: "extra pause", missing: "no pause", matched: "pause" },
  busyPhases: ["opening", "count", "overlap", "listen", "echo", "analyzing"],
  tooShort: "That take was too short. Start again and speak the whole phrase.",
  audioFailed: "That audio could not be played. The voice file may still be generating, so try again in a moment.",
};

const shadowState = {
  open: false,
  phase: "setup",
  mode: "overlap",
  item: null,
  token: 0,
  session: null,
  captureAt: 0,
  audio: null,
  phaseAt: 0,
  heard: false,
  lastVoiceAt: 0,
  trimMs: 0,
  count: 0,
  result: null,
  error: "",
  takeUrl: null,
  player: null,
  playerButton: null,
};

const shadowEls = {};

function shadowEligible(item) {
  if (!item) return false;
  if (state.custom && state.custom.item === item) return false;
  return item.category === "pack" || (item.syllables || []).length >= 5;
}

function shadowBusy() {
  return shadowState.open && shadowConfig.busyPhases.includes(shadowState.phase);
}

function shadowModeConfig(id) {
  return shadowConfig.modes.find((mode) => mode.id === id) || shadowConfig.modes[0];
}

function shadowInit() {
  shadowEls.open = document.getElementById("shadow-open");
  shadowEls.stage = document.getElementById("shadow-stage");
  if (!shadowEls.open || !shadowEls.stage) return;
  shadowEls.open.addEventListener("click", shadowOpen);
  shadowEls.stage.addEventListener("click", shadowOnClick);
  shadowEls.stage.addEventListener("change", shadowOnChange);
  shadowEls.stage.addEventListener("keydown", shadowOnKeydown);
  window.addEventListener("resize", shadowOnResize);
  onHook("select", shadowOnSelect);
  onHook("curriculum", shadowSync);
}

function shadowOnSelect() {
  if (shadowState.open && shadowState.item !== state.current) shadowClose();
  shadowSync();
}

function shadowSync() {
  if (!shadowEls.open) return;
  shadowEls.open.hidden = !shadowEligible(state.current);
  shadowEls.open.setAttribute("aria-expanded", String(shadowState.open));
  if (shadowState.open && !shadowEligible(state.current)) shadowClose();
}

function shadowOtherModeActive() {
  const checks = ["talkActive", "sprintActive", "blindActive", "duelActive"];
  return checks.some((name) => typeof globalThis[name] === "function" && globalThis[name]());
}

function shadowOpen() {
  if (!shadowEligible(state.current)) return;
  if (shadowOtherModeActive()) {
    showToast("Finish or leave the current mode before shadowing.");
    return;
  }
  if (shadowState.open) {
    shadowEls.stage.scrollIntoView?.({ block: "nearest" });
    return;
  }
  stopAllAudio();
  shadowState.open = true;
  shadowState.item = state.current;
  shadowSet("setup");
  shadowSync();
  const first = shadowEls.stage.querySelector("input:checked");
  if (first) first.focus();
}

function shadowClose() {
  shadowRelease();
  shadowState.token += 1;
  shadowState.open = false;
  shadowState.item = null;
  shadowState.result = null;
  shadowState.error = "";
  shadowDropTake();
  shadowSet("setup");
  shadowSync();
}

function shadowDropTake() {
  if (shadowState.takeUrl) URL.revokeObjectURL(shadowState.takeUrl);
  shadowState.takeUrl = null;
}

function shadowRelease() {
  shadowStopPlayer();
  if (shadowState.session) {
    shadowState.session.cancel();
    shadowState.session = null;
  }
  const audio = shadowState.audio;
  if (audio) {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    shadowState.audio = null;
  }
}

function shadowAbort() {
  shadowState.token += 1;
  shadowRelease();
  shadowSet("setup");
}

function shadowSet(phase) {
  shadowState.phase = phase;
  shadowState.phaseAt = performance.now();
  if (els.record) els.record.inert = shadowBusy();
  shadowRender();
}

function shadowOnClick(event) {
  const action = event.target.closest("[data-shadow-action]");
  if (!action) return;
  const name = action.dataset.shadowAction;
  if (name === "close") shadowClose();
  else if (name === "start") shadowStart();
  else if (name === "cancel") shadowAbort();
  else if (name === "done") shadowFinish(shadowState.token);
  else if (name === "again") {
    shadowState.result = null;
    shadowState.error = "";
    shadowRelease();
    shadowDropTake();
    shadowSet("setup");
  } else if (name === "play-native" || name === "play-take") shadowTogglePlayer(name === "play-take" ? "take" : "native", action);
}

function shadowOnChange(event) {
  const input = event.target.closest("input[name=shadow-mode]");
  if (!input || shadowBusy()) return;
  shadowState.mode = shadowModeConfig(input.value).id;
  shadowRender();
  const checked = shadowEls.stage.querySelector("input[name=shadow-mode]:checked");
  if (checked) checked.focus();
}

function shadowOnKeydown(event) {
  if (event.key !== "Escape") return;
  event.stopPropagation();
  if (shadowBusy()) shadowAbort();
  else shadowClose();
}

let shadowResizeFrame = 0;
function shadowOnResize() {
  if (!shadowState.open || shadowState.phase !== "result" || shadowResizeFrame) return;
  shadowResizeFrame = window.requestAnimationFrame(() => {
    shadowResizeFrame = 0;
    shadowDraw(false);
  });
}

function shadowNativeUrl(item) {
  return api.referenceAudioUrl(item.id, state.prefs.voice);
}

function shadowPrepareAudio(item) {
  const audio = new Audio(shadowNativeUrl(item));
  audio.preload = "auto";
  const ready = new Promise((resolve) => {
    audio.addEventListener("canplaythrough", () => resolve(true), { once: true });
    audio.addEventListener("error", () => resolve(false), { once: true });
    window.setTimeout(() => resolve(true), shadowConfig.readyTimeoutMs);
  });
  audio.load();
  return { audio, ready };
}

function shadowSleep(ms, token) {
  return new Promise((resolve) => {
    window.setTimeout(() => resolve(token === shadowState.token), ms);
  });
}

async function shadowPlayAudio(audio) {
  const playing = new Promise((resolve) => {
    audio.addEventListener("playing", () => resolve(performance.now()), { once: true });
    window.setTimeout(() => resolve(performance.now()), shadowConfig.playingTimeoutMs);
  });
  const ended = new Promise((resolve) => {
    audio.addEventListener("ended", () => resolve(true), { once: true });
    audio.addEventListener("error", () => resolve(false), { once: true });
  });
  try {
    await audio.play();
  } catch {
    return null;
  }
  return { startedAt: await playing, ended };
}

async function shadowStart() {
  if (shadowBusy() || !shadowState.open) return;
  const item = shadowState.item;
  if (!shadowEligible(item) || state.current !== item) return;
  if (take.session || take.pending || state.busy) {
    showToast("Finish the current take before shadowing.");
    return;
  }
  const problem = micSupportProblem();
  if (problem) {
    showMicBanner(problem);
    return;
  }
  stopAllAudio();
  shadowDropTake();
  shadowState.result = null;
  shadowState.error = "";
  const token = (shadowState.token += 1);
  const mode = shadowState.mode;
  shadowState.heard = false;
  shadowSet("opening");
  const { audio, ready } = shadowPrepareAudio(item);
  shadowState.audio = audio;
  let session;
  try {
    session = await openCapture((reading, active) => shadowOnFrame(reading, active, token));
  } catch (error) {
    if (token !== shadowState.token) return;
    shadowRelease();
    showMicBanner(describeMicError(error));
    shadowSet("setup");
    return;
  }
  if (token !== shadowState.token) {
    session.cancel();
    return;
  }
  hideMicBanner();
  shadowState.session = session;
  shadowState.captureAt = performance.now();
  if (!(await shadowCountIn(token))) return;
  if (!(await ready)) {
    shadowFail(token, shadowConfig.audioFailed);
    return;
  }
  if (mode === "overlap") await shadowRunOverlap(token);
  else await shadowRunEcho(token);
}

async function shadowCountIn(token) {
  shadowSet("count");
  for (let step = shadowConfig.countSteps; step >= 1; step -= 1) {
    shadowState.count = step;
    shadowUpdateCount();
    if (!(await shadowSleep(shadowConfig.countStepMs, token))) return false;
  }
  return true;
}

function shadowFail(token, message) {
  if (token !== shadowState.token) return;
  shadowRelease();
  showToast(message);
  shadowSet("setup");
}

async function shadowRunOverlap(token) {
  const audio = shadowState.audio;
  if (!audio) return;
  const run = await shadowPlayAudio(audio);
  if (token !== shadowState.token) return;
  if (!run) {
    shadowFail(token, shadowConfig.audioFailed);
    return;
  }
  const leadMs = Math.max(0, run.startedAt - shadowState.captureAt);
  shadowSet("overlap");
  if (!(await run.ended)) {
    shadowFail(token, shadowConfig.audioFailed);
    return;
  }
  if (!(await shadowSleep(shadowConfig.overlapMarginMs, token))) return;
  shadowFinish(token, leadMs);
}

async function shadowRunEcho(token) {
  const audio = shadowState.audio;
  if (!audio) return;
  shadowSet("listen");
  const run = await shadowPlayAudio(audio);
  if (token !== shadowState.token) return;
  if (!run) {
    shadowFail(token, shadowConfig.audioFailed);
    return;
  }
  const nativeMs = (Number.isFinite(audio.duration) ? audio.duration : 0) * 1000;
  if (!(await run.ended)) {
    shadowFail(token, shadowConfig.audioFailed);
    return;
  }
  if (token !== shadowState.token) return;
  shadowState.trimMs = performance.now() - shadowState.captureAt + shadowConfig.echoTrimPadMs;
  shadowState.heard = false;
  shadowSet("echo");
  const limit = nativeMs * shadowConfig.echoMaxFactor + shadowConfig.echoMaxPadMs;
  if (await shadowSleep(limit, token)) shadowFinish(token);
}

function shadowOnFrame(reading, session, token) {
  if (token !== shadowState.token || session !== shadowState.session) return;
  const phase = shadowState.phase;
  if (phase !== "overlap" && phase !== "echo") return;
  const now = performance.now();
  const level = Math.min(1, (reading.rms || 0) * 7).toFixed(3);
  if (shadowEls.meter) shadowEls.meter.style.setProperty("--level", level);
  if (shadowEls.timer) shadowEls.timer.textContent = `${((now - shadowState.phaseAt) / 1000).toFixed(1)} s`;
  if (phase !== "echo") return;
  if (now - shadowState.phaseAt < shadowConfig.echoMinVoiceMs) return;
  if ((reading.rms || 0) > shadowConfig.echoVoiceRms) {
    shadowState.heard = true;
    shadowState.lastVoiceAt = now;
  } else if (shadowState.heard && now - shadowState.lastVoiceAt > shadowConfig.echoSilenceMs) {
    shadowFinish(token);
  }
}

function shadowFinish(token, leadMs = null) {
  if (token !== shadowState.token || !shadowState.session) return;
  if (shadowState.phase !== "overlap" && shadowState.phase !== "echo") return;
  const mode = shadowState.phase === "echo" ? "echo" : "overlap";
  const session = shadowState.session;
  shadowState.session = null;
  const trimMs = shadowState.trimMs;
  const { samples, sampleRate } = session.stop();
  shadowRelease();
  const from = mode === "echo" ? Math.min(samples.length, Math.floor((trimMs / 1000) * sampleRate)) : 0;
  const take = samples.subarray(from);
  if (take.length / sampleRate < MIN_TAKE_SECONDS) {
    shadowState.token += 1;
    showToast(shadowConfig.tooShort);
    shadowSet("setup");
    return;
  }
  shadowSubmit(samplesToWav(take, sampleRate), mode, mode === "overlap" ? leadMs : null);
}

function shadowForm(blob, mode, leadMs) {
  const form = new FormData();
  form.append("audio", blob, "take.wav");
  form.append("voice", state.prefs.voice);
  form.append("mode", mode);
  if (mode === "overlap" && Number.isFinite(leadMs)) form.append("lead_ms", String(Math.round(leadMs)));
  if (state.profile) {
    form.append("f0_low_hz", String(state.profile.f0_low_hz));
    form.append("f0_high_hz", String(state.profile.f0_high_hz));
    if (state.profile.f0_median_hz) form.append("f0_median_hz", String(state.profile.f0_median_hz));
  }
  return form;
}

async function shadowSubmit(blob, mode = shadowState.mode, leadMs = null) {
  const item = shadowState.item || state.current;
  if (!shadowEligible(item)) return null;
  shadowRelease();
  const token = (shadowState.token += 1);
  shadowState.open = true;
  shadowState.item = item;
  shadowState.mode = shadowModeConfig(mode).id;
  shadowDropTake();
  shadowState.takeUrl = URL.createObjectURL(blob);
  shadowState.error = "";
  shadowState.result = null;
  shadowSet("analyzing");
  shadowSync();
  let result;
  try {
    result = await requestJson(`/api/shadow/${encodeURIComponent(item.id)}`, { method: "POST", body: shadowForm(blob, shadowState.mode, leadMs) });
  } catch (error) {
    if (token !== shadowState.token) return null;
    shadowState.error = error.message || "The shadowing take could not be analysed.";
    shadowSet("error");
    return null;
  }
  if (token !== shadowState.token || state.current !== item) return null;
  shadowState.result = result;
  shadowSet("result");
  return result;
}

function shadowStopPlayer() {
  const player = shadowState.player;
  if (player) {
    player.pause();
    player.removeAttribute("src");
    player.load();
  }
  if (shadowState.playerButton) shadowState.playerButton.dataset.playing = "false";
  shadowState.player = null;
  shadowState.playerButton = null;
}

function shadowTogglePlayer(kind, button) {
  const same = shadowState.playerButton === button;
  stopAllAudio();
  if (same) return;
  const url = kind === "take" ? shadowState.takeUrl : shadowNativeUrl(shadowState.item);
  if (!url) return;
  const audio = new Audio(url);
  shadowState.player = audio;
  shadowState.playerButton = button;
  button.dataset.playing = "true";
  audio.addEventListener("ended", () => {
    if (shadowState.player === audio) shadowStopPlayer();
  });
  audio.addEventListener("error", () => {
    if (shadowState.player !== audio) return;
    shadowStopPlayer();
    showToast(shadowConfig.audioFailed);
  });
  audio.play().catch(() => {
    if (shadowState.player === audio) shadowStopPlayer();
  });
}

function shadowHeadMarkup(keys) {
  const mode = shadowModeConfig(shadowState.mode);
  const tag = shadowState.phase === "result" && shadowState.result ? `<span class="shadow-tag">${escapeHtml(mode.label)} · ${shadowState.result.voice === "male" ? "男 Yunxi" : "女 Xiaoxiao"}</span>` : "";
  return `<div class="shadow-head"><h2 class="shadow-title">shadowing${tag}</h2><div class="shadow-head-keys">${keys}</div></div>`;
}

function shadowCloseKey() {
  return `<button class="key key-small key-ghost" type="button" data-shadow-action="close">close</button>`;
}

function shadowSetupMarkup() {
  const options = shadowConfig.modes
    .map((mode) => `<label class="voice-option"><input type="radio" name="shadow-mode" value="${mode.id}"${mode.id === shadowState.mode ? " checked" : ""}><span>${escapeHtml(mode.label)}</span></label>`)
    .join("");
  return `${shadowHeadMarkup(shadowCloseKey())}
    <div class="shadow-setup">
      <div class="voice-switch" role="radiogroup" aria-label="Shadowing mode">${options}</div>
      <p class="shadow-hint" id="shadow-hint">${escapeHtml(shadowModeConfig(shadowState.mode).hint)}</p>
      <button class="key key-primary" type="button" data-shadow-action="start" aria-describedby="shadow-hint"><svg class="icon" aria-hidden="true"><use href="#icon-mic"/></svg><span>start with a count-in</span></button>
    </div>`;
}

function shadowRunMarkup() {
  const phase = shadowState.phase;
  const cues = {
    opening: ["opening microphone…", "wait"],
    count: ["get ready", ""],
    overlap: ["speak along now", "you"],
    listen: ["listen to the whole phrase", "listen"],
    echo: ["your turn · repeat it", "you"],
    analyzing: ["reading your contour and rhythm…", "wait"],
  };
  const [cue, tone] = cues[phase];
  const counting = phase === "count";
  const live = phase === "overlap" || phase === "echo";
  const stop = phase === "echo" ? `<button class="key key-small" type="button" data-shadow-action="done">done</button>` : phase === "analyzing" ? "" : `<button class="key key-small key-ghost" type="button" data-shadow-action="cancel">cancel</button>`;
  return `${shadowHeadMarkup("")}
    <div class="shadow-run" data-phase="${phase}" data-cue="${tone}">
      <span class="shadow-count" aria-hidden="true">${counting ? shadowState.count : ""}</span>
      <p class="shadow-cue" role="status">${escapeHtml(cue)}</p>
      ${live ? `<span class="shadow-meter" aria-hidden="true"><span></span></span><span class="shadow-timer" aria-hidden="true">0.0 s</span>` : ""}
      ${stop}
    </div>`;
}

function shadowErrorMarkup() {
  return `${shadowHeadMarkup(shadowCloseKey())}
    <div class="shadow-error" role="alert"><svg class="icon" aria-hidden="true"><use href="#icon-alert"/></svg><div><p class="shadow-error-title">The take could not be analysed</p><p class="shadow-error-body">${escapeHtml(shadowState.error)}</p></div></div>
    <div class="shadow-keys"><button class="key key-small" type="button" data-shadow-action="again">try again</button></div>`;
}

function shadowNumber(value, digits = 1) {
  return Number(value).toFixed(digits);
}

function shadowReadoutMarkup(result) {
  const rhythm = result.rhythm;
  const tempo = rhythm.tempo;
  const items = [
    { label: "rhythm", value: String(rhythm.rhythm_score), note: "of 100", status: statusForScore(rhythm.rhythm_score) },
    { label: "tempo", value: `${shadowNumber(tempo.user_syll_per_s)} / s`, note: `native ${shadowNumber(tempo.native_syll_per_s)} / s · ${tempo.verdict}`, status: tempo.verdict === "matched" ? "great" : "close" },
  ];
  if (rhythm.onset_lag_ms !== null && rhythm.onset_lag_ms !== undefined) {
    const lag = rhythm.onset_lag_ms;
    items.push({ label: "onset lag", value: `${lag > 0 ? "+" : ""}${Math.round(lag)} ms`, note: lag > 0 ? "after the example voice" : "ahead of the example voice", status: "" });
  }
  items.push({ label: "tones", value: String(Math.round(result.user.overall_score)), note: "of 100", status: statusForScore(result.user.overall_score) });
  return `<dl class="shadow-readouts">${items
    .map((item) => `<div class="shadow-readout"><dt>${escapeHtml(item.label)}</dt><dd data-status="${item.status}">${escapeHtml(item.value)}</dd><dd class="shadow-readout-note">${escapeHtml(item.note)}</dd></div>`)
    .join("")}</dl>`;
}

function shadowCaption(result) {
  const rows = result.rhythm.syllables.map((row) => `${row.pinyin}: ${row.verdict}, ${shadowNumber(row.share_ratio, 2)} times its native share`);
  const pauses = result.rhythm.pauses.map((pause) => `${shadowConfig.pauseLabels[pause.verdict]} after syllable ${pause.after_index + 1}: you ${Math.round(pause.user_ms)} ms, native ${Math.round(pause.native_ms)} ms`);
  return `Your pitch laid over the example curve, aligned per syllable, with a rhythm strip below. ${[...rows, ...pauses].join("; ")}.`;
}

function shadowLong(result) {
  return result.overlay.native_spans.length >= SCOPE_LONG_FROM;
}

function shadowResultMarkup() {
  const result = shadowState.result;
  const count = result.overlay.native_spans.length;
  const long = shadowLong(result);
  const minWidth = long ? `min-width:${count * SCOPE_MIN_PER_SYLLABLE + SCOPE_GUTTER}px;` : "";
  const height = shadowConfig.staffHeight + shadowConfig.stripHeight;
  const keys = `<button class="key key-small" type="button" data-shadow-action="again">again</button>${shadowCloseKey()}`;
  return `${shadowHeadMarkup(keys)}
    <figure class="scope shadow-scope">
      <div class="scope-head">
        <ul class="scope-legend" aria-label="Chart legend">
          <li><span class="swatch swatch-native" aria-hidden="true"></span>example</li>
          <li><span class="swatch swatch-voice" aria-hidden="true"></span>you</li>
        </ul>
      </div>
      <div class="scope-scroll" id="shadow-scroll" data-long="${long}" tabindex="${long ? 0 : -1}">
        <div class="scope-plot shadow-plot" id="shadow-plot" style="${minWidth}height:${height}px">
          <svg class="staff" id="shadow-staff" role="img" aria-labelledby="shadow-caption" data-native="on"></svg>
        </div>
      </div>
      <figcaption class="visually-hidden" id="shadow-caption">${escapeHtml(shadowCaption(result))}</figcaption>
    </figure>
    ${shadowReadoutMarkup(result)}
    <p class="shadow-summary">${escapeHtml(result.rhythm.summary)}</p>
    <div class="shadow-keys">
      <button class="key key-small" type="button" data-shadow-action="play-native"><svg class="icon" aria-hidden="true"><use href="#icon-speaker"/></svg><span>example</span></button>
      <button class="key key-small" type="button" data-shadow-action="play-take"><svg class="icon" aria-hidden="true"><use href="#icon-replay"/></svg><span>your take</span></button>
    </div>`;
}

function shadowRender() {
  const stage = shadowEls.stage;
  if (!stage) return;
  stage.hidden = !shadowState.open;
  stage.dataset.phase = shadowState.phase;
  if (!shadowState.open) {
    stage.innerHTML = "";
    return;
  }
  const phase = shadowState.phase;
  if (phase === "setup") stage.innerHTML = shadowSetupMarkup();
  else if (phase === "result" && shadowState.result) stage.innerHTML = shadowResultMarkup();
  else if (phase === "error") stage.innerHTML = shadowErrorMarkup();
  else stage.innerHTML = shadowRunMarkup();
  shadowEls.meter = stage.querySelector(".shadow-meter");
  shadowEls.timer = stage.querySelector(".shadow-timer");
  shadowEls.count = stage.querySelector(".shadow-count");
  if (phase === "result") shadowDraw(true);
}

function shadowUpdateCount() {
  if (shadowEls.count) shadowEls.count.textContent = String(shadowState.count);
}

function shadowColumnCenter(spans, xOf, index) {
  return (xOf(spans[index].start) + xOf(spans[index].end)) / 2;
}

function shadowBoundaryX(spans, xOf, index) {
  return xOf((spans[index].end + spans[index + 1].start) / 2);
}

function shadowStaffMarkup(result, width) {
  const geometry = scopeGeometry(width, shadowConfig.staffHeight);
  const spans = result.overlay.native_spans;
  const view = viewAround(spans);
  const xOf = (norm) => geometry.left + ((norm - view.start) / (view.end - view.start)) * geometry.plotWidth;
  const height = shadowConfig.staffHeight + shadowConfig.stripHeight;
  const statusOf = (index) => result.user.syllables[index]?.status || "close";
  const parts = [`<defs><clipPath id="shadow-clip"><rect x="${geometry.left}" y="0" width="${geometry.plotWidth}" height="${height}"/></clipPath></defs>`];

  for (let level = 5; level >= 1; level -= 1) {
    const y = geometry.y(level).toFixed(1);
    parts.push(`<line class="staff-line" data-level="${level}" x1="${geometry.left}" y1="${y}" x2="${width - 14}" y2="${y}"/>`);
    parts.push(
      geometry.compact
        ? `<text class="staff-label staff-label-level" x="8" y="${y}" dy="4">${level}</text>`
        : `<text class="staff-label" x="10" y="${y}" dy="4"><tspan class="staff-label-level">${level}</tspan><tspan dx="6">${CHAO_LEVEL_NAMES[level]}</tspan></text>`,
    );
  }

  const dividerBottom = height - 8;
  parts.push(`<g clip-path="url(#shadow-clip)">`);
  spans.slice(1).forEach((_, index) => {
    const x = shadowBoundaryX(spans, xOf, index).toFixed(1);
    parts.push(`<line class="staff-divider" x1="${x}" y1="${geometry.top - 4}" x2="${x}" y2="${dividerBottom}"/>`);
  });
  const native = result.overlay.native_points.map((point) => ({ x: point.t, chao: point.chao }));
  parts.push(`<path class="native-curve" d="${segmentsToPath(native, xOf, geometry)}"/>`);
  const model = {
    syllables: spans.map((span, index) => ({ span, status: statusOf(index) })),
    voice: result.overlay.user_points.map((point) => ({ x: point.t, chao: point.chao })),
  };
  voiceSegments(model).forEach((segment) => {
    parts.push(`<path class="voice-curve" data-status="${segment.status}" data-order="${segment.order}" pathLength="1" d="${polylinePath(segment.points.map((point) => [xOf(point.x), geometry.y(point.chao)]))}"/>`);
  });
  parts.push(`</g>`);

  const nativeSyllables = result.native.syllables;
  spans.forEach((_, index) => {
    const center = shadowColumnCenter(spans, xOf, index);
    if (center < geometry.left || center > width) return;
    const label = nativeSyllables[index];
    parts.push(`<text class="staff-syllable-label" x="${center.toFixed(1)}" y="18" text-anchor="middle">${escapeHtml(label?.hanzi || "")}</text>`);
    parts.push(`<text class="staff-syllable-pinyin" x="${center.toFixed(1)}" y="34" text-anchor="middle">${escapeHtml(label?.pinyin || "")}</text>`);
  });

  parts.push(shadowStripMarkup(result, geometry, xOf, spans, width));
  return parts.join("");
}

function shadowStripMarkup(result, geometry, xOf, spans, width) {
  const top = shadowConfig.staffHeight;
  const barTop = top + shadowConfig.barTop;
  const base = barTop + shadowConfig.barHalf;
  const ratioY = base + shadowConfig.barHalf + 16;
  const verdictY = ratioY + 15;
  const pauseY = verdictY + shadowConfig.laneGap + 14;
  const parts = [];
  if (!geometry.compact) {
    parts.push(`<text class="staff-label" x="10" y="${barTop + 6}">longer</text>`);
    parts.push(`<text class="staff-label" x="10" y="${base}" dy="4">example pace</text>`);
    parts.push(`<text class="staff-label" x="10" y="${base + shadowConfig.barHalf}">shorter</text>`);
    parts.push(`<text class="staff-label" x="10" y="${pauseY + 16}">pauses</text>`);
  }
  let lane = 0;
  let lastCenter = -Infinity;
  parts.push(`<line class="shadow-baseline" x1="${geometry.left}" y1="${base}" x2="${width - 14}" y2="${base}"/>`);
  result.rhythm.syllables.forEach((row) => {
    if (!spans[row.index]) return;
    const x0 = xOf(spans[row.index].start);
    const x1 = xOf(spans[row.index].end);
    const center = (x0 + x1) / 2;
    lane = center - lastCenter < shadowConfig.laneMinSpacing ? 1 - lane : 0;
    lastCenter = center;
    const laneShift = lane * shadowConfig.laneGap;
    const barWidth = clamp((x1 - x0) * 0.42, 8, 26);
    const ratio = clamp(Math.log2(Math.max(row.share_ratio, 0.01)), -Math.log2(shadowConfig.barMaxRatio), Math.log2(shadowConfig.barMaxRatio));
    const delta = (ratio / Math.log2(shadowConfig.barMaxRatio)) * shadowConfig.barHalf;
    const y = delta >= 0 ? base - delta : base;
    const label = `${shadowNumber(row.share_ratio, 2)}×`;
    parts.push(`<rect class="shadow-bar" data-verdict="${row.verdict}" x="${(center - barWidth / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${barWidth.toFixed(1)}" height="${Math.max(2, Math.abs(delta)).toFixed(1)}" rx="2"><title>${escapeHtml(`${row.pinyin}: ${Math.round(row.user_ms)} ms, native ${Math.round(row.native_ms)} ms`)}</title></rect>`);
    parts.push(`<text class="shadow-ratio" x="${center.toFixed(1)}" y="${ratioY + laneShift}" text-anchor="middle">${label}</text>`);
    parts.push(`<text class="shadow-verdict" data-verdict="${row.verdict}" x="${center.toFixed(1)}" y="${verdictY + laneShift}" text-anchor="middle">${shadowConfig.verdictLabels[row.verdict] || row.verdict || ""}</text>`);
  });
  result.rhythm.pauses.forEach((pause) => {
    if (!spans[pause.after_index + 1]) return;
    const x = shadowBoundaryX(spans, xOf, pause.after_index);
    parts.push(`<rect class="shadow-pause-mark" data-verdict="${pause.verdict}" x="${(x - 3).toFixed(1)}" y="${pauseY - 8}" width="6" height="6" rx="1"/>`);
    parts.push(`<text class="shadow-pause" data-verdict="${pause.verdict}" x="${x.toFixed(1)}" y="${pauseY + 8}" text-anchor="middle">${Math.round(pause.user_ms)} ms</text>`);
    parts.push(`<text class="shadow-pause shadow-pause-native" x="${x.toFixed(1)}" y="${pauseY + 21}" text-anchor="middle">vs ${Math.round(pause.native_ms)}</text>`);
  });
  return parts.join("");
}

function shadowDraw(animate) {
  const plot = shadowEls.stage.querySelector("#shadow-plot");
  const svg = shadowEls.stage.querySelector("#shadow-staff");
  const result = shadowState.result;
  if (!plot || !svg || !result) return;
  const width = plot.clientWidth;
  if (!width) return;
  svg.setAttribute("viewBox", `0 0 ${width} ${shadowConfig.staffHeight + shadowConfig.stripHeight}`);
  svg.innerHTML = shadowStaffMarkup(result, width);
  if (!animate || reduceMotionQuery.matches) return;
  svg.querySelectorAll(".voice-curve").forEach((path) => {
    if (typeof path.animate !== "function") return;
    path.animate([{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }], {
      duration: 700,
      delay: Number(path.dataset.order || 0) * 90,
      easing: "cubic-bezier(0.16, 1, 0.3, 1)",
      fill: "backwards",
    });
  });
}
