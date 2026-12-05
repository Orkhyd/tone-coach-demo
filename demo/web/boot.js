(function () {
  "use strict";

  const BANNER_TEXT = "Demo · runs entirely in your browser · data stays on this device";
  const BANNER_STYLE = [
    "display:flex",
    "align-items:center",
    "justify-content:center",
    "gap:12px",
    "box-sizing:border-box",
    "min-height:32px",
    "padding:4px 12px",
    "background:#111827",
    "color:#f9fafb",
    "font:12px/1.4 system-ui,sans-serif",
    "text-align:center",
  ].join(";");
  const BUTTON_STYLE = [
    "background:transparent",
    "color:inherit",
    "border:1px solid currentColor",
    "border-radius:4px",
    "padding:2px 10px",
    "font:inherit",
    "cursor:pointer",
  ].join(";");
  const STORAGE_PREFIX = "tonestudio.";
  const NOT_IN_DEMO = "Not in the demo.";
  const LOCAL_ONLY = "Progress stays in this browser in the demo.";

  const BASE = new URL("./", document.currentScript.src).href;
  const nativeFetch = window.fetch.bind(window);
  const referenceCache = new Map();
  const pending = new Map();
  let nextId = 1;
  let worker = null;
  let voicesPromise = null;
  let readyResolve = () => undefined;
  let readyReject = () => undefined;
  let statusNode = null;

  const demo = {
    ready: new Promise((resolve, reject) => {
      readyResolve = resolve;
      readyReject = reject;
    }),
    timings: { coldStartMs: null, lastAnalyzeMs: null, lastComputeMs: null },
    last: null,
    status: "loading",
  };
  demo.ready.catch(() => undefined);
  window.toneDemo = demo;

  function jsonResponse(status, body) {
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }

  function setStatus(state, detail) {
    demo.status = state;
    if (!statusNode) return;
    statusNode.dataset.state = state;
    statusNode.textContent =
      state === "ready" ? "tone engine ready" : state === "error" ? "tone engine unavailable" : "tone engine loading…";
    if (detail) statusNode.title = detail;
  }

  function clearDemoStorage() {
    try {
      const keys = [];
      for (let index = 0; index < window.localStorage.length; index += 1) keys.push(window.localStorage.key(index));
      keys.filter((key) => key && key.startsWith(STORAGE_PREFIX)).forEach((key) => window.localStorage.removeItem(key));
    } catch {
      return;
    }
  }

  function mountBanner() {
    const root = document.createElement("div");
    root.setAttribute("data-demo-banner", "");
    root.setAttribute("role", "region");
    root.setAttribute("aria-label", "Demo notice");
    root.setAttribute("style", BANNER_STYLE);
    const text = document.createElement("span");
    text.textContent = BANNER_TEXT;
    const button = document.createElement("button");
    button.setAttribute("type", "button");
    button.setAttribute("data-demo-reset", "");
    button.setAttribute("style", BUTTON_STYLE);
    button.textContent = "Reset";
    button.addEventListener("click", () => {
      clearDemoStorage();
      window.location.reload();
    });
    root.append(text, button);
    document.body.prepend(root);
    statusNode = document.createElement("div");
    statusNode.className = "demo-status";
    statusNode.setAttribute("data-demo-status", "");
    statusNode.setAttribute("role", "status");
    document.body.append(statusNode);
    setStatus(demo.status);
  }

  function startWorker() {
    try {
      worker = new Worker(`${BASE}engine-worker.js`, { type: "module" });
    } catch (error) {
      setStatus("error", String(error));
      readyReject(error);
      return;
    }
    worker.addEventListener("message", (event) => {
      const message = event.data || {};
      if (message.type === "status") {
        if (message.state === "ready") {
          demo.timings.coldStartMs = message.coldStartMs;
          setStatus("ready");
          readyResolve(demo);
        } else if (message.state === "error") {
          setStatus("error", message.detail);
          readyReject(new Error(message.detail));
        }
        return;
      }
      const waiter = pending.get(message.id);
      if (!waiter) return;
      pending.delete(message.id);
      waiter(message);
    });
    worker.addEventListener("error", (event) => {
      setStatus("error", event.message);
      readyReject(new Error(event.message || "worker failed"));
      pending.forEach((waiter, id) => waiter({ id, status: 503, body: { detail: "The tone engine could not start in this browser. Reload the page, or use a current Chrome, Edge, Firefox or Safari." } }));
      pending.clear();
    });
    worker.postMessage({ kind: "warm" });
  }

  function callWorker(kind, wav, fields) {
    return new Promise((resolve) => {
      const id = nextId;
      nextId += 1;
      pending.set(id, resolve);
      if (!worker) {
        pending.delete(id);
        resolve({ status: 503, body: { detail: "The tone engine could not start in this browser. Reload the page, or use a current Chrome, Edge, Firefox or Safari." } });
        return;
      }
      worker.postMessage({ id, kind, wav, fields }, wav ? [wav] : []);
    });
  }

  async function readJson(url) {
    const response = await nativeFetch(url);
    if (!response.ok) return null;
    return response.json();
  }

  function loadVoices() {
    if (!voicesPromise) voicesPromise = readJson(`${BASE}voices/voices.json`).then((voices) => voices || {});
    return voicesPromise;
  }

  async function resolveVoice(voice) {
    const voices = await loadVoices();
    if (voice && Object.prototype.hasOwnProperty.call(voices, voice)) return voice;
    if (Object.prototype.hasOwnProperty.call(voices, "female")) return "female";
    return Object.keys(voices)[0] || "female";
  }

  async function referenceFor(itemId, voiceName) {
    const voice = await resolveVoice(voiceName);
    const key = `${voice}/${itemId}`;
    if (!referenceCache.has(key)) {
      referenceCache.set(key, readJson(`${BASE}voices/${encodeURIComponent(voice)}/${encodeURIComponent(itemId)}.json`));
    }
    const data = await referenceCache.get(key);
    return data ? { voice, data } : null;
  }

  async function handleReference(itemId, voiceName) {
    const found = await referenceFor(itemId, voiceName);
    if (!found) return jsonResponse(404, { detail: `Unknown drill item '${itemId}'.` });
    const { voice, data } = found;
    return jsonResponse(200, {
      item_id: itemId,
      voice,
      audio_url: `${BASE}voices/${encodeURIComponent(voice)}/${encodeURIComponent(itemId)}.mp3`,
      contour_points: data.contour_points,
      syllables: data.syllables,
      syllable_spans_norm: data.syllable_spans_norm,
      overall_score: data.overall_score,
    });
  }

  async function readForm(input, init) {
    if (init && init.body instanceof FormData) return init.body;
    if (input instanceof Request) return input.formData();
    return new FormData();
  }

  async function runWorker(kind, form, fields) {
    const audio = form.get("audio");
    if (!(audio instanceof Blob) || audio.size === 0) {
      return { status: 422, body: { detail: "The uploaded recording is empty." } };
    }
    const wav = await audio.arrayBuffer();
    return callWorker(kind, wav, fields);
  }

  function numberField(form, name) {
    const value = form.get(name);
    return value === null || value === "" ? null : String(value);
  }

  async function handleAnalyze(input, init) {
    const started = performance.now();
    const form = await readForm(input, init);
    const itemId = form.get("item_id");
    if (!itemId) {
      const custom = String(form.get("custom_pinyin") || "").trim() || String(form.get("custom_hanzi") || "").trim();
      return custom
        ? jsonResponse(404, { detail: NOT_IN_DEMO })
        : jsonResponse(422, { detail: "Provide item_id, custom_pinyin or custom_hanzi." });
    }
    const fields = {
      item_id: String(itemId),
      f0_low_hz: numberField(form, "f0_low_hz"),
      f0_high_hz: numberField(form, "f0_high_hz"),
      f0_median_hz: numberField(form, "f0_median_hz"),
    };
    const reply = await runWorker("analyze", form, fields);
    if (reply.status === 200) {
      const found = await referenceFor(String(itemId), String(form.get("voice") || "female"));
      reply.body.reference_contour_points = found ? found.data.contour_points : null;
      demo.last = reply.body;
      demo.timings.lastComputeMs = reply.computeMs ?? null;
      demo.timings.lastAnalyzeMs = Math.round(performance.now() - started);
    }
    return jsonResponse(reply.status, reply.body);
  }

  async function handleCalibrate(input, init) {
    const form = await readForm(input, init);
    const reply = await runWorker("calibrate", form, {});
    return jsonResponse(reply.status, reply.body);
  }

  async function route(url, method, input, init) {
    const path = url.pathname;
    if (method === "GET" && path === "/api/health") return jsonResponse(200, { status: "ok" });
    if (method === "GET" && path === "/api/curriculum") {
      const data = await readJson(`${BASE}curriculum.json`);
      return data ? jsonResponse(200, data) : jsonResponse(503, { detail: "The drill list could not load." });
    }
    const reference = path.match(/^\/api\/reference\/([^/]+)$/);
    if (method === "GET" && reference) {
      return handleReference(decodeURIComponent(reference[1]), url.searchParams.get("voice") || "female");
    }
    if (method === "POST" && path === "/api/analyze") return handleAnalyze(input, init);
    if (method === "POST" && path === "/api/calibrate") return handleCalibrate(input, init);
    if (path === "/api/progress" || path === "/api/sprint" || path === "/api/state" || path.startsWith("/api/state/")) {
      return jsonResponse(503, { detail: LOCAL_ONLY });
    }
    return jsonResponse(404, { detail: NOT_IN_DEMO });
  }

  window.fetch = function (input, init) {
    let url;
    try {
      url = new URL(input instanceof Request ? input.url : String(input), window.location.href);
    } catch {
      return nativeFetch(input, init);
    }
    if (url.origin !== window.location.origin || !url.pathname.startsWith("/api/")) return nativeFetch(input, init);
    const method = String((init && init.method) || (input instanceof Request && input.method) || "GET").toUpperCase();
    return route(url, method, input, init);
  };

  startWorker();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mountBanner, { once: true });
  else mountBanner();
})();
