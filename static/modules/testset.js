"use strict";

const testsetConfig = {
  maxTakeSeconds: 10,
  ratings: [
    { id: "same", label: "same" },
    { id: "unsure", label: "not sure" },
    { id: "different", label: "different" },
  ],
  intro: "You will hear 50 short spoken prompts. Repeat each one as closely as you can, copying the sound you hear rather than the tone you think the word should have. The app shows no verdict during the test.",
  tooShort: "That take was too short. Record the whole prompt again.",
};

const testsetState = {
  open: false,
  loaded: false,
  loading: false,
  prompts: [],
  status: null,
  index: 0,
  phase: "overview",
  session: null,
  token: 0,
  blob: null,
  takeUrl: null,
  rating: "",
  error: "",
  audio: null,
  audioButton: null,
};

const testsetEls = {};

function testsetInit() {
  testsetEls.open = document.getElementById("testset-open");
  testsetEls.note = document.getElementById("testset-entry-note");
  testsetEls.dialog = document.getElementById("testset-dialog");
  testsetEls.close = document.getElementById("testset-close");
  testsetEls.body = document.getElementById("testset-body");
  if (!testsetEls.open || !testsetEls.dialog || !testsetEls.body) return;
  testsetEls.open.addEventListener("click", testsetOpen);
  testsetEls.close.addEventListener("click", () => testsetEls.dialog.close());
  testsetEls.dialog.addEventListener("close", testsetOnClose);
  testsetEls.body.addEventListener("click", testsetOnClick);
  testsetEls.body.addEventListener("change", testsetOnChange);
  testsetRefreshStatus().catch(() => undefined);
}

function testsetPrompt() {
  return testsetState.prompts[testsetState.index] || null;
}

function testsetTotal() {
  return testsetState.status ? testsetState.status.total : testsetState.prompts.length;
}

function testsetDone() {
  return testsetState.status ? testsetState.status.done : 0;
}

async function testsetRefreshStatus() {
  testsetState.status = await requestJson("/api/testset/status");
  testsetRenderNote();
  return testsetState.status;
}

function testsetRenderNote() {
  if (!testsetEls.note || !testsetState.status) return;
  const { done, total } = testsetState.status;
  testsetEls.note.textContent = done > 0 ? `${done} of ${total} takes recorded. Resume or export from here.` : `Imitate ${total} spoken prompts to measure how the app judges your voice.`;
}

async function testsetOpen() {
  if (!testsetEls.dialog.open) testsetEls.dialog.showModal();
  testsetState.open = true;
  testsetState.phase = "overview";
  testsetState.error = "";
  testsetState.loading = true;
  testsetRender();
  try {
    if (!testsetState.loaded) {
      const body = await requestJson("/api/testset/prompts");
      testsetState.prompts = body.prompts;
      testsetState.loaded = true;
    }
    await testsetRefreshStatus();
  } catch (error) {
    testsetState.error = error.message;
  }
  testsetState.loading = false;
  testsetRender();
}

function testsetOnClose() {
  testsetState.open = false;
  testsetState.token += 1;
  testsetReleaseCapture();
  testsetStopAudio();
  testsetDropTake();
  testsetState.phase = "overview";
}

function testsetReleaseCapture() {
  if (testsetState.session) {
    testsetState.session.cancel();
    testsetState.session = null;
  }
}

function testsetDropTake() {
  if (testsetState.takeUrl) URL.revokeObjectURL(testsetState.takeUrl);
  testsetState.takeUrl = null;
  testsetState.blob = null;
  testsetState.rating = "";
}

function testsetStopAudio() {
  const audio = testsetState.audio;
  if (audio) {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }
  if (testsetState.audioButton) delete testsetState.audioButton.dataset.playing;
  testsetState.audio = null;
  testsetState.audioButton = null;
}

function testsetTogglePlay(kind, button) {
  const same = testsetState.audioButton === button;
  testsetStopAudio();
  if (same) return;
  const prompt = testsetPrompt();
  const url = kind === "take" ? testsetState.takeUrl : prompt && api.referenceAudioUrl(prompt.item.id, state.prefs.voice);
  if (!url) return;
  const audio = new Audio(url);
  testsetState.audio = audio;
  testsetState.audioButton = button;
  button.dataset.playing = "true";
  audio.addEventListener("ended", () => {
    if (testsetState.audio === audio) testsetStopAudio();
  });
  audio.addEventListener("error", () => {
    if (testsetState.audio !== audio) return;
    testsetStopAudio();
    showToast("That audio could not be played. The voice file may still be generating, so try again in a moment.");
  });
  audio.play().catch(() => testsetStopAudio());
}

function testsetOnClick(event) {
  const action = event.target.closest("[data-testset-action]");
  if (!action || action.disabled) return;
  const name = action.dataset.testsetAction;
  if (name === "start") testsetStart();
  else if (name === "overview") testsetToOverview();
  else if (name === "record") testsetToggleRecord();
  else if (name === "save") testsetSave();
  else if (name === "play-native") testsetTogglePlay("native", action);
  else if (name === "play-take") testsetTogglePlay("take", action);
}

function testsetOnChange(event) {
  const input = event.target.closest("input[name=testset-rating]");
  if (!input) return;
  testsetState.rating = input.value;
  const save = testsetEls.body.querySelector("[data-testset-action=save]");
  if (save) save.disabled = false;
}

function testsetToOverview() {
  testsetState.token += 1;
  testsetReleaseCapture();
  testsetStopAudio();
  testsetDropTake();
  testsetState.error = "";
  testsetState.phase = "overview";
  testsetRefreshStatus().catch(() => undefined).then(testsetRender);
}

function testsetStart() {
  const next = testsetState.status && testsetState.status.next_index;
  if (!next) {
    testsetState.phase = "complete";
    testsetRender();
    return;
  }
  testsetShowPrompt(next - 1);
}

function testsetShowPrompt(index) {
  testsetState.token += 1;
  testsetStopAudio();
  testsetDropTake();
  testsetState.index = index;
  testsetState.error = "";
  testsetState.phase = "ready";
  testsetRender();
}

async function testsetToggleRecord() {
  if (testsetState.phase === "recording") {
    testsetFinishRecording(testsetState.token);
    return;
  }
  if (testsetState.phase !== "ready" && testsetState.phase !== "review") return;
  const problem = micSupportProblem();
  if (problem) {
    testsetState.error = problem.body.replace(/<[^>]+>/g, "");
    testsetRender();
    return;
  }
  testsetStopAudio();
  testsetDropTake();
  const token = (testsetState.token += 1);
  testsetState.error = "";
  testsetState.phase = "opening";
  testsetRender();
  let session;
  try {
    session = await openCapture((reading, active) => testsetOnFrame(reading, active, token));
  } catch (error) {
    if (token !== testsetState.token) return;
    testsetState.error = describeMicError(error).body.replace(/<[^>]+>/g, "");
    testsetState.phase = "ready";
    testsetRender();
    return;
  }
  if (token !== testsetState.token) {
    session.cancel();
    return;
  }
  testsetState.session = session;
  testsetState.phase = "recording";
  testsetRender();
}

function testsetOnFrame(reading, session, token) {
  if (token !== testsetState.token || session !== testsetState.session) return;
  const meter = testsetEls.body.querySelector(".record-key");
  const timer = testsetEls.body.querySelector("[data-testset-timer]");
  if (meter) meter.style.setProperty("--level", Math.min(1, (reading.rms || 0) * 7).toFixed(3));
  if (timer) timer.textContent = `${reading.elapsed.toFixed(1)} s`;
  if (reading.elapsed >= testsetConfig.maxTakeSeconds) testsetFinishRecording(token);
}

function testsetFinishRecording(token) {
  if (token !== testsetState.token || !testsetState.session) return;
  const session = testsetState.session;
  testsetState.session = null;
  const { samples, sampleRate } = session.stop();
  if (samples.length / sampleRate < MIN_TAKE_SECONDS) {
    testsetState.error = testsetConfig.tooShort;
    testsetState.phase = testsetState.blob ? "review" : "ready";
    testsetRender();
    return;
  }
  testsetState.blob = samplesToWav(samples, sampleRate);
  testsetState.takeUrl = URL.createObjectURL(testsetState.blob);
  testsetState.rating = "";
  testsetState.phase = "review";
  testsetRender();
}

function testsetForm(prompt) {
  const form = new FormData();
  form.append("audio", testsetState.blob, "take.wav");
  form.append("prompt_id", prompt.id);
  form.append("self_rating", testsetState.rating);
  form.append("voice", state.prefs.voice);
  if (state.profile) {
    form.append("f0_low_hz", String(state.profile.f0_low_hz));
    form.append("f0_high_hz", String(state.profile.f0_high_hz));
    if (state.profile.f0_median_hz) form.append("f0_median_hz", String(state.profile.f0_median_hz));
  }
  return form;
}

async function testsetSave() {
  const prompt = testsetPrompt();
  if (testsetState.phase !== "review" || !prompt || !testsetState.blob || !testsetState.rating) return;
  const token = testsetState.token;
  testsetState.phase = "saving";
  testsetRender();
  try {
    testsetState.status = await requestJson("/api/testset/take", { method: "POST", body: testsetForm(prompt) });
  } catch (error) {
    if (token !== testsetState.token) return;
    testsetState.error = error.message;
    testsetState.phase = "review";
    testsetRender();
    return;
  }
  if (token !== testsetState.token) return;
  testsetRenderNote();
  testsetDropTake();
  testsetStart();
}

function testsetPinyin(item) {
  return item.syllables.map((syllable) => syllable.pinyin_spoken).join(" ");
}

function testsetProgressMarkup() {
  const total = testsetTotal();
  const done = testsetDone();
  const percent = total ? Math.round((done / total) * 100) : 0;
  return `<div class="testset-progress" role="progressbar" aria-valuemin="0" aria-valuemax="${total}" aria-valuenow="${done}" aria-label="Recorded takes"><i style="width:${percent}%"></i></div>`;
}

function testsetErrorMarkup() {
  return testsetState.error ? `<p class="testset-error" role="alert">${escapeHtml(testsetState.error)}</p>` : "";
}

function testsetOverviewMarkup() {
  const done = testsetDone();
  const total = testsetTotal();
  const label = done === 0 ? "start" : done >= total ? "review progress" : "resume";
  const exportable = done > 0 ? `<a class="key" href="/api/testset/export" download><span>export zip</span></a>` : "";
  const ready = testsetState.loaded && testsetState.status;
  return `<p class="testset-intro">${escapeHtml(testsetConfig.intro)}</p>
    <p class="testset-count"><span class="testset-count-number">${done}</span> of ${total} recorded</p>
    ${testsetProgressMarkup()}
    ${testsetErrorMarkup()}
    <div class="testset-actions">
      <button class="key key-primary" type="button" data-testset-action="start" ${ready && !testsetState.loading ? "" : "disabled"}>${label}</button>
      ${exportable}
    </div>`;
}

function testsetCompleteMarkup() {
  return `<p class="testset-intro">All ${testsetTotal()} prompts are recorded. Export the zip and run <code>scripts/eval_testset.py</code> on it.</p>
    ${testsetProgressMarkup()}
    <div class="testset-actions">
      <a class="key key-primary" href="/api/testset/export" download><span>export zip</span></a>
      <button class="key" type="button" data-testset-action="overview">back</button>
    </div>`;
}

function testsetRecordMarkup(phase) {
  const recording = phase === "recording";
  const busy = phase === "opening" || phase === "saving";
  const hint = { ready: "tap to record", opening: "opening the microphone", recording: "tap to stop", review: "tap to record again", saving: "saving" }[phase];
  return `<div class="testset-record">
    <button class="record-key" type="button" data-testset-action="record" aria-pressed="${recording}" ${busy ? "disabled" : ""} aria-label="${recording ? "Stop recording" : "Record"}">
      <span class="record-ring" aria-hidden="true"></span>
      <span class="record-face" aria-hidden="true">
        <svg class="icon icon-mic"><use href="#icon-mic"/></svg>
        <svg class="icon icon-stop"><use href="#icon-stop"/></svg>
      </span>
    </button>
    <div class="record-readout">
      <span class="record-timer" data-testset-timer aria-hidden="true">0.0 s</span>
      <span class="record-status">${hint}</span>
    </div>
  </div>`;
}

function testsetRatingMarkup() {
  const options = testsetConfig.ratings
    .map((rating) => `<label class="voice-option"><input type="radio" name="testset-rating" value="${rating.id}" ${testsetState.rating === rating.id ? "checked" : ""}><span>${rating.label}</span></label>`)
    .join("");
  return `<fieldset class="testset-rating">
    <legend class="testset-legend">how did your take compare with the example voice?</legend>
    <div class="voice-switch" role="radiogroup">${options}</div>
  </fieldset>`;
}

function testsetPromptMarkup() {
  const prompt = testsetPrompt();
  if (!prompt) return testsetOverviewMarkup();
  const phase = testsetState.phase;
  const reviewing = phase === "review" || phase === "saving";
  const item = prompt.item;
  const take = reviewing
    ? `<button class="key" type="button" data-testset-action="play-take" ${phase === "saving" ? "disabled" : ""}><svg class="icon" aria-hidden="true"><use href="#icon-replay"/></svg><span>your take</span></button>`
    : "";
  const review = reviewing
    ? `${testsetRatingMarkup()}
       <div class="testset-actions">
         <button class="key key-primary" type="button" data-testset-action="save" ${testsetState.rating && phase !== "saving" ? "" : "disabled"}>save and next</button>
       </div>`
    : "";
  return `<div class="testset-step">
      <span class="testset-count"><span class="testset-count-number">${prompt.index}</span> of ${testsetTotal()}</span>
      <button class="key key-small key-ghost" type="button" data-testset-action="overview">overview</button>
    </div>
    ${testsetProgressMarkup()}
    <div class="testset-plate">
      <p class="testset-hanzi" lang="zh-Hans">${escapeHtml(item.hanzi)}</p>
      <p class="testset-pinyin">${escapeHtml(testsetPinyin(item))}</p>
      <p class="testset-gloss">${escapeHtml(item.english)}</p>
    </div>
    <p class="testset-hint">Listen, then repeat exactly what you hear.</p>
    <div class="testset-actions">
      <button class="key" type="button" data-testset-action="play-native"><svg class="icon" aria-hidden="true"><use href="#icon-play"/></svg><span>example</span></button>
      ${take}
    </div>
    ${testsetRecordMarkup(phase)}
    ${testsetErrorMarkup()}
    ${review}`;
}

function testsetRender() {
  if (!testsetEls.body) return;
  testsetStopAudio();
  const phase = testsetState.phase;
  if (phase === "overview") testsetEls.body.innerHTML = testsetOverviewMarkup();
  else if (phase === "complete") testsetEls.body.innerHTML = testsetCompleteMarkup();
  else testsetEls.body.innerHTML = testsetPromptMarkup();
}
