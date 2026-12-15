const STORAGE_KEYS = {
  profile: "tonestudio.profile",
  mastery: "tonestudio.mastery",
  prefs: "tonestudio.prefs",
};

const DEFAULT_RANGE_HZ = { low: 85, high: 320 };
const MAX_TAKE_SECONDS = 6;
const MIN_TAKE_SECONDS = 0.3;
const CALIBRATION_SECONDS = 3.2;
const HOLD_THRESHOLD_MS = 350;
const UPLOAD_SAMPLE_RATE = 16000;
const CORRIDOR_HALF_WIDTH = 0.5;
const CHAO_VIEW = { low: 0.5, high: 5.5 };
const MATRIX_ROWS = [1, 2, 3, 4];
const MATRIX_COLUMNS = [1, 2, 3, 4, 5];
const DEFAULT_ITEM_ID = "pair-3-3";
const MODULE_INITS = ["shellInit", "syncInit", "humInit", "blindInit", "duelsInit", "packsInit", "insightsInit", "sprintInit", "scenariosInit", "progressInit", "shadowInit", "testsetInit", "todayInit"];

const CAPTURE_WORKLET_URL = "static/capture-worklet.js?v=10";
const RAW_MIC = { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 };
const BLUETOOTH_INPUT = /bluetooth/i;
const NON_BLUETOOTH_INPUTS = [/wired headset/i, /usb audio/i, /earpiece/i, /speakerphone/i];
const CHAO_LEVEL_NAMES = { 5: "high", 4: "mid-high", 3: "mid", 2: "mid-low", 1: "low" };
const TONE_NAMES = { 1: "high level", 2: "rising", 3: "low dipping", 4: "falling", 5: "neutral" };

const reduceMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
const coarsePointerQuery = window.matchMedia("(pointer: coarse)");

const els = {};

const state = {
  items: [],
  byId: new Map(),
  lists: { pair: [], single: [], sandhi: [] },
  pairGroups: new Map(),
  duels: [],
  packs: [],
  queue: null,
  current: null,
  custom: null,
  prefs: { voice: "female", showNative: true, speed: 1, tab: "pairs", itemId: null, pairPick: {}, ...readStore(STORAGE_KEYS.prefs, {}) },
  server: { online: false, synced: false, pairMastery: {}, confusion: null, streak: null, savedCustom: [] },
  profile: readStore(STORAGE_KEYS.profile, null),
  mastery: readStore(STORAGE_KEYS.mastery, {}),
  referenceCache: new Map(),
  reference: null,
  referenceStatus: "idle",
  analysis: null,
  analysisError: null,
  takeUrl: null,
  busy: false,
  activeSyllable: null,
  scopeLayout: null,
  scopeMode: "preview",
};

const take = {
  session: null,
  pending: false,
  stopWhenReady: false,
  pressAt: 0,
  mode: "main",
  token: 0,
  points: [],
  recentHz: [],
  windowSeconds: 3,
};

const playback = { audio: null, button: null, frame: 0, mapFraction: null };

const hooks = { analysis: [], select: [], profile: [], prefs: [], curriculum: [], server: [] };

function onHook(name, listener) {
  if (!hooks[name]) hooks[name] = [];
  hooks[name].push(listener);
}

function emitHook(name, payload) {
  (hooks[name] || []).slice().forEach((listener) => listener(payload));
}

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

function readStore(key, fallback) {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function writeStore(key, value) {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    return;
  }
}

function savePrefs() {
  writeStore(STORAGE_KEYS.prefs, state.prefs);
  emitHook("prefs", state.prefs);
}

function playbackSpeed() {
  const speed = Number(state.prefs.speed);
  return speed > 0.5 && speed <= 1 ? speed : 1;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll("\"", "&quot;")
    .replaceAll("'", "&#39;");
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function statusForScore(score) {
  if (score >= 80) return "great";
  if (score >= 62) return "close";
  return "off";
}

async function requestJson(url, options = {}) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new ApiError("The tone engine is not reachable. Check that the server is running, then try again.", 0);
  }
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json().catch(() => null) : null;
  if (!response.ok) throw new ApiError(describeApiError(body, response.status), response.status);
  return body;
}

function describeApiError(body, status) {
  const detail = body && body.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    return detail.map((entry) => entry.msg).filter(Boolean).join("; ");
  }
  return `The server answered with status ${status}.`;
}

const api = {
  curriculum: () => requestJson("/api/curriculum"),
  reference: (itemId, voice) =>
    requestJson(`/api/reference/${encodeURIComponent(itemId)}?voice=${encodeURIComponent(voice)}`),
  referenceAudioUrl: (itemId, voice) =>
    `/api/reference-audio/${encodeURIComponent(itemId)}?voice=${encodeURIComponent(voice)}`,
  customPreview: (payload) =>
    requestJson("/api/custom/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  calibrate: (blob) => {
    const form = new FormData();
    form.append("audio", blob, "sweep.wav");
    return requestJson("/api/calibrate", { method: "POST", body: form });
  },
  analyze: (form) => requestJson("/api/analyze", { method: "POST", body: form }),
};

function toneLevels(tone, variant) {
  if (variant === "half3") return [2, 1];
  if (variant === "neutral" || tone === 5) return [3];
  return { 1: [5, 5], 2: [3, 5], 3: [2, 1, 4], 4: [5, 1] }[tone] || [3];
}

function toneLetterSvg(tone, variant, className = "tone-letter") {
  const levels = toneLevels(tone, variant);
  const top = 3;
  const bottom = 19;
  const staffX = 18;
  const levelY = (level) => (top + ((5 - level) / 4) * (bottom - top)).toFixed(1);
  let contour;
  if (levels.length === 1) {
    contour = `<circle cx="10" cy="${levelY(levels[0])}" r="2.2" fill="currentColor"/>`;
  } else {
    const step = (staffX - 3) / (levels.length - 1);
    const points = levels.map((level, index) => `${(3 + index * step).toFixed(1)},${levelY(level)}`).join(" ");
    contour = `<polyline class="tone-letter-contour" points="${points}"/>`;
  }
  return `<svg class="${className}" viewBox="0 0 22 22" aria-hidden="true" focusable="false"><line class="tone-letter-staff" x1="${staffX}" y1="${top}" x2="${staffX}" y2="${bottom}"/>${contour}</svg>`;
}

function variantLegend(syllable) {
  const changed = syllable.lexical_tone !== syllable.spoken_tone;
  if (syllable.tone_variant === "sandhi_t2" || changed) return `sandhi → T${syllable.spoken_tone}`;
  if (syllable.tone_variant === "half3") return "half-3rd";
  if (syllable.tone_variant === "full3") return "full 3rd";
  if (syllable.tone_variant === "neutral") return "neutral";
  return `T${syllable.spoken_tone}`;
}

function toneLabel(tone, variant) {
  if (!tone) return "unclear";
  if (variant === "half3") return "T3 half, low";
  return `T${tone} ${TONE_NAMES[tone] || ""}`.trim();
}

function spokenPinyin(item) {
  return item.syllables.map((syllable) => syllable.pinyin_spoken).join(" ");
}

function lexicalPinyin(item) {
  return item.syllables.map((syllable) => syllable.pinyin_lexical).join(" ");
}

function hasSandhi(item) {
  return item.syllables.some((syllable) => syllable.lexical_tone !== syllable.spoken_tone);
}

function targetCurve(tone, variant, previousTone) {
  return Array.from({ length: 20 }, (_, index) => {
    const t = index / 19;
    if (tone === 1) return 4.7;
    if (tone === 2) return 2.7 + 2.0 * t ** 1.25;
    if (tone === 3 && variant === "half3") return 2.4 - 1.2 * t ** 0.8;
    if (tone === 3) return t <= 0.55 ? 2.4 - 1.3 * (t / 0.55) : 1.1 + 2.1 * ((t - 0.55) / 0.45) ** 1.2;
    if (tone === 4) return 4.9 - 3.7 * t ** 0.95;
    if (previousTone === 3) return 3.3;
    if (previousTone === 1) return 2.2;
    if (previousTone === 2) return 2.5;
    return 1.7;
  });
}

function evenSpans(count) {
  const margin = 0.06;
  const gap = count > 1 ? 0.05 : 0;
  const width = (1 - margin * 2 - gap * (count - 1)) / count;
  return Array.from({ length: count }, (_, index) => {
    const start = margin + index * (width + gap);
    return { start, end: start + width };
  });
}

function normalizePoints(points) {
  if (!Array.isArray(points) || !points.length) return [];
  const maxT = Math.max(...points.map((point) => point.t ?? 0));
  const scale = maxT > 1.0001 ? maxT : 1;
  return points.map((point) => ({
    x: (point.t ?? 0) / scale,
    chao: Number.isFinite(point.chao) ? point.chao : null,
  }));
}

function buildWarp(fromSpans, toSpans) {
  if (!fromSpans || !toSpans || fromSpans.length !== toSpans.length || !fromSpans.length) return null;
  const knots = [[0, 0]];
  fromSpans.forEach((span, index) => {
    knots.push([span.start, toSpans[index].start], [span.end, toSpans[index].end]);
  });
  knots.push([1, 1]);
  const monotonic = knots.every((knot, index) => index === 0 || (knot[0] >= knots[index - 1][0] && knot[1] >= knots[index - 1][1]));
  if (!monotonic) return null;
  return (x) => {
    for (let index = 1; index < knots.length; index += 1) {
      const [x0, y0] = knots[index - 1];
      const [x1, y1] = knots[index];
      if (x <= x1) return x1 === x0 ? y1 : y0 + ((x - x0) / (x1 - x0)) * (y1 - y0);
    }
    return x;
  };
}

function cacheElements() {
  const ids = [
    "stage", "mic-banner", "mic-banner-title", "mic-banner-body", "word-plate", "word-hanzi", "word-pinyin",
    "word-gloss", "word-tip", "word-notes", "word-position", "item-prev", "item-next", "scope-plot", "scope-scroll", "staff",
    "live-canvas", "scope-message", "scope-caption", "toggle-native", "legend-native", "play-native", "play-yours",
    "record", "record-label", "record-timer", "record-status", "verdict-empty", "verdict-body", "matrix",
    "drill-weakest", "list-single", "list-sandhi", "sandbox-form", "sandbox-pinyin", "sandbox-hanzi",
    "sandbox-pinyin-help", "sandbox-preview", "calibration-open", "calibration-chip-label", "calibration-dialog",
    "calibration-close", "calibration-start", "calibration-start-label", "calibration-reset", "calibration-current",
    "sweep-hz", "sweep-range", "sweep-needle", "sweep-progress-bar", "sweep-readout", "range-readout",
    "calibration-note", "calibration-error", "toast", "word-variants", "play-hum", "blind-start", "blind-panel",
    "sprint-bar", "drift-nudge", "duel-stage", "stats-open", "stats-chip-streak", "stats-chip-label",
    "insights-body", "list-duels", "pack-chips", "pack-description", "list-packs",
    "sandbox-pin", "saved-custom-list", "example-speaker", "example-note",
  ];
  ids.forEach((id) => {
    els[id.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = document.getElementById(id);
  });
  els.tabs = Array.from(document.querySelectorAll("[role=tab]"));
  els.voiceInputs = Array.from(document.querySelectorAll("input[name=voice]"));
  els.speedInputs = Array.from(document.querySelectorAll("input[name=speed]"));
  els.calibrationSteps = Array.from(document.querySelectorAll(".calibration-step"));
}

let toastTimer = 0;
function showToast(message) {
  window.clearTimeout(toastTimer);
  els.toast.textContent = message;
  els.toast.hidden = false;
  toastTimer = window.setTimeout(() => {
    els.toast.hidden = true;
  }, 3200);
}

function micSupportProblem() {
  if (!window.isSecureContext) {
    return {
      title: "The microphone needs a secure page",
      body: `Browsers only allow microphone access over HTTPS or on localhost, and this page is served from <code>${escapeHtml(window.location.origin)}</code>. Open the studio through its HTTPS address (your Pangolin hostname) or on <code>http:&#47;&#47;localhost</code> on the machine running it.`,
    };
  }
  if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== "function") {
    return {
      title: "This browser has no microphone access",
      body: "Recording needs the MediaDevices API. Use a current version of Chrome, Edge, Firefox or Safari.",
    };
  }
  if (!window.AudioContext && !window.webkitAudioContext) {
    return {
      title: "Web Audio is unavailable",
      body: "The live pitch ribbon needs the Web Audio API. Use a current version of Chrome, Edge, Firefox or Safari.",
    };
  }
  return null;
}

function describeMicError(error) {
  const name = error && error.name;
  if (name === "NotAllowedError" || name === "SecurityError") {
    return {
      title: "Microphone access was blocked",
      body: "Allow the microphone for this site in the address bar's site settings, then press record again.",
    };
  }
  if (name === "NotFoundError" || name === "OverconstrainedError") {
    return {
      title: "No microphone found",
      body: "Plug in or enable a microphone (check the system's sound input settings), then press record again.",
    };
  }
  if (name === "NotReadableError") {
    return {
      title: "The microphone is busy",
      body: "Another app is holding the microphone. Close it, then press record again.",
    };
  }
  return {
    title: "The microphone could not start",
    body: escapeHtml((error && error.message) || "Unknown error. Reload the page and try again."),
  };
}

function showMicBanner(problem) {
  els.micBannerTitle.textContent = problem.title;
  els.micBannerBody.innerHTML = problem.body;
  els.micBanner.hidden = false;
}

function hideMicBanner() {
  els.micBanner.hidden = true;
}

function createAudioContext() {
  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  const context = new AudioContextClass();
  context.resume().catch(() => {});
  return context;
}

function closeAudioContext(context) {
  if (context.state === "closed") return;
  context.close().catch(() => {});
}

async function loadCaptureWorklet(context) {
  if (!context.audioWorklet || typeof window.AudioWorkletNode !== "function") return false;
  try {
    await context.audioWorklet.addModule(CAPTURE_WORKLET_URL);
    return true;
  } catch {
    return false;
  }
}

async function createCaptureNode(context, chunks) {
  if (await loadCaptureWorklet(context)) {
    const node = new AudioWorkletNode(context, "tone-capture");
    node.port.onmessage = (event) => chunks.push(event.data);
    return node;
  }
  const node = context.createScriptProcessor(4096, 1, 1);
  node.onaudioprocess = (event) => chunks.push(new Float32Array(event.inputBuffer.getChannelData(0)));
  return node;
}

async function nonBluetoothMicId() {
  if (typeof navigator.mediaDevices.enumerateDevices !== "function") return null;
  const devices = await navigator.mediaDevices.enumerateDevices().catch(() => []);
  const inputs = devices.filter((device) => device.kind === "audioinput" && device.label);
  if (!inputs.some((device) => BLUETOOTH_INPUT.test(device.label))) return null;
  for (const pattern of NON_BLUETOOTH_INPUTS) {
    const match = inputs.find((device) => pattern.test(device.label));
    if (match) return match.deviceId;
  }
  return null;
}

async function requestMic(deviceId) {
  if (deviceId) {
    const stream = await navigator.mediaDevices
      .getUserMedia({ audio: { ...RAW_MIC, deviceId: { exact: deviceId } } })
      .catch(() => null);
    if (stream) return stream;
  }
  return navigator.mediaDevices.getUserMedia({ audio: { ...RAW_MIC } });
}

async function openMicStream() {
  const chosen = await nonBluetoothMicId();
  const stream = await requestMic(chosen);
  if (chosen) return stream;
  const granted = await nonBluetoothMicId();
  if (!granted) return stream;
  stream.getTracks().forEach((track) => track.stop());
  return requestMic(granted);
}

async function openCapture(onFrame) {
  const context = createAudioContext();
  let stream = null;
  try {
    stream = await openMicStream();
    if (context.state !== "running") context.resume().catch(() => {});
    return await startCapture(context, stream, onFrame);
  } catch (error) {
    if (stream) stream.getTracks().forEach((track) => track.stop());
    closeAudioContext(context);
    throw error;
  }
}

async function startCapture(context, stream, onFrame) {
  const sampleRate = context.sampleRate;
  const source = context.createMediaStreamSource(stream);
  const analyser = context.createAnalyser();
  analyser.fftSize = 2048;
  const silentSink = context.createGain();
  silentSink.gain.value = 0;
  silentSink.connect(context.destination);
  const chunks = [];
  const captureNode = await createCaptureNode(context, chunks);
  source.connect(analyser);
  source.connect(captureNode);
  captureNode.connect(silentSink);

  const frame = new Float32Array(analyser.fftSize);
  const startedAt = performance.now();
  let active = true;
  let animationFrame = 0;

  const release = () => {
    if (!active) return;
    active = false;
    window.cancelAnimationFrame(animationFrame);
    if (captureNode.port) captureNode.port.onmessage = null;
    if ("onaudioprocess" in captureNode) captureNode.onaudioprocess = null;
    source.disconnect();
    captureNode.disconnect();
    silentSink.disconnect();
    stream.getTracks().forEach((track) => track.stop());
    closeAudioContext(context);
  };

  const session = {
    get active() {
      return active;
    },
    stop() {
      release();
      return { samples: mergeChunks(chunks), sampleRate };
    },
    cancel: release,
  };

  const tick = () => {
    if (!active) return;
    analyser.getFloatTimeDomainData(frame);
    const reading = detectPitch(frame, sampleRate);
    onFrame({ ...reading, elapsed: (performance.now() - startedAt) / 1000 }, session);
    if (active) animationFrame = window.requestAnimationFrame(tick);
  };
  animationFrame = window.requestAnimationFrame(tick);
  return session;
}

function mergeChunks(chunks) {
  const length = chunks.reduce((total, chunk) => total + chunk.length, 0);
  const merged = new Float32Array(length);
  let offset = 0;
  chunks.forEach((chunk) => {
    merged.set(chunk, offset);
    offset += chunk.length;
  });
  return merged;
}

function detectPitch(frame, sampleRate) {
  let energy = 0;
  for (let index = 0; index < frame.length; index += 1) energy += frame[index] * frame[index];
  const rms = Math.sqrt(energy / frame.length);
  if (rms < 0.008) return { hz: null, rms };

  const minLag = Math.floor(sampleRate / 650);
  const maxLag = Math.min(Math.floor(sampleRate / 60), Math.floor(frame.length / 2));
  const compareLength = frame.length - maxLag - 1;
  const normalized = new Float32Array(maxLag + 2);
  normalized[0] = 1;
  let runningSum = 0;
  for (let lag = 1; lag <= maxLag; lag += 1) {
    let difference = 0;
    for (let index = 0; index < compareLength; index += 1) {
      const delta = frame[index] - frame[index + lag];
      difference += delta * delta;
    }
    runningSum += difference;
    normalized[lag] = runningSum ? (difference * lag) / runningSum : 1;
  }

  let bestLag = -1;
  for (let lag = minLag; lag <= maxLag; lag += 1) {
    if (normalized[lag] < 0.15) {
      while (lag + 1 <= maxLag && normalized[lag + 1] < normalized[lag]) lag += 1;
      bestLag = lag;
      break;
    }
  }
  if (bestLag < 1) return { hz: null, rms };

  const before = normalized[bestLag - 1];
  const at = normalized[bestLag];
  const after = normalized[bestLag + 1] || at;
  const curvature = before - 2 * at + after;
  const shift = curvature ? (0.5 * (before - after)) / curvature : 0;
  const hz = sampleRate / (bestLag + clamp(shift, -1, 1));
  return { hz: hz >= 60 && hz <= 650 ? hz : null, rms };
}

function voiceRangeHz() {
  const profile = state.profile;
  if (profile && profile.f0_low_hz > 0 && profile.f0_high_hz > profile.f0_low_hz) {
    return { low: profile.f0_low_hz, high: profile.f0_high_hz };
  }
  return DEFAULT_RANGE_HZ;
}

function hzToChao(hz) {
  const { low, high } = voiceRangeHz();
  const spanSemitones = Math.max(4.5, 12 * Math.log2(high / low));
  const semitones = 12 * Math.log2(hz / low);
  return clamp(1 + (4 * semitones) / spanSemitones, CHAO_VIEW.low - 0.1, CHAO_VIEW.high + 0.1);
}

function downsample(samples, fromRate, toRate) {
  if (fromRate <= toRate) return samples;
  const ratio = fromRate / toRate;
  const length = Math.floor(samples.length / ratio);
  const output = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    const start = Math.floor(index * ratio);
    const end = Math.min(samples.length, Math.floor((index + 1) * ratio));
    let sum = 0;
    for (let cursor = start; cursor < end; cursor += 1) sum += samples[cursor];
    output[index] = end > start ? sum / (end - start) : samples[start] || 0;
  }
  return output;
}

function encodeWav(samples, sampleRate) {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const writeAscii = (offset, text) => {
    for (let index = 0; index < text.length; index += 1) view.setUint8(offset + index, text.charCodeAt(index));
  };
  writeAscii(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeAscii(8, "WAVE");
  writeAscii(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeAscii(36, "data");
  view.setUint32(40, samples.length * 2, true);
  let offset = 44;
  for (let index = 0; index < samples.length; index += 1) {
    const sample = clamp(samples[index], -1, 1);
    view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
    offset += 2;
  }
  return new Blob([buffer], { type: "audio/wav" });
}

function samplesToWav(samples, sampleRate) {
  return encodeWav(downsample(samples, sampleRate, UPLOAD_SAMPLE_RATE), Math.min(sampleRate, UPLOAD_SAMPLE_RATE));
}

function referenceFor(item) {
  if (!item || state.custom?.item === item) return null;
  const cached = state.referenceCache.get(`${item.id}|${state.prefs.voice}`);
  return cached || null;
}

function buildScopeModel() {
  const item = state.current;
  if (!item) return null;
  const reference = referenceFor(item);
  const analysis = state.analysis;
  const count = item.syllables.length;

  if (analysis && Array.isArray(analysis.syllables) && analysis.syllables.length) {
    const spans = resolveAnalysisSpans(analysis);
    const syllables = analysis.syllables.map((syllable, index) => ({
      label: syllable.hanzi || item.syllables[index]?.hanzi || "",
      pinyin: syllable.pinyin_spoken || item.syllables[index]?.pinyin_spoken || "",
      span: spans[index],
      target: Array.isArray(syllable.target_chao) && syllable.target_chao.length
        ? syllable.target_chao
        : targetCurve(syllable.expected_tone, syllable.tone_variant, analysis.syllables[index - 1]?.expected_tone),
      status: syllable.status,
    }));
    const referenceSpans = reference?.syllable_spans_norm;
    const warp = buildWarp(referenceSpans, spans);
    let native = [];
    if (reference) {
      native = normalizePoints(reference.contour_points).map((point) => ({ ...point, x: warp ? warp(point.x) : point.x }));
    } else if (analysis.reference_contour_points && state.referenceStatus === "ready") {
      native = normalizePoints(analysis.reference_contour_points);
    }
    return {
      mode: "result",
      syllables,
      native,
      nativeFraction: warp || ((fraction) => fraction),
      voice: normalizePoints(analysis.contour_points),
      view: viewAround(spans),
    };
  }

  const referenceSpans = reference?.syllable_spans_norm;
  const spans = referenceSpans && referenceSpans.length === count ? referenceSpans : evenSpans(count);
  const syllables = item.syllables.map((syllable, index) => {
    const referenceTarget = reference?.syllables?.[index]?.target_chao;
    return {
      label: syllable.hanzi,
      pinyin: syllable.pinyin_spoken,
      span: spans[index],
      target: Array.isArray(referenceTarget) && referenceTarget.length
        ? referenceTarget
        : targetCurve(syllable.spoken_tone, syllable.tone_variant, item.syllables[index - 1]?.spoken_tone),
      status: null,
    };
  });
  return {
    mode: "preview",
    syllables,
    native: reference ? normalizePoints(reference.contour_points) : [],
    nativeFraction: (fraction) => fraction,
    voice: [],
    view: reference ? viewAround(spans) : { start: 0, end: 1 },
  };
}

function resolveAnalysisSpans(analysis) {
  const spans = analysis.syllable_spans_norm;
  if (Array.isArray(spans) && spans.length === analysis.syllables.length) return spans;
  const points = analysis.contour_points || [];
  const total = Math.max(...points.map((point) => point.t ?? 0), ...analysis.syllables.map((syllable) => syllable.end_s ?? 0), 1e-6);
  return analysis.syllables.map((syllable) => ({ start: (syllable.start_s ?? 0) / total, end: (syllable.end_s ?? 0) / total }));
}

function viewAround(spans) {
  if (!spans.length) return { start: 0, end: 1 };
  const start = Math.min(...spans.map((span) => span.start));
  const end = Math.max(...spans.map((span) => span.end));
  const pad = Math.max(0.04, (end - start) * 0.06);
  return { start: clamp(start - pad, 0, 1), end: clamp(end + pad, 0, 1) };
}

function scopeGeometry(width, height) {
  const compact = width < 560;
  const left = compact ? 26 : 88;
  const right = 14;
  const top = 44;
  const bottom = 14;
  const plotWidth = Math.max(10, width - left - right);
  const plotHeight = Math.max(10, height - top - bottom);
  return {
    compact,
    left,
    top,
    width,
    height,
    plotWidth,
    plotHeight,
    y: (chao) => top + ((CHAO_VIEW.high - chao) / (CHAO_VIEW.high - CHAO_VIEW.low)) * plotHeight,
  };
}

function polylinePath(points) {
  return points.map((point, index) => `${index ? "L" : "M"}${point[0].toFixed(1)} ${point[1].toFixed(1)}`).join("");
}

const SCOPE_MIN_PER_SYLLABLE = 72;
const SCOPE_LONG_FROM = 5;
const SCOPE_GUTTER = 56;
const CUSTOM_MAX_SYLLABLES = 12;
const SANDBOX_HELP = "Tones 1–4, 5 for neutral, up to 12 syllables. Or leave it empty and type hanzi.";

function applyScopeWidth() {
  const count = state.analysis?.syllables?.length || state.current?.syllables?.length || 0;
  const long = count >= SCOPE_LONG_FROM;
  const minWidth = long ? `${count * SCOPE_MIN_PER_SYLLABLE + SCOPE_GUTTER}px` : "";
  if (els.scopePlot.style.minWidth !== minWidth) els.scopePlot.style.minWidth = minWidth;
  els.scopeScroll.dataset.long = String(long);
  els.scopeScroll.tabIndex = long ? 0 : -1;
  if (!long) els.scopeScroll.scrollLeft = 0;
}

function renderScope({ animate = false } = {}) {
  applyScopeWidth();
  const width = els.scopePlot.clientWidth;
  const height = els.scopePlot.clientHeight;
  if (!width || !height) return;
  const geometry = scopeGeometry(width, height);
  const live = state.scopeMode === "live";
  const model = live ? null : buildScopeModel();
  const view = model ? model.view : { start: 0, end: 1 };
  const xOf = (norm) => geometry.left + ((norm - view.start) / (view.end - view.start)) * geometry.plotWidth;
  state.scopeLayout = { geometry, view, xOf, model };

  const parts = [];
  parts.push(`<defs><clipPath id="plot-clip"><rect x="${geometry.left}" y="0" width="${geometry.plotWidth}" height="${height}"/></clipPath></defs>`);

  for (let level = 5; level >= 1; level -= 1) {
    const y = geometry.y(level).toFixed(1);
    parts.push(`<line class="staff-line" data-level="${level}" x1="${geometry.left}" y1="${y}" x2="${width - 14}" y2="${y}"/>`);
    const label = geometry.compact
      ? `<text class="staff-label staff-label-level" x="8" y="${y}" dy="4">${level}</text>`
      : `<text class="staff-label" x="10" y="${y}" dy="4"><tspan class="staff-label-level">${level}</tspan><tspan dx="6">${CHAO_LEVEL_NAMES[level]}</tspan></text>`;
    parts.push(label);
  }

  if (model) {
    parts.push(`<g clip-path="url(#plot-clip)">`);
    model.syllables.forEach((syllable, index) => {
      const x0 = xOf(syllable.span.start);
      const x1 = xOf(syllable.span.end);
      parts.push(`<rect class="span-highlight" data-index="${index}" data-active="${state.activeSyllable === index}" x="${x0.toFixed(1)}" y="${geometry.top - 6}" width="${Math.max(0, x1 - x0).toFixed(1)}" height="${(geometry.plotHeight + 12).toFixed(1)}" rx="6"/>`);
    });
    model.syllables.forEach((syllable) => {
      const x0 = xOf(syllable.span.start);
      const x1 = xOf(syllable.span.end);
      const target = syllable.target;
      const step = (x1 - x0) / Math.max(1, target.length - 1);
      const upper = target.map((chao, index) => [x0 + index * step, geometry.y(chao + CORRIDOR_HALF_WIDTH)]);
      const lower = target.map((chao, index) => [x0 + index * step, geometry.y(chao - CORRIDOR_HALF_WIDTH)]).reverse();
      parts.push(`<path class="corridor" d="${polylinePath([...upper, ...lower])}Z"/>`);
      parts.push(`<path class="corridor-spine" d="${polylinePath(target.map((chao, index) => [x0 + index * step, geometry.y(chao)]))}"/>`);
    });
    model.syllables.slice(1).forEach((syllable, index) => {
      const boundary = (model.syllables[index].span.end + syllable.span.start) / 2;
      const x = xOf(boundary).toFixed(1);
      parts.push(`<line class="staff-divider" x1="${x}" y1="${geometry.top - 4}" x2="${x}" y2="${(geometry.top + geometry.plotHeight).toFixed(1)}"/>`);
    });
    parts.push(`<path class="native-curve" d="${segmentsToPath(model.native, xOf, geometry)}"/>`);
    voiceSegments(model).forEach((segment) => {
      parts.push(`<path class="voice-curve" data-status="${segment.status}" data-order="${segment.order}" pathLength="1" d="${polylinePath(segment.points.map((point) => [xOf(point.x), geometry.y(point.chao)]))}"/>`);
    });
    parts.push(`</g>`);
    model.syllables.forEach((syllable) => {
      const center = xOf((syllable.span.start + syllable.span.end) / 2);
      if (center < geometry.left || center > width) return;
      parts.push(`<text class="staff-syllable-label" x="${center.toFixed(1)}" y="18" text-anchor="middle">${escapeHtml(syllable.label)}</text>`);
      parts.push(`<text class="staff-syllable-pinyin" x="${center.toFixed(1)}" y="34" text-anchor="middle">${escapeHtml(syllable.pinyin)}</text>`);
    });
  }

  parts.push(`<line class="playhead" id="playhead" x1="0" x2="0" y1="${geometry.top - 8}" y2="${(geometry.top + geometry.plotHeight).toFixed(1)}"/>`);

  els.staff.setAttribute("viewBox", `0 0 ${width} ${height}`);
  els.staff.dataset.native = state.prefs.showNative ? "on" : "off";
  els.staff.innerHTML = parts.join("");
  if (animate && !reduceMotionQuery.matches) inkVoiceCurves();
  updateScopeCaption(model);
  updateScopeMessage();
}

function inkVoiceCurves() {
  els.staff.querySelectorAll(".voice-curve").forEach((path) => {
    if (typeof path.animate !== "function") return;
    path.animate([{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }], {
      duration: 700,
      delay: Number(path.dataset.order || 0) * 90,
      easing: "cubic-bezier(0.16, 1, 0.3, 1)",
      fill: "backwards",
    });
  });
}

function segmentsToPath(points, xOf, geometry) {
  let path = "";
  let open = false;
  points.forEach((point) => {
    if (point.chao === null) {
      open = false;
      return;
    }
    const chao = clamp(point.chao, CHAO_VIEW.low - 0.3, CHAO_VIEW.high + 0.3);
    path += `${open ? "L" : "M"}${xOf(point.x).toFixed(1)} ${geometry.y(chao).toFixed(1)}`;
    open = true;
  });
  return path || "M0 0";
}

function voiceSegments(model) {
  const segments = [];
  let current = null;
  let previous = null;
  let order = 0;
  model.voice.forEach((point) => {
    if (point.chao === null) {
      current = null;
      previous = null;
      return;
    }
    const index = model.syllables.findIndex((syllable) => point.x >= syllable.span.start && point.x <= syllable.span.end);
    const key = index >= 0 ? index : "between";
    const chaoPoint = { x: point.x, chao: clamp(point.chao, CHAO_VIEW.low - 0.3, CHAO_VIEW.high + 0.3) };
    if (!current || current.key !== key) {
      const status = index >= 0 ? model.syllables[index].status || "close" : "between";
      current = { key, status, order: index >= 0 ? index : order, points: previous ? [previous] : [] };
      order = index >= 0 ? index + 0.5 : order;
      segments.push(current);
    }
    current.points.push(chaoPoint);
    previous = chaoPoint;
  });
  return segments.filter((segment) => segment.points.length > 1);
}

function updateScopeCaption(model) {
  if (!model) {
    els.scopeCaption.textContent = "Live pitch ribbon while recording.";
    return;
  }
  if (model.mode === "result") {
    const parts = model.syllables.map((syllable, index) => {
      const result = state.analysis.syllables[index];
      return result.unsure ? `${syllable.pinyin}: tone unclear` : `${syllable.pinyin}: ${result.status}, ${result.score} of 100`;
    });
    els.scopeCaption.textContent = `Your pitch contour over the target corridors. ${parts.join("; ")}.`;
    return;
  }
  const shapes = state.current.syllables.map((syllable) => `${syllable.pinyin_spoken} ${toneLabel(syllable.spoken_tone, syllable.tone_variant)}`);
  els.scopeCaption.textContent = `Target pitch corridors on the five Chao levels: ${shapes.join(", then ")}.`;
}

function updateScopeMessage() {
  const example = referenceFor(state.current);
  if (els.exampleSpeaker) els.exampleSpeaker.textContent = example?.speaker || "Example voice";
  let message = "";
  if (state.scopeMode === "live") message = "";
  else if (state.busy) message = "reading your contour…";
  else if (state.custom && state.current === state.custom.item) message = customAudioHint(state.custom);
  else if (state.referenceStatus === "loading") message = "loading example…";
  else if (state.referenceStatus === "error") message = "example unavailable · targets only";
  if (els.exampleNote) els.exampleNote.hidden = example?.contour_verified !== false || !state.prefs.showNative || state.scopeMode === "live";
  els.scopeMessage.textContent = message;
}

function customAudioHint(custom) {
  if (custom.audioUrl) return "";
  return custom.hanzi ? "no example audio for this phrase · corridors only" : "add hanzi in the sandbox to hear an example";
}

function setActiveSyllable(index) {
  if (state.activeSyllable === index) return;
  state.activeSyllable = index;
  els.staff.querySelectorAll(".span-highlight").forEach((rect) => {
    rect.dataset.active = String(Number(rect.dataset.index) === index);
  });
  els.verdictBody.querySelectorAll(".syllable-card").forEach((card) => {
    card.dataset.active = String(Number(card.dataset.index) === index);
  });
}

function syllableAtPointer(event) {
  const layout = state.scopeLayout;
  if (!layout || !layout.model) return null;
  const bounds = els.staff.getBoundingClientRect();
  const x = event.clientX - bounds.left;
  const index = layout.model.syllables.findIndex((syllable) => x >= layout.xOf(syllable.span.start) && x <= layout.xOf(syllable.span.end));
  return index >= 0 ? index : null;
}

function sizeLiveCanvas() {
  const ratio = window.devicePixelRatio || 1;
  const width = els.scopePlot.clientWidth;
  const height = els.scopePlot.clientHeight;
  const pixelWidth = Math.round(width * ratio);
  const pixelHeight = Math.round(height * ratio);
  if (els.liveCanvas.width !== pixelWidth || els.liveCanvas.height !== pixelHeight) {
    els.liveCanvas.width = pixelWidth;
    els.liveCanvas.height = pixelHeight;
  }
  const context = els.liveCanvas.getContext("2d");
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  return { context, width, height };
}

function clearLiveCanvas() {
  const context = els.liveCanvas.getContext("2d");
  context.setTransform(1, 0, 0, 1, 0, 0);
  context.clearRect(0, 0, els.liveCanvas.width, els.liveCanvas.height);
}

function drawLiveRibbon() {
  const { context, width, height } = sizeLiveCanvas();
  const geometry = scopeGeometry(width, height);
  const styles = getComputedStyle(document.documentElement);
  const ink = styles.getPropertyValue("--live-ink").trim() || "white";
  const accent = styles.getPropertyValue("--vinyl").trim() || "red";
  const points = take.points;
  const xOf = (seconds) => geometry.left + (seconds / take.windowSeconds) * geometry.plotWidth;
  context.clearRect(0, 0, width, height);
  context.lineCap = "round";
  context.lineJoin = "round";
  context.strokeStyle = ink;
  for (let index = 1; index < points.length; index += 1) {
    const a = points[index - 1];
    const b = points[index];
    if (a.chao === null || b.chao === null) continue;
    context.globalAlpha = 0.92;
    context.lineWidth = 2 + 10 * Math.min(1, ((a.rms + b.rms) / 2) * 9);
    context.beginPath();
    context.moveTo(xOf(a.t), geometry.y(a.chao));
    context.lineTo(xOf(b.t), geometry.y(b.chao));
    context.stroke();
  }
  context.globalAlpha = 1;
  const head = points[points.length - 1];
  if (head) {
    const headX = xOf(head.t);
    context.strokeStyle = accent;
    context.globalAlpha = 0.5;
    context.lineWidth = 1;
    context.beginPath();
    context.moveTo(headX, geometry.top - 6);
    context.lineTo(headX, geometry.top + geometry.plotHeight);
    context.stroke();
    context.globalAlpha = 1;
    if (head.chao !== null) {
      const headY = geometry.y(head.chao);
      context.fillStyle = accent;
      context.beginPath();
      context.arc(headX, headY, 5, 0, Math.PI * 2);
      context.fill();
      context.fillStyle = ink;
      context.font = "600 12px \"Red Hat Mono\", ui-monospace, monospace";
      context.textAlign = headX > width - 80 ? "right" : "left";
      context.fillText(`${Math.round(head.hz)} Hz`, headX + (context.textAlign === "right" ? -10 : 10), headY - 10);
    }
  }
}

function setScopeMode(mode) {
  state.scopeMode = mode;
  if (mode !== "live") clearLiveCanvas();
  renderScope();
}

function setRecordUi(phase) {
  const recording = phase === "recording";
  els.record.setAttribute("aria-pressed", String(recording));
  els.record.dataset.busy = String(phase === "analyzing" || phase === "starting");
  els.record.disabled = phase === "analyzing" || phase === "unavailable" || !state.current;
  els.recordLabel.textContent = recording ? "Stop" : "Record";
  const idleStatus = state.analysis
    ? `scored ${Math.round(state.analysis.overall_score ?? 0)} · record again`
    : recordHint();
  const status = {
    idle: idleStatus,
    starting: "opening microphone…",
    recording: "speak now · release or tap to stop",
    analyzing: "reading your contour…",
    unavailable: "microphone unavailable",
  }[phase];
  els.recordStatus.textContent = status;
  if (!recording) els.record.style.setProperty("--level", "0");
  if (phase === "idle") els.recordTimer.textContent = state.analysis ? `${(state.analysis.speech_duration_ms / 1000).toFixed(1)} s` : "0.0 s";
}

function onLiveFrame(reading, session) {
  if (!session || session !== take.session) return;
  let hz = null;
  if (reading.hz) {
    take.recentHz.push(reading.hz);
    if (take.recentHz.length > 3) take.recentHz.shift();
    hz = [...take.recentHz].sort((a, b) => a - b)[Math.floor(take.recentHz.length / 2)];
  } else {
    take.recentHz = [];
  }
  take.points.push({ t: reading.elapsed, chao: hz ? hzToChao(hz) : null, hz, rms: reading.rms });
  if (reading.elapsed > take.windowSeconds * 0.94) take.windowSeconds = reading.elapsed / 0.8;
  els.record.style.setProperty("--level", Math.min(1, reading.rms * 7).toFixed(3));
  els.recordTimer.textContent = `${reading.elapsed.toFixed(1)} s`;
  drawLiveRibbon();
  if (reading.elapsed >= MAX_TAKE_SECONDS) finishTake();
}

function recordHint() {
  return coarsePointerQuery.matches ? "hold or tap to record" : "hold space or tap to record";
}

function practiceShown() {
  const shown = callModule("shellPracticeShown");
  return shown === undefined ? true : Boolean(shown);
}

function bringResultIntoView() {
  const transport = document.getElementById("transport");
  const scope = document.getElementById("scope");
  const summary = els.verdictBody && els.verdictBody.querySelector ? els.verdictBody.querySelector(".verdict-summary") : null;
  if (!transport || !scope || !summary || typeof window.getComputedStyle !== "function") return;
  if (window.getComputedStyle(transport).position !== "fixed") return;
  if (summary.getBoundingClientRect().bottom <= transport.getBoundingClientRect().top) return;
  scope.scrollIntoView({ block: "start", behavior: reduceMotionQuery.matches ? "auto" : "smooth" });
}

function revealStage() {
  if (!practiceShown()) callModule("shellShow", "practice", { push: true });
}

function pressStart() {
  if (take.session || take.pending) {
    take.pressAt = 0;
    finishTake();
    return;
  }
  take.pressAt = performance.now();
  beginTake();
}

function pressEnd() {
  if (!take.pressAt) return;
  const held = performance.now() - take.pressAt;
  take.pressAt = 0;
  if (held >= HOLD_THRESHOLD_MS && (take.session || take.pending)) finishTake();
}

function discardTake(mode) {
  if (mode && take.mode !== mode) return;
  if (!take.session && !take.pending) return;
  take.token += 1;
  if (take.session) take.session.cancel();
  take.session = null;
  take.pending = false;
  take.stopWhenReady = false;
  take.pressAt = 0;
  setScopeMode("preview");
  setRecordUi("idle");
}

async function beginTake() {
  if (state.busy || take.session || take.pending || !state.current || callModule("shadowBusy")) return;
  const problem = micSupportProblem();
  if (problem) {
    showMicBanner(problem);
    take.pressAt = 0;
    return;
  }
  stopAllAudio();
  const token = (take.token += 1);
  take.mode = callModule("talkActive") ? "talk" : "main";
  take.pending = true;
  take.stopWhenReady = false;
  take.points = [];
  take.recentHz = [];
  take.windowSeconds = Math.max(2.2, state.current.syllables.length * 0.9 + 0.8);
  setRecordUi("starting");
  let session;
  try {
    session = await openCapture(onLiveFrame);
  } catch (error) {
    if (token !== take.token) return;
    take.pending = false;
    take.pressAt = 0;
    showMicBanner(describeMicError(error));
    setRecordUi("idle");
    return;
  }
  if (token !== take.token) {
    session.cancel();
    return;
  }
  take.session = session;
  take.pending = false;
  hideMicBanner();
  setActiveSyllable(null);
  setScopeMode("live");
  setRecordUi("recording");
  if (take.stopWhenReady) finishTake();
}

async function finishTake() {
  if (take.pending) {
    take.stopWhenReady = true;
    return;
  }
  if (!take.session) return;
  const session = take.session;
  const mode = take.mode;
  take.session = null;
  const { samples, sampleRate } = session.stop();
  const seconds = samples.length / sampleRate;
  if (seconds < MIN_TAKE_SECONDS) {
    setScopeMode("preview");
    setRecordUi("idle");
    showToast("That take was too short. Hold the key for the whole word.");
    return;
  }
  if ((mode === "talk") !== Boolean(callModule("talkActive"))) {
    setScopeMode("preview");
    setRecordUi("idle");
    return;
  }
  const blob = samplesToWav(samples, sampleRate);
  if (state.takeUrl) URL.revokeObjectURL(state.takeUrl);
  state.takeUrl = URL.createObjectURL(blob);
  updateTransport();
  if (mode === "talk") {
    await callModule("scenariosHandleTake", blob);
    return;
  }
  await analyzeTake(blob);
}

async function analyzeTake(blob) {
  const item = state.current;
  const form = new FormData();
  form.append("audio", blob, "take.wav");
  if (state.custom && state.custom.item === item) {
    form.append("custom_pinyin", state.custom.pinyin);
    if (state.custom.hanzi) form.append("custom_hanzi", state.custom.hanzi);
  } else {
    form.append("item_id", item.id);
  }
  if (state.profile) {
    form.append("f0_low_hz", String(state.profile.f0_low_hz));
    form.append("f0_high_hz", String(state.profile.f0_high_hz));
    if (state.profile.f0_median_hz) form.append("f0_median_hz", String(state.profile.f0_median_hz));
  }
  form.append("voice", state.prefs.voice);

  state.busy = true;
  state.analysisError = null;
  setRecordUi("analyzing");
  setScopeMode("preview");
  try {
    const result = await api.analyze(form);
    if (state.current !== item) return;
    state.analysis = result;
    recordMastery(item, result.overall_score, result.mastery_entry);
    state.busy = false;
    renderVerdict();
    renderScope({ animate: true });
    refreshRailMastery();
    bringResultIntoView();
    emitHook("analysis", { item, result, custom: Boolean(state.custom && state.custom.item === item) });
  } catch (error) {
    if (state.current !== item) return;
    state.analysis = null;
    state.analysisError = error;
    state.busy = false;
    renderVerdict();
    renderScope();
  } finally {
    state.busy = false;
    setRecordUi("idle");
    updateScopeMessage();
  }
}

function stopPlayback() {
  if (playback.audio) {
    playback.audio.pause();
    playback.audio.removeAttribute("src");
    playback.audio.load();
  }
  window.cancelAnimationFrame(playback.frame);
  if (playback.button) playback.button.dataset.playing = "false";
  const playhead = document.getElementById("playhead");
  if (playhead) playhead.dataset.active = "false";
  playback.audio = null;
  playback.button = null;
  playback.mapFraction = null;
}

function stopAllAudio() {
  stopPlayback();
  callModule("humStop");
  callModule("talkStopAudio");
  callModule("shadowStopPlayer");
}

function startPlayback(url, button, mapFraction, rate = 1) {
  const sameButton = playback.button === button;
  stopAllAudio();
  if (sameButton) return;
  const audio = new Audio(url);
  audio.playbackRate = rate;
  audio.defaultPlaybackRate = rate;
  playback.audio = audio;
  playback.button = button;
  playback.mapFraction = mapFraction;
  button.dataset.playing = "true";
  audio.addEventListener("ended", () => {
    if (playback.audio === audio) stopPlayback();
  });
  audio.addEventListener("error", () => {
    if (playback.audio !== audio) return;
    stopPlayback();
    showToast("That audio could not be played. The voice file may still be generating, so try again in a moment.");
  });
  audio.play().then(tickPlayhead).catch(() => {
    if (playback.audio === audio) stopPlayback();
  });
}

function followPlayhead(x) {
  const scroller = els.scopeScroll;
  if (scroller.dataset.long !== "true") return;
  const margin = 48;
  if (x < scroller.scrollLeft + margin) scroller.scrollLeft = Math.max(0, x - margin);
  else if (x > scroller.scrollLeft + scroller.clientWidth - margin) scroller.scrollLeft = x - scroller.clientWidth + margin;
}

function tickPlayhead() {
  const audio = playback.audio;
  const layout = state.scopeLayout;
  const playhead = document.getElementById("playhead");
  if (!audio || !playhead || !layout || !layout.model || state.scopeMode === "live") return;
  if (audio.duration && Number.isFinite(audio.duration)) {
    const fraction = clamp(audio.currentTime / audio.duration, 0, 1);
    const norm = playback.mapFraction ? playback.mapFraction(fraction) : fraction;
    const x = layout.xOf(norm);
    const visible = x >= layout.geometry.left && x <= layout.geometry.left + layout.geometry.plotWidth;
    playhead.setAttribute("x1", x.toFixed(1));
    playhead.setAttribute("x2", x.toFixed(1));
    playhead.dataset.active = String(visible);
    followPlayhead(x);
  }
  playback.frame = window.requestAnimationFrame(tickPlayhead);
}

function nativeAudioUrl() {
  const item = state.current;
  if (!item) return null;
  if (state.custom && state.custom.item === item) return state.custom.audioUrl;
  const reference = referenceFor(item);
  return reference?.audio_url || api.referenceAudioUrl(item.id, state.prefs.voice);
}

function playNative() {
  const url = nativeAudioUrl();
  if (!url || els.playNative.disabled) return;
  const model = state.scopeLayout?.model;
  startPlayback(url, els.playNative, model ? model.nativeFraction : null, playbackSpeed());
}

function playYours() {
  if (!state.takeUrl || els.playYours.disabled) return;
  startPlayback(state.takeUrl, els.playYours, (fraction) => fraction);
}

function updateTransport() {
  els.playNative.disabled = !nativeAudioUrl();
  els.playYours.disabled = !state.takeUrl;
  if (!state.busy && !take.session && !take.pending) setRecordUi(micSupportProblem() ? "unavailable" : "idle");
}

function categoryListFor(item) {
  if (!item) return [];
  return state.lists[item.category] || [];
}

function renderWord() {
  const item = state.current;
  els.wordPlate.setAttribute("aria-busy", "false");
  els.wordHanzi.textContent = item.hanzi || spokenPinyin(item);
  els.wordPlate.dataset.multi = String(item.syllables.length >= 3);
  els.wordPlate.dataset.long = String(item.syllables.length >= SCOPE_LONG_FROM);
  const changed = hasSandhi(item);
  let pinyin = "";
  if (changed) {
    pinyin += `<span class="pinyin-written"><span class="visually-hidden">written</span><s>${escapeHtml(lexicalPinyin(item))}</s><span class="pinyin-arrow" aria-hidden="true">→</span><span class="visually-hidden">said</span></span>`;
  }
  pinyin += `<span class="pinyin-said">${item.syllables.map(syllableMarkup).join("")}</span>`;
  els.wordPinyin.innerHTML = pinyin;
  els.wordGloss.textContent = item.english || "";
  els.wordTip.textContent = item.tip || "";
  els.wordTip.hidden = !item.tip;

  const notes = [...(item.sandhi_notes || [])];
  item.syllables.forEach((syllable) => {
    if (syllable.tone_variant === "half3" && syllable.sandhi_note) notes.push(`${syllable.pinyin_spoken}: ${syllable.sandhi_note}`);
  });
  els.wordNotes.innerHTML = notes.map((note) => `<li>${escapeHtml(note)}</li>`).join("");

  const list = activeList(item);
  const index = list.indexOf(item);
  els.wordPosition.textContent = index >= 0 ? `${index + 1} / ${list.length}` : "sandbox";
  els.itemPrev.disabled = index < 0;
  els.itemNext.disabled = index < 0;
  document.title = `${item.hanzi || spokenPinyin(item)} · 声调 Shēngdiào`;
}

function syllableMarkup(syllable) {
  const changed = syllable.lexical_tone !== syllable.spoken_tone;
  return `<span class="syllable" data-changed="${changed}">${toneLetterSvg(syllable.spoken_tone, syllable.tone_variant)}<span class="syllable-text">${escapeHtml(syllable.pinyin_spoken)}</span><span class="syllable-legend">${escapeHtml(variantLegend(syllable))}</span></span>`;
}

function renderVerdict() {
  const result = state.analysis;
  if (state.analysisError) {
    els.verdictEmpty.hidden = true;
    els.verdictBody.hidden = false;
    els.verdictBody.innerHTML = `<div class="verdict-error" role="alert"><svg class="icon" aria-hidden="true"><use href="#icon-alert"/></svg><div><p class="verdict-error-title">That take could not be scored</p><p class="verdict-error-body">${escapeHtml(state.analysisError.message)}${state.analysisError.status ? " Speak a little louder and closer to the mic, then record again." : ""}</p></div></div>`;
    return;
  }
  if (!result) {
    els.verdictEmpty.hidden = false;
    els.verdictBody.hidden = true;
    els.verdictBody.innerHTML = "";
    return;
  }
  const syllables = result.syllables || [];
  const judged = syllables.filter((syllable) => !syllable.unsure);
  const unclear = syllables.length - judged.length;
  const matched = judged.filter((syllable) => syllable.detected_tone === syllable.expected_tone).length;
  const overall = Math.round(result.overall_score ?? 0);
  const seal = result.all_tones_matched
    ? `<div class="seal" role="img" aria-label="All tones matched"><span lang="zh-Hans" aria-hidden="true">准</span></div>`
    : "";
  const facts = [
    `${matched} of ${judged.length} tones matched`,
    unclear ? `${unclear} tone${unclear === 1 ? "" : "s"} unclear` : "",
    result.speech_duration_ms ? `${(result.speech_duration_ms / 1000).toFixed(2)} s of speech` : "",
    result.calibrated ? "scored on your calibrated range" : "default range · calibrate for sharper scores",
  ].filter(Boolean);
  const soundLine = soundSummaryMarkup(result);
  els.verdictEmpty.hidden = true;
  els.verdictBody.hidden = false;
  els.verdictBody.innerHTML = `
    <div class="verdict-summary">
      <div class="verdict-score" data-status="${statusForScore(overall)}" aria-label="Overall score ${overall} of 100"><span class="verdict-score-value">${overall}</span><span class="verdict-score-max">/100</span></div>
      <div class="verdict-text">
        <p class="verdict-headline">${escapeHtml(result.summary || "")}</p>
        <p class="verdict-facts">${facts.map((fact) => `<span>${escapeHtml(fact)}</span>`).join("")}</p>
        ${soundLine}
      </div>
      ${seal}
    </div>
    <div class="syllable-cards" data-count="${syllables.length}">${syllables.map(syllableCardMarkup).join("")}</div>
  `;
}

function soundSummaryMarkup(result) {
  if (!result.phoneme_available) return "";
  const score = result.sound_score;
  if (score === null || score === undefined || !Number.isFinite(score) || score >= 70) return "";
  const heard = result.heard_text ? `<span class="sound-heard">heard: <span lang="zh-Hans">${escapeHtml(result.heard_text)}</span></span>` : "";
  const summary = result.sound_summary ? `<span class="sound-summary">${escapeHtml(result.sound_summary)}</span>` : "";
  if (!heard && !summary) return "";
  return `<p class="verdict-sound">${heard}${summary}</p>`;
}

function soundTagMarkup(sound) {
  if (!sound || sound.available === false || sound.matched !== false) return "";
  const note = typeof sound.note === "string" ? sound.note : "";
  const split = note.indexOf(" — ");
  const head = split >= 0 ? note.slice(0, split).trim() : note.trim();
  const tip = split >= 0 ? note.slice(split + 3).trim() : "";
  const unheard = !sound.heard_pinyin;
  const tag = unheard ? "not heard" : head || `heard ${sound.heard_pinyin}`;
  const label = unheard ? "This syllable was not heard" : `Sound check: ${note || tag}`;
  return `<div class="sound-check" role="note" aria-label="${escapeHtml(label)}"><span class="sound-tag">${escapeHtml(tag)}</span>${tip ? `<span class="sound-tip">${escapeHtml(tip)}</span>` : ""}</div>`;
}

function syllableCardMarkup(syllable, index) {
  const status = syllable.status || statusForScore(syllable.score ?? 0);
  const matches = syllable.detected_tone === syllable.expected_tone;
  const sandhi = syllable.sandhi_note ? `<span class="sandhi-tag">${escapeHtml(syllable.sandhi_note)}</span>` : "";
  const duration = Number.isFinite(syllable.duration_ms) ? `<span>${Math.round(syllable.duration_ms)} ms</span>` : "";
  const heardLetter = syllable.detected_tone ? toneLetterSvg(syllable.detected_tone, "canonical") : "";
  return `<article class="syllable-card" tabindex="0" data-index="${index}" data-active="${state.activeSyllable === index}" aria-label="Syllable ${index + 1}, ${escapeHtml(syllable.pinyin_spoken)}, ${syllable.unsure ? "tone unclear, not scored" : `${status}, ${syllable.score} of 100`}">
    <header class="syllable-card-head">
      <span class="syllable-card-han" lang="zh-Hans">${escapeHtml(syllable.hanzi || "")}</span>
      <span class="syllable-card-pinyin">${escapeHtml(syllable.pinyin_spoken)}<span class="syllable-card-variant">${escapeHtml(variantLegend({ lexical_tone: syllable.lexical_tone, spoken_tone: syllable.expected_tone, tone_variant: syllable.tone_variant }))}</span></span>
      <span class="score-badge" data-status="${status}">${syllable.unsure ? "?" : Math.round(syllable.score ?? 0)}</span>
    </header>
    <dl class="tone-compare">
      <div><dt>aim for</dt><dd>${toneLetterSvg(syllable.expected_tone, syllable.tone_variant)}${escapeHtml(toneLabel(syllable.expected_tone, syllable.tone_variant))}</dd></div>
      <div><dt>heard</dt><dd data-match="${syllable.unsure ? "unclear" : matches}">${heardLetter}${escapeHtml(toneLabel(syllable.detected_tone, "canonical"))}</dd></div>
    </dl>
    <p class="syllable-feedback">${escapeHtml(syllable.feedback || "")}</p>
    ${soundTagMarkup(syllable.sound)}
    <p class="syllable-foot">${duration}${sandhi}</p>
  </article>`;
}

function masteryEntry(itemId) {
  const entry = state.mastery[itemId];
  return entry && Number.isFinite(entry.ema) ? entry : null;
}

function recordMastery(item, score, serverEntry) {
  if (!item || (state.custom && state.custom.item === item) || !Number.isFinite(score)) return;
  if (serverEntry && Number.isFinite(serverEntry.ema)) {
    state.mastery[item.id] = { ...serverEntry };
    writeStore(STORAGE_KEYS.mastery, state.mastery);
    return;
  }
  const previous = masteryEntry(item.id);
  const rounded = Math.round(score);
  state.mastery[item.id] = {
    ema: previous ? Math.round(previous.ema * 0.4 + rounded * 0.6) : rounded,
    best: previous ? Math.max(previous.best, rounded) : rounded,
    last: rounded,
    attempts: (previous ? previous.attempts : 0) + 1,
    last_at: new Date().toISOString(),
  };
  writeStore(STORAGE_KEYS.mastery, state.mastery);
}

function masteryAttributes(itemId) {
  const entry = masteryEntry(itemId);
  if (!entry) return { level: "untried", label: "not tried yet", score: "" };
  return {
    level: statusForScore(entry.ema),
    label: `running score ${entry.ema}, best ${entry.best}, ${entry.attempts} ${entry.attempts === 1 ? "take" : "takes"}`,
    score: String(entry.ema),
    amount: clamp(22 + entry.attempts * 6, 22, 52),
  };
}

function pairGroup(pairKey) {
  return state.pairGroups.get(pairKey) || [];
}

function pairSummary(pairKey) {
  const group = pairGroup(pairKey);
  const server = state.server.online ? state.server.pairMastery?.[pairKey] : null;
  if (server && Number.isFinite(server.ema)) {
    return {
      ema: Math.round(server.ema),
      attempts: server.attempts || 0,
      tried: server.items_tried ?? server.tried_words ?? 0,
      total: server.total_words ?? group.length,
    };
  }
  const entries = group.map((item) => masteryEntry(item.id)).filter(Boolean);
  if (!entries.length) return { ema: null, attempts: 0, tried: 0, total: group.length };
  const attempts = entries.reduce((total, entry) => total + (entry.attempts || 0), 0);
  const ema = Math.round(entries.reduce((total, entry) => total + entry.ema, 0) / entries.length);
  return { ema, attempts, tried: entries.length, total: group.length };
}

function pairPick(pairKey) {
  const group = pairGroup(pairKey);
  if (!group.length) return null;
  if (state.current?.pair_key === pairKey && group.includes(state.current)) return state.current;
  return state.byId.get(state.prefs.pairPick?.[pairKey]) || group[0];
}

function pairLabel(pairKey) {
  const [first, second] = String(pairKey).split("-");
  return `${first}+${second === "5" ? "0" : second}`;
}

function renderMatrix() {
  const header = MATRIX_COLUMNS.map((tone) => `<div class="matrix-axis" role="columnheader">${toneLetterSvg(tone, tone === 5 ? "neutral" : "canonical")}<span>${tone === 5 ? "T5" : `T${tone}`}</span></div>`).join("");
  const rows = MATRIX_ROWS.map((first) => {
    const cells = MATRIX_COLUMNS.map((second) => {
      const item = pairPick(`${first}-${second}`);
      if (!item) return `<div class="matrix-slot" role="gridcell"></div>`;
      return `<div class="matrix-slot" role="gridcell">${matrixCellMarkup(item)}</div>`;
    }).join("");
    return `<div class="matrix-row" role="row" data-first="${first}"><div class="matrix-axis" role="rowheader">${toneLetterSvg(first, "canonical")}<span>T${first}</span><span class="matrix-axis-name">${escapeHtml(TONE_NAMES[first])} first</span></div>${cells}</div>`;
  }).join("");
  els.matrix.innerHTML = `<div class="matrix-row matrix-head" role="row"><div class="matrix-axis matrix-corner" role="columnheader"><span class="visually-hidden">first tone, second tone</span><span aria-hidden="true">1st / 2nd</span></div>${header}</div>${rows}`;
  syncRovingFocus();
}

function matrixCellMarkup(item) {
  const summary = pairSummary(item.pair_key);
  const level = summary.ema === null ? "untried" : statusForScore(summary.ema);
  const sandhiMark = pairGroup(item.pair_key).some(hasSandhi) ? `<span class="matrix-sandhi-mark" aria-hidden="true"></span>` : "";
  const coverage = summary.total > 1
    ? `<span class="matrix-coverage" aria-hidden="true">${Array.from({ length: summary.total }, (_, index) => `<i data-on="${index < summary.tried}"></i>`).join("")}</span>`
    : "";
  const label = summary.ema === null
    ? "not tried yet"
    : `running score ${summary.ema} across ${summary.tried} of ${summary.total} words, ${summary.attempts} ${summary.attempts === 1 ? "take" : "takes"}`;
  const current = state.current?.pair_key === item.pair_key && state.current?.category === item.category && state.custom?.item !== state.current;
  return `<button class="matrix-cell" type="button" tabindex="-1" data-item-id="${escapeHtml(item.id)}" data-pair-key="${escapeHtml(item.pair_key)}" data-mastery="${level}" data-current="${current}" aria-label="${escapeHtml(`Tones ${pairLabel(item.pair_key)}: ${item.hanzi} ${spokenPinyin(item)}, ${item.english}${hasSandhi(item) ? ", tone sandhi" : ""}. ${label}`)}">
    ${sandhiMark}<span class="matrix-pair" aria-hidden="true">${escapeHtml(pairLabel(item.pair_key))}</span>
    <span class="matrix-score" aria-hidden="true">${summary.ema ?? "–"}</span>
    <span class="matrix-han" lang="zh-Hans">${escapeHtml(item.hanzi)}</span>
    <span class="matrix-pinyin">${escapeHtml(spokenPinyin(item))}</span>
    <span class="matrix-gloss">${escapeHtml(item.english)}</span>
    ${coverage}
  </button>`;
}

function renderWordVariants() {
  const item = state.current;
  const group = item && item.category === "pair" && state.custom?.item !== item ? pairGroup(item.pair_key) : [];
  if (group.length < 2) {
    els.wordVariants.hidden = true;
    els.wordVariants.innerHTML = "";
    return;
  }
  const index = group.indexOf(item);
  const pills = group.map((word, position) => {
    const entry = masteryEntry(word.id);
    const level = entry ? statusForScore(entry.ema) : "untried";
    return `<button class="variant-pill" type="button" data-variant-id="${escapeHtml(word.id)}" aria-pressed="${word === item}" data-mastery="${level}" aria-label="${escapeHtml(`Word ${position + 1} of ${group.length}: ${word.hanzi} ${spokenPinyin(word)}, ${word.english}. ${entry ? `running score ${entry.ema}` : "not tried yet"}`)}"><span class="variant-dot" aria-hidden="true"></span><span lang="zh-Hans">${escapeHtml(word.hanzi)}</span></button>`;
  }).join("");
  els.wordVariants.hidden = false;
  els.wordVariants.innerHTML = `<span class="variant-legend"><span class="variant-pair">${escapeHtml(pairLabel(item.pair_key))}</span><span class="variant-count">${index + 1}/${group.length}</span></span><div class="variant-pills" role="group" aria-label="${escapeHtml(`Words for tones ${pairLabel(item.pair_key)}`)}">${pills}</div><button class="key key-icon key-shuffle" type="button" id="variant-shuffle" aria-label="${escapeHtml(`Next word for tones ${pairLabel(item.pair_key)}`)}"><svg class="icon" aria-hidden="true"><use href="#icon-shuffle"/></svg></button>`;
}

function cycleVariant(delta = 1) {
  const item = state.current;
  if (!item || item.category !== "pair") return;
  const group = pairGroup(item.pair_key);
  if (group.length < 2) return;
  const index = group.indexOf(item);
  selectItem(group[(index + delta + group.length) % group.length]);
}

function syncRovingFocus() {
  const cells = Array.from(els.matrix.querySelectorAll(".matrix-cell"));
  if (!cells.length) return;
  const current = cells.find((cell) => cell.dataset.current === "true") || cells[0];
  cells.forEach((cell) => {
    cell.tabIndex = cell === current ? 0 : -1;
  });
}

function renderList(category, target) {
  target.innerHTML = state.lists[category].map((item) => {
    const mastery = masteryAttributes(item.id);
    const written = hasSandhi(item) ? `<s>${escapeHtml(lexicalPinyin(item))}</s> → ` : "";
    return `<li><button class="drill-row" type="button" data-item-id="${escapeHtml(item.id)}" data-current="${state.current === item}" aria-label="${escapeHtml(`${item.hanzi} ${spokenPinyin(item)}, ${item.english}. ${mastery.label}`)}">
      <span class="drill-row-han" lang="zh-Hans">${escapeHtml(item.hanzi)}</span>
      <span class="drill-row-text"><span class="drill-row-pinyin">${written}${escapeHtml(spokenPinyin(item))}</span><span class="drill-row-gloss">${escapeHtml(item.english)}</span></span>
      <span class="mastery-pill" data-mastery="${mastery.level}">${mastery.score || "—"}</span>
    </button></li>`;
  }).join("");
}

function renderRail() {
  renderMatrix();
  renderList("single", els.listSingle);
  renderList("sandhi", els.listSandhi);
  callModule("packsRender");
  callModule("duelsRender");
}

function refreshRailMastery() {
  const focusedId = document.activeElement?.dataset?.itemId;
  renderRail();
  if (focusedId) document.querySelector(`[data-item-id="${CSS.escape(focusedId)}"]`)?.focus();
}

function markCurrentInRail() {
  const isCustom = state.custom?.item === state.current;
  document.querySelectorAll("[data-item-id]").forEach((node) => {
    const samePair = node.dataset.pairKey && node.dataset.pairKey === state.current?.pair_key && state.current?.category === "pair";
    node.dataset.current = String(!isCustom && (state.current?.id === node.dataset.itemId || Boolean(samePair)));
  });
  syncRovingFocus();
}

function setQueue(items, label) {
  const list = (items || []).filter(Boolean);
  state.queue = list.length ? { items: list, label: label || "" } : null;
}

function activeList(item) {
  if (state.queue && state.queue.items.includes(item)) return state.queue.items;
  return categoryListFor(item);
}

function selectItem(item, { reveal = false } = {}) {
  if (!item) return;
  if (take.session || take.pending) return;
  stopPlayback();
  state.current = item;
  state.analysis = null;
  state.analysisError = null;
  state.activeSyllable = null;
  if (state.takeUrl) {
    URL.revokeObjectURL(state.takeUrl);
    state.takeUrl = null;
  }
  const isCustom = Boolean(state.custom && state.custom.item === item);
  if (state.queue && !state.queue.items.includes(item)) state.queue = null;
  if (!isCustom) {
    state.prefs.itemId = item.id;
    if (item.category === "pair" && item.pair_key) {
      const previousPick = state.prefs.pairPick?.[item.pair_key];
      state.prefs.pairPick = { ...(state.prefs.pairPick || {}), [item.pair_key]: item.id };
      if (previousPick !== item.id && els.matrix) renderMatrix();
    }
    savePrefs();
  }
  renderWord();
  renderWordVariants();
  renderVerdict();
  markCurrentInRail();
  state.scopeMode = "preview";
  loadReference(item);
  renderScope();
  updateTransport();
  if (reveal) revealStage();
  emitHook("select", { item, custom: isCustom });
}

async function loadReference(item) {
  if (state.custom && state.custom.item === item) {
    state.referenceStatus = "idle";
    return;
  }
  const voice = state.prefs.voice;
  const key = `${item.id}|${voice}`;
  if (state.referenceCache.has(key)) {
    state.referenceStatus = "ready";
    return;
  }
  state.referenceStatus = "loading";
  updateScopeMessage();
  try {
    const reference = await api.reference(item.id, voice);
    state.referenceCache.set(key, reference);
    if (state.current === item && state.prefs.voice === voice) {
      state.referenceStatus = "ready";
      if (state.scopeMode !== "live") renderScope();
      updateTransport();
    }
  } catch {
    if (state.current === item && state.prefs.voice === voice) {
      state.referenceStatus = "error";
      updateScopeMessage();
    }
  }
}

function stepItem(delta) {
  const list = activeList(state.current);
  const index = list.indexOf(state.current);
  if (index < 0 || !list.length) return;
  selectItem(list[(index + delta + list.length) % list.length]);
}

function drillWeakestPair() {
  const keys = [...state.pairGroups.keys()];
  if (!keys.length) return;
  const summaries = keys.map((key) => ({ key, ...pairSummary(key) }));
  const tried = summaries.filter((summary) => summary.ema !== null);
  const untried = summaries.filter((summary) => summary.ema === null);
  const weakest = [...tried].sort((a, b) => a.ema - b.ema || a.attempts - b.attempts)[0];
  let choice = weakest;
  if (!weakest || (untried.length && weakest.ema >= 80)) choice = untried[0] || weakest;
  const group = pairGroup(choice.key);
  const word = group.find((item) => !masteryEntry(item.id)) || [...group].sort((a, b) => masteryEntry(a.id).ema - masteryEntry(b.id).ema)[0];
  selectItem(word, { reveal: true });
  showToast(choice.ema !== null
    ? `Weakest pair: tones ${pairLabel(choice.key)}, running score ${choice.ema} over ${choice.tried} of ${choice.total} words.`
    : `Untried pair: tones ${pairLabel(choice.key)}, starting with ${word.hanzi} ${spokenPinyin(word)}.`);
}

function setTab(name, { focus = false } = {}) {
  const tab = els.tabs.find((candidate) => candidate.dataset.tab === name) || els.tabs[0];
  els.tabs.forEach((candidate) => {
    const selected = candidate === tab;
    candidate.setAttribute("aria-selected", String(selected));
    candidate.tabIndex = selected ? 0 : -1;
    document.getElementById(candidate.getAttribute("aria-controls")).hidden = !selected;
  });
  state.prefs.tab = tab.dataset.tab;
  savePrefs();
  if (focus) tab.focus();
}

function onTabKeydown(event) {
  const index = els.tabs.indexOf(event.currentTarget);
  const moves = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: els.tabs.length - 1 };
  if (!(event.key in moves)) return;
  event.preventDefault();
  event.stopPropagation();
  const next = els.tabs[(moves[event.key] + els.tabs.length) % els.tabs.length];
  setTab(next.dataset.tab, { focus: true });
}

function onMatrixKeydown(event) {
  const cell = event.target.closest(".matrix-cell");
  if (!cell) return;
  const moves = { ArrowRight: [0, 1], ArrowLeft: [0, -1], ArrowDown: [1, 0], ArrowUp: [-1, 0] };
  if (!(event.key in moves)) return;
  event.preventDefault();
  event.stopPropagation();
  const item = state.byId.get(cell.dataset.itemId);
  const [first, second] = item.pair_key.split("-").map(Number);
  const [rowDelta, columnDelta] = moves[event.key];
  const nextFirst = clamp(first + rowDelta, 1, 4);
  const nextSecond = clamp(second + columnDelta, 1, 5);
  if (nextFirst !== first) callModule("todaySetSection", nextFirst);
  const target = els.matrix.querySelector(`.matrix-cell[data-pair-key="${nextFirst}-${nextSecond}"]`);
  if (!target) return;
  els.matrix.querySelectorAll(".matrix-cell").forEach((node) => {
    node.tabIndex = node === target ? 0 : -1;
  });
  target.focus();
}

let sandboxTimer = 0;
let sandboxRequest = 0;

function validatePinyin(text) {
  const tokens = text.trim().split(/\s+/).filter(Boolean);
  if (!tokens.length) return { ok: false, message: "Type at least one syllable, e.g. ni3 hao3." };
  if (tokens.length > CUSTOM_MAX_SYLLABLES) return { ok: false, message: `Up to ${CUSTOM_MAX_SYLLABLES} syllables, you typed ${tokens.length}.` };
  const invalid = tokens.filter((token) => !/^[a-züv]+[1-5]?$/i.test(token));
  if (invalid.length) return { ok: false, message: `Not numbered pinyin: ${invalid.join(", ")}. Use letters followed by a tone digit 1–5.` };
  return { ok: true, count: tokens.length };
}

function setSandboxHelp(message, isError) {
  els.sandboxPinyinHelp.textContent = message;
  els.sandboxPinyinHelp.dataset.error = String(Boolean(isError));
  els.sandboxPinyin.setAttribute("aria-invalid", String(Boolean(isError)));
}

function scheduleSandboxPreview() {
  window.clearTimeout(sandboxTimer);
  sandboxTimer = window.setTimeout(() => runSandboxPreview({ load: true }), 380);
}

const HANZI_PATTERN = /[\u3400-\u9fff]/;
const HANZI_GLOBAL = /[\u3400-\u9fff]/g;

function setSandboxAuto(isAuto) {
  els.sandboxPinyin.dataset.auto = String(Boolean(isAuto));
}

async function runSandboxPreview({ load }) {
  let pinyin = els.sandboxPinyin.value.trim();
  const hanzi = els.sandboxHanzi.value.trim();
  const hanziCount = Array.from(hanzi.replace(/\s/g, "")).length;
  if (!pinyin && !HANZI_PATTERN.test(hanzi)) {
    setSandboxHelp(SANDBOX_HELP, false);
    els.sandboxPreview.innerHTML = "";
    return null;
  }
  if (pinyin) {
    const check = validatePinyin(pinyin);
    if (!check.ok) {
      setSandboxHelp(check.message, true);
      return null;
    }
    setSandboxHelp(hanzi && hanziCount !== check.count
      ? `${check.count} syllables but ${hanziCount} characters. Match them one to one for per-syllable labels.`
      : SANDBOX_HELP, false);
  } else if ((hanzi.match(HANZI_GLOBAL) || []).length > CUSTOM_MAX_SYLLABLES) {
    setSandboxHelp(`Up to ${CUSTOM_MAX_SYLLABLES} characters, you typed ${(hanzi.match(HANZI_GLOBAL) || []).length}.`, true);
    return null;
  }
  const requestId = ++sandboxRequest;
  try {
    const payload = { pinyin, voice: state.prefs.voice };
    if (hanzi) payload.hanzi = hanzi;
    const response = await api.customPreview(payload);
    if (requestId !== sandboxRequest) return null;
    const auto = !pinyin && typeof response.pinyin === "string" && response.pinyin.trim() !== "";
    if (auto) {
      pinyin = response.pinyin.trim();
      els.sandboxPinyin.value = pinyin;
      setSandboxAuto(true);
      setSandboxHelp("Pinyin filled from your hanzi. Edit it if a reading is wrong.", false);
    }
    state.custom = { item: response.item, audioUrl: response.audio_url || null, pinyin, hanzi };
    renderSandboxPreview();
    if (load) selectItem(state.custom.item);
    return state.custom;
  } catch (error) {
    if (requestId !== sandboxRequest) return null;
    setSandboxHelp(error.message, true);
    return null;
  }
}

function renderSandboxPreview() {
  const custom = state.custom;
  if (!custom) {
    els.sandboxPreview.innerHTML = "";
    return;
  }
  const item = custom.item;
  const notes = (item.sandhi_notes || []).map((note) => `<p class="sandbox-preview-note">${escapeHtml(note)}</p>`).join("");
  const audio = custom.audioUrl ? "Example ready. Press Example or N to hear it." : `${customAudioHint(custom)}.`;
  els.sandboxPreview.innerHTML = `<div class="sandbox-preview-row">${hasSandhi(item) ? `<span class="pinyin-written"><s>${escapeHtml(lexicalPinyin(item))}</s><span class="pinyin-arrow" aria-hidden="true">→</span></span>` : ""}${item.syllables.map(syllableMarkup).join("")}</div>${notes}<p class="sandbox-preview-note">${audio}</p>`;
}

function renderCalibrationChip() {
  const profile = state.profile;
  els.calibrationOpen.dataset.calibrated = String(Boolean(profile));
  els.calibrationChipLabel.textContent = profile
    ? `${Math.round(profile.f0_low_hz)}–${Math.round(profile.f0_high_hz)} Hz`
    : "calibrate voice";
  els.calibrationOpen.setAttribute("aria-label", profile
    ? `Voice calibrated from ${Math.round(profile.f0_low_hz)} to ${Math.round(profile.f0_high_hz)} hertz. Recalibrate.`
    : "Calibrate your voice range");
}

const calibration = { session: null, pending: false, cancelled: false, readings: [], timer: 0 };

function showCalibrationStep(step) {
  els.calibrationSteps.forEach((node) => {
    node.hidden = node.dataset.step !== step;
  });
  const labels = { intro: "start 3-second sweep", recording: "stop", working: "measuring…", result: "redo sweep", error: "try again" };
  els.calibrationStartLabel.textContent = labels[step];
  els.calibrationStart.disabled = step === "working" || calibration.pending;
  els.calibrationReset.hidden = !state.profile || step === "recording" || step === "working";
}

function openCalibration() {
  if (take.session || take.pending) return;
  stopPlayback();
  const profile = state.profile;
  els.calibrationCurrent.hidden = !profile;
  if (profile) {
    els.calibrationCurrent.textContent = `Current range: ${Math.round(profile.f0_low_hz)}–${Math.round(profile.f0_high_hz)} Hz, median ${Math.round(profile.f0_median_hz)} Hz.`;
  }
  showCalibrationStep("intro");
  els.calibrationDialog.showModal();
}

function hzToMeterPercent(hz) {
  return clamp((Math.log2(hz / 60) / Math.log2(650 / 60)) * 100, 0, 100);
}

function onCalibrationFrame(reading, session) {
  if (!session || session !== calibration.session) return;
  els.sweepProgressBar.style.setProperty("--progress", Math.min(1, reading.elapsed / CALIBRATION_SECONDS).toFixed(3));
  if (reading.hz) {
    calibration.readings.push(reading.hz);
    els.sweepHz.textContent = `${Math.round(reading.hz)} Hz`;
    els.sweepNeedle.style.setProperty("--needle", `${hzToMeterPercent(reading.hz)}%`);
    els.sweepNeedle.style.setProperty("--needle-opacity", "1");
    const sorted = [...calibration.readings].sort((a, b) => a - b);
    const low = sorted[Math.floor(sorted.length * 0.05)];
    const high = sorted[Math.floor(sorted.length * 0.95)];
    els.sweepRange.style.setProperty("--range-start", `${hzToMeterPercent(low)}%`);
    els.sweepRange.style.setProperty("--range-width", `${hzToMeterPercent(high) - hzToMeterPercent(low)}%`);
    els.sweepReadout.textContent = `so far ${Math.round(low)}–${Math.round(high)} Hz`;
  } else {
    els.sweepNeedle.style.setProperty("--needle-opacity", "0.25");
  }
  if (reading.elapsed >= CALIBRATION_SECONDS) finishCalibration(session);
}

async function startCalibration() {
  if (calibration.pending) return;
  if (calibration.session) {
    finishCalibration(calibration.session);
    return;
  }
  const problem = micSupportProblem();
  if (problem) {
    els.calibrationError.innerHTML = `${escapeHtml(problem.title)}. ${problem.body}`;
    showCalibrationStep("error");
    return;
  }
  calibration.readings = [];
  els.sweepHz.textContent = "— Hz";
  els.sweepReadout.textContent = "listening…";
  els.sweepRange.style.setProperty("--range-width", "0%");
  els.sweepNeedle.style.setProperty("--needle-opacity", "0");
  els.sweepProgressBar.style.setProperty("--progress", "0");
  stopPlayback();
  calibration.pending = true;
  calibration.cancelled = false;
  showCalibrationStep("recording");
  let session;
  try {
    session = await openCapture(onCalibrationFrame);
  } catch (error) {
    if (calibration.cancelled) return;
    const problemInfo = describeMicError(error);
    els.calibrationError.innerHTML = `${escapeHtml(problemInfo.title)}. ${problemInfo.body}`;
    showCalibrationStep("error");
    return;
  } finally {
    calibration.pending = false;
    els.calibrationStart.disabled = false;
  }
  if (calibration.cancelled || !els.calibrationDialog.open) {
    session.cancel();
    return;
  }
  calibration.session = session;
}

function cancelCalibration() {
  if (calibration.pending) calibration.cancelled = true;
  const session = calibration.session;
  calibration.session = null;
  if (session) session.cancel();
}

async function finishCalibration(session) {
  if (!session || session !== calibration.session) return;
  calibration.session = null;
  const { samples, sampleRate } = session.stop();
  if (calibration.readings.length < 10) {
    els.calibrationError.textContent = "No steady voice was detected. Sing a clear “ahhh” sliding from low to high, close to the mic.";
    showCalibrationStep("error");
    return;
  }
  showCalibrationStep("working");
  try {
    const result = await api.calibrate(samplesToWav(samples, sampleRate));
    state.profile = {
      f0_low_hz: result.f0_low_hz,
      f0_high_hz: result.f0_high_hz,
      f0_median_hz: result.f0_median_hz,
      semitone_span: result.semitone_span,
    };
    writeStore(STORAGE_KEYS.profile, state.profile);
    emitHook("profile", state.profile);
    renderCalibrationChip();
    renderRangeReadout(state.profile);
    showCalibrationStep("result");
    if (state.scopeMode !== "live") renderScope();
  } catch (error) {
    els.calibrationError.textContent = `${error.message} Try the sweep again, a little louder.`;
    showCalibrationStep("error");
  }
}

function renderRangeReadout(profile) {
  const cell = (label, value) => `<div><dt>${label}</dt><dd>${Math.round(value)} <small>Hz</small></dd></div>`;
  els.rangeReadout.innerHTML = cell("low", profile.f0_low_hz) + cell("median", profile.f0_median_hz) + cell("high", profile.f0_high_hz);
  const span = Number.isFinite(profile.semitone_span) ? profile.semitone_span.toFixed(1) : "?";
  els.calibrationNote.textContent = `A ${span}-semitone span, saved in this browser. Chao 1 now sits near ${Math.round(profile.f0_low_hz)} Hz and Chao 5 near ${Math.round(profile.f0_high_hz)} Hz.`;
}

function closeCalibration() {
  cancelCalibration();
  if (els.calibrationDialog.open) els.calibrationDialog.close();
}

function resetCalibration() {
  state.profile = null;
  writeStore(STORAGE_KEYS.profile, null);
  emitHook("profile", null);
  renderCalibrationChip();
  els.calibrationCurrent.hidden = true;
  showCalibrationStep("intro");
  showToast("Calibration cleared. Scoring uses a default range until you sweep again.");
}

function isTypingTarget(target) {
  if (!(target instanceof Element)) return false;
  return Boolean(target.closest("input, textarea, select, [contenteditable=true]"));
}

function isActivationTarget(target) {
  if (!(target instanceof Element)) return false;
  return Boolean(target.closest("button, a[href], input, select, textarea, summary, [contenteditable]:not([contenteditable=false]), [role=button], [role=tab], [role=radio]"));
}

function anyDialogOpen() {
  return Boolean(document.querySelector("dialog[open]"));
}

function callModule(name, ...args) {
  const handler = globalThis[name];
  return typeof handler === "function" ? handler(...args) : undefined;
}

function onGlobalKeydown(event) {
  if (!practiceShown() || anyDialogOpen() || isTypingTarget(event.target) || callModule("shadowBusy")) return;
  if (event.code === "Space") {
    if (isActivationTarget(event.target)) return;
    event.preventDefault();
    if (!event.repeat) pressStart();
    return;
  }
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  const key = event.key.toLowerCase();
  if (key === "n") {
    playNative();
  } else if (key === "y") {
    playYours();
  } else if (key === "h") {
    callModule("humToggle");
  } else if (key === "b") {
    callModule("blindStart");
  } else if ((event.key === "ArrowRight" || event.key === "ArrowLeft") && !event.target.closest?.("[role=tablist], [role=grid], [role=radiogroup]")) {
    event.preventDefault();
    stepItem(event.key === "ArrowRight" ? 1 : -1);
  }
}

function onGlobalKeyup(event) {
  if (event.code !== "Space" || anyDialogOpen() || isTypingTarget(event.target)) return;
  if (isActivationTarget(event.target)) {
    pressEnd();
    return;
  }
  event.preventDefault();
  pressEnd();
}

function bindEvents() {
  els.record.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || els.record.disabled) return;
    event.preventDefault();
    els.record.setPointerCapture?.(event.pointerId);
    pressStart();
  });
  els.record.addEventListener("pointerup", pressEnd);
  els.record.addEventListener("pointercancel", pressEnd);
  els.record.addEventListener("click", (event) => {
    if (event.detail !== 0) return;
    if (take.session || take.pending) finishTake();
    else beginTake();
  });

  els.playNative.addEventListener("click", playNative);
  els.playYours.addEventListener("click", playYours);
  els.itemPrev.addEventListener("click", () => stepItem(-1));
  els.itemNext.addEventListener("click", () => stepItem(1));

  els.toggleNative.addEventListener("change", () => {
    state.prefs.showNative = els.toggleNative.checked;
    savePrefs();
    els.staff.dataset.native = state.prefs.showNative ? "on" : "off";
    els.legendNative.dataset.off = String(!state.prefs.showNative);
    updateScopeMessage();
  });

  els.voiceInputs.forEach((input) => {
    input.addEventListener("change", () => {
      if (!input.checked) return;
      state.prefs.voice = input.value;
      savePrefs();
      stopPlayback();
      if (state.custom && state.current === state.custom.item) {
        if (state.custom.hanzi) runSandboxPreview({ load: false }).then(updateTransport);
        return;
      }
      if (state.current) {
        loadReference(state.current);
        renderScope();
        updateTransport();
      }
    });
  });

  els.speedInputs.forEach((input) => {
    input.addEventListener("change", () => {
      if (!input.checked) return;
      state.prefs.speed = Number(input.value) || 1;
      savePrefs();
      if (playback.audio && playback.button === els.playNative) playback.audio.playbackRate = playbackSpeed();
    });
  });

  els.wordVariants.addEventListener("click", (event) => {
    if (event.target.closest("#variant-shuffle")) {
      cycleVariant(1);
      return;
    }
    const pill = event.target.closest("[data-variant-id]");
    const item = pill && state.byId.get(pill.dataset.variantId);
    if (item && item !== state.current) selectItem(item);
  });

  els.tabs.forEach((tab) => {
    tab.addEventListener("click", () => setTab(tab.dataset.tab));
    tab.addEventListener("keydown", onTabKeydown);
  });

  document.querySelector(".rail").addEventListener("click", (event) => {
    const button = event.target.closest("[data-item-id]");
    if (!button) return;
    const item = state.byId.get(button.dataset.itemId);
    if (item) selectItem(item, { reveal: true });
  });
  els.matrix.addEventListener("keydown", onMatrixKeydown);
  els.drillWeakest.addEventListener("click", drillWeakestPair);

  els.sandboxPinyin.addEventListener("input", () => {
    setSandboxAuto(false);
    scheduleSandboxPreview();
  });
  els.sandboxHanzi.addEventListener("input", () => {
    if (els.sandboxPinyin.dataset.auto === "true") {
      els.sandboxPinyin.value = "";
      setSandboxAuto(false);
    }
    scheduleSandboxPreview();
  });
  els.sandboxForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    window.clearTimeout(sandboxTimer);
    const custom = await runSandboxPreview({ load: true });
    if (!custom) {
      els.sandboxPinyin.focus();
      return;
    }
    revealStage();
    els.record.focus({ preventScroll: true });
  });
  document.querySelectorAll(".sandbox-examples .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      els.sandboxPinyin.value = chip.dataset.pinyin;
      setSandboxAuto(false);
      els.sandboxHanzi.value = chip.dataset.hanzi || "";
      window.clearTimeout(sandboxTimer);
      runSandboxPreview({ load: true });
    });
  });

  els.calibrationOpen.addEventListener("click", openCalibration);
  els.calibrationClose.addEventListener("click", closeCalibration);
  els.calibrationStart.addEventListener("click", startCalibration);
  els.calibrationReset.addEventListener("click", resetCalibration);
  els.calibrationDialog.addEventListener("close", cancelCalibration);
  els.calibrationDialog.addEventListener("click", (event) => {
    if (event.target === els.calibrationDialog) closeCalibration();
  });

  els.verdictBody.addEventListener("pointerover", (event) => {
    const card = event.target.closest(".syllable-card");
    if (card) setActiveSyllable(Number(card.dataset.index));
  });
  els.verdictBody.addEventListener("pointerleave", () => setActiveSyllable(null));
  els.verdictBody.addEventListener("focusin", (event) => {
    const card = event.target.closest(".syllable-card");
    if (card) setActiveSyllable(Number(card.dataset.index));
  });
  els.verdictBody.addEventListener("focusout", () => setActiveSyllable(null));
  els.staff.addEventListener("pointermove", (event) => setActiveSyllable(syllableAtPointer(event)));
  els.staff.addEventListener("pointerleave", () => setActiveSyllable(null));

  document.addEventListener("keydown", onGlobalKeydown);
  document.addEventListener("keyup", onGlobalKeyup);
  window.addEventListener("blur", () => {
    if (take.pressAt) pressEnd();
  });

  let resizeFrame = 0;
  new ResizeObserver(() => {
    window.cancelAnimationFrame(resizeFrame);
    resizeFrame = window.requestAnimationFrame(() => {
      if (state.scopeMode === "live") drawLiveRibbon();
      else renderScope();
    });
  }).observe(els.scopePlot);
}

function applyPrefsToControls() {
  els.voiceInputs.forEach((input) => {
    input.checked = input.value === state.prefs.voice;
  });
  els.toggleNative.checked = state.prefs.showNative;
  els.legendNative.dataset.off = String(!state.prefs.showNative);
  els.speedInputs.forEach((input) => {
    input.checked = Number(input.value) === playbackSpeed();
  });
}

function applySyncedState({ voiceChanged = false } = {}) {
  applyPrefsToControls();
  renderCalibrationChip();
  if (state.items.length) {
    refreshRailMastery();
    if (state.current && state.scopeMode !== "live") {
      renderWordVariants();
      if (voiceChanged) loadReference(state.current);
      renderScope();
      updateTransport();
    }
  }
  emitHook("server", state.server);
}

function ingestCurriculum(items, duels = [], packs = []) {
  state.items = items;
  state.byId = new Map(items.map((item) => [item.id, item]));
  state.lists = { pair: [], single: [], sandhi: [] };
  items.forEach((item) => {
    if (!state.lists[item.category]) state.lists[item.category] = [];
    state.lists[item.category].push(item);
  });
  state.lists.pair.sort((a, b) => (a.pair_key || "").localeCompare(b.pair_key || "") || (a.pair_rank ?? 0) - (b.pair_rank ?? 0));
  state.pairGroups = new Map();
  state.lists.pair.forEach((item) => {
    if (!item.pair_key) return;
    if (!state.pairGroups.has(item.pair_key)) state.pairGroups.set(item.pair_key, []);
    state.pairGroups.get(item.pair_key).push(item);
  });
  state.duels = Array.isArray(duels) ? duels.filter((duel) => state.byId.has(duel.item_a_id) && state.byId.has(duel.item_b_id)) : [];
  state.packs = Array.isArray(packs) ? packs.map((pack) => ({ ...pack, item_ids: (pack.item_ids || []).filter((id) => state.byId.has(id)) })) : [];
}

function renderBootError(error) {
  els.wordPlate.setAttribute("aria-busy", "false");
  els.wordHanzi.textContent = "声调";
  els.wordPinyin.innerHTML = "";
  els.wordGloss.textContent = "";
  els.wordTip.textContent = "";
  els.verdictEmpty.hidden = true;
  els.verdictBody.hidden = false;
  els.verdictBody.innerHTML = `<div class="verdict-error" role="alert"><svg class="icon" aria-hidden="true"><use href="#icon-alert"/></svg><div><p class="verdict-error-title">The drill list could not load</p><p class="verdict-error-body">${escapeHtml(error.message)}</p><p><button class="key key-small" type="button" id="boot-retry">try again</button></p></div></div>`;
  document.getElementById("boot-retry").addEventListener("click", loadCurriculum);
  setRecordUi("unavailable");
}

async function loadCurriculum() {
  let data;
  try {
    data = await api.curriculum();
  } catch (error) {
    renderBootError(error);
    return;
  }
  const items = Array.isArray(data?.items) ? data.items : [];
  if (!items.length) {
    renderBootError(new ApiError("The server returned an empty curriculum.", 200));
    return;
  }
  ingestCurriculum(items, data.duels, data.packs);
  els.verdictBody.innerHTML = "";
  setTab(state.prefs.tab);
  const initial = state.byId.get(state.prefs.itemId) || state.byId.get(DEFAULT_ITEM_ID) || state.lists.pair[0] || items[0];
  state.current = initial;
  renderRail();
  selectItem(initial);
  emitHook("curriculum", { items: state.items, duels: state.duels, packs: state.packs });
}

function boot() {
  cacheElements();
  applyPrefsToControls();
  bindEvents();
  MODULE_INITS.forEach((name) => callModule(name));
  renderCalibrationChip();
  const problem = micSupportProblem();
  if (problem) showMicBanner(problem);
  setRecordUi(problem ? "unavailable" : "idle");
  renderScopeSkeleton();
  loadCurriculum();
}

function renderScopeSkeleton() {
  state.scopeMode = "live";
  renderScope();
  state.scopeMode = "preview";
}

boot();
