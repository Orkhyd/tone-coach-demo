import { loadPyodide } from "./pyodide/pyodide.mjs";

const BASE = new URL("./", import.meta.url).href;
const PYODIDE_DIR = `${BASE}pyodide/`;
const PYPINYIN_WHEEL = "pypinyin-0.55.0-py2.py3-none-any.whl";
const startedAt = performance.now();

let engine = null;
let booting = null;

function post(message) {
  self.postMessage(message);
}

async function fetchBuffer(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Could not load ${url} (${response.status}).`);
  return response.arrayBuffer();
}

async function boot() {
  post({ type: "status", state: "loading" });
  const [pyodide, engineZip, pypinyinWheel] = await Promise.all([
    loadPyodide({ indexURL: PYODIDE_DIR, packageBaseUrl: PYODIDE_DIR }),
    fetchBuffer(`${BASE}engine.zip`),
    fetchBuffer(`${PYODIDE_DIR}${PYPINYIN_WHEEL}`),
  ]);
  await pyodide.loadPackage(["numpy", "scipy"]);
  pyodide.unpackArchive(pypinyinWheel, "wheel");
  pyodide.unpackArchive(engineZip, "zip", { extractDir: "/app" });
  pyodide.runPython("import sys\nsys.path.insert(0, '/app')\nimport demo_engine\ndemo_engine.install_praat_shim()");
  const handle = pyodide.globals.get("demo_engine").handle;
  const run = (kind, raw, fields) => JSON.parse(handle(kind, raw, JSON.stringify(fields || {})));
  const warm = run("warm", new Uint8Array(0), {});
  if (warm.status !== 200) throw new Error("The tone engine did not pass its self-test.");
  engine = { run };
  post({ type: "status", state: "ready", coldStartMs: Math.round(performance.now() - startedAt) });
}

function ensureBooted() {
  if (!booting) {
    booting = boot().catch((error) => {
      post({ type: "status", state: "error", detail: String(error && error.message ? error.message : error) });
      throw error;
    });
  }
  return booting;
}

async function handleRequest({ id, kind, wav, fields }) {
  try {
    await ensureBooted();
  } catch {
    post({ type: "reply", id, status: 503, body: { detail: "The tone engine could not start in this browser. Reload the page, or use a current Chrome, Edge, Firefox or Safari." } });
    return;
  }
  const t0 = performance.now();
  try {
    const raw = wav ? new Uint8Array(wav) : new Uint8Array(0);
    const reply = engine.run(kind, raw, fields);
    post({ type: "reply", id, status: reply.status, body: reply.body, computeMs: Math.round(performance.now() - t0) });
  } catch (error) {
    post({ type: "reply", id, status: 500, body: { detail: "The tone engine failed on this recording. Try recording again." }, computeMs: Math.round(performance.now() - t0), error: String(error) });
  }
}

self.addEventListener("message", (event) => {
  const message = event.data || {};
  if (message.kind === "warm") {
    ensureBooted().catch(() => undefined);
    return;
  }
  handleRequest(message);
});

ensureBooted().catch(() => undefined);
