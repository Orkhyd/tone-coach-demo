"use strict";

const syncKeys = {
  profile: "tonestudio.profile",
  mastery: "tonestudio.mastery",
  prefs: "tonestudio.prefs",
  imported: "tonestudio.imported",
  localStats: "tonestudio.localStats",
  savedCustom: "tonestudio.savedCustom",
};

const syncRuntime = {
  refreshTimer: 0,
  prefsTimer: 0,
  lastPrefs: "",
  mutations: 0,
  warned: false,
  refreshing: 0,
};

function syncInit() {
  syncRuntime.lastPrefs = syncPrefsSignature();
  onHook("analysis", syncOnAnalysis);
  onHook("profile", syncOnProfile);
  onHook("prefs", syncOnPrefs);
  onHook("curriculum", syncOnCurriculum);
  onHook("server", syncRenderSaved);
  onHook("select", syncUpdatePin);
  els.sandboxPinyin.addEventListener("input", syncUpdatePin);
  els.sandboxHanzi.addEventListener("input", syncUpdatePin);
  document.querySelectorAll(".sandbox-examples .chip").forEach((chip) => chip.addEventListener("click", syncUpdatePin));
  els.sandboxPin.addEventListener("click", syncPinCurrent);
  els.savedCustomList.addEventListener("click", syncOnSavedClick);
  syncUpdatePin();
  syncRenderSaved();
  syncBoot();
}

function syncRequest(method, url, body) {
  const options = { method };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  return requestJson(url, options);
}

function syncWarnOnce() {
  if (syncRuntime.warned) return;
  syncRuntime.warned = true;
  showToast("Tower did not answer. Changes stay on this device for now.");
}

function syncPrefsPayload() {
  return { voice: state.prefs.voice, showNative: state.prefs.showNative, speed: state.prefs.speed };
}

function syncPrefsSignature() {
  return JSON.stringify(syncPrefsPayload());
}

function syncDayKey(date = new Date()) {
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function syncReadMirror() {
  const stored = readStore(syncKeys.localStats, null);
  const mirror = stored && typeof stored === "object" ? stored : {};
  return {
    matrix: mirror.matrix && typeof mirror.matrix === "object" ? mirror.matrix : {},
    totals: mirror.totals && typeof mirror.totals === "object" ? mirror.totals : {},
    days: mirror.days && typeof mirror.days === "object" ? mirror.days : {},
    totalTakes: Number(mirror.totalTakes) || 0,
  };
}

function syncValidTone(value) {
  const tone = Number(value);
  return Number.isInteger(tone) && tone >= 1 && tone <= 4 ? tone : null;
}

function syncRecordLocal(result) {
  const mirror = syncReadMirror();
  const syllables = Array.isArray(result?.syllables) ? result.syllables : [];
  syllables.forEach((syllable) => {
    const expected = syncValidTone(syllable.expected_tone);
    const detected = syncValidTone(syllable.detected_tone);
    if (!expected || !detected) return;
    const key = `${expected}->${detected}`;
    mirror.matrix[key] = (mirror.matrix[key] || 0) + 1;
    mirror.totals[expected] = (mirror.totals[expected] || 0) + 1;
  });
  const today = syncDayKey();
  mirror.days[today] = (mirror.days[today] || 0) + 1;
  mirror.totalTakes += 1;
  const keep = Object.keys(mirror.days).sort().slice(-400);
  mirror.days = Object.fromEntries(keep.map((day) => [day, mirror.days[day]]));
  writeStore(syncKeys.localStats, mirror);
}

function syncLocalStreak(days) {
  const cursor = new Date();
  const today = syncDayKey(cursor);
  if (!days[today]) cursor.setDate(cursor.getDate() - 1);
  let current = 0;
  while (days[syncDayKey(cursor)]) {
    current += 1;
    cursor.setDate(cursor.getDate() - 1);
  }
  return current;
}

function syncLocalPairMastery() {
  const result = {};
  state.pairGroups.forEach((group, key) => {
    const entries = group.map((item) => masteryEntry(item.id)).filter(Boolean);
    const attempts = entries.reduce((total, entry) => total + (entry.attempts || 0), 0);
    const ema = entries.length ? entries.reduce((total, entry) => total + entry.ema, 0) / entries.length : null;
    result[key] = { ema, attempts, tried_words: entries.length, total_words: group.length };
  });
  return result;
}

function syncItemTones(item) {
  if (Array.isArray(item.spoken_tones) && item.spoken_tones.length) return item.spoken_tones.map(Number);
  return (item.syllables || []).map((syllable) => Number(syllable.spoken_tone));
}

function syncItemRank(item) {
  const entry = masteryEntry(item.id);
  if (!entry) return 100;
  return entry.ema < 80 ? entry.ema : 200 + entry.ema;
}

function syncLocalInsight(mirror) {
  let top = null;
  Object.entries(mirror.matrix).forEach(([key, count]) => {
    const [expected, detected] = key.split("->").map(Number);
    if (!expected || !detected || expected === detected || count < 2) return;
    if (!top || count > top.count) top = { expected, detected, count };
  });
  if (!top) return null;
  const total = mirror.totals[top.expected] || top.count;
  const suggested = state.items
    .filter((item) => syncItemTones(item).includes(top.expected))
    .sort((a, b) => syncItemRank(a) - syncItemRank(b))
    .slice(0, 5)
    .map((item) => item.id);
  return {
    expected_tone: top.expected,
    detected_tone: top.detected,
    position: null,
    count: top.count,
    rate: Math.round((top.count / total) * 100) / 100,
    message: `You say T${top.expected} as T${top.detected} in ${top.count} of ${total} takes.`,
    suggested_item_ids: suggested,
  };
}

function syncLocalStats() {
  const mirror = syncReadMirror();
  const insight = syncLocalInsight(mirror);
  const today = syncDayKey();
  return {
    pairMastery: syncLocalPairMastery(),
    confusion: {
      matrix: mirror.matrix,
      totals_by_expected: mirror.totals,
      insights: insight ? [insight] : [],
    },
    streak: {
      current_days: syncLocalStreak(mirror.days),
      today_takes: mirror.days[today] || 0,
      total_takes: mirror.totalTakes,
    },
  };
}

function syncStoredSaved() {
  const stored = readStore(syncKeys.savedCustom, []);
  return Array.isArray(stored) ? stored.filter((row) => row && row.pinyin) : [];
}

function syncGoOffline(savedCustom) {
  state.server = {
    online: false,
    synced: true,
    ...syncLocalStats(),
    reviews: null,
    savedCustom: savedCustom ?? state.server.savedCustom ?? syncStoredSaved(),
  };
}

function syncApplyOnline(data, { full, savedCustom }) {
  let voiceChanged = false;
  if (full) {
    const previousVoice = state.prefs.voice;
    state.profile = data.profile ?? state.profile;
    writeStore(syncKeys.profile, state.profile);
    const prefs = data.prefs || {};
    if (prefs.voice === "female" || prefs.voice === "male") state.prefs.voice = prefs.voice;
    if (typeof prefs.showNative === "boolean") state.prefs.showNative = prefs.showNative;
    if (Number.isFinite(Number(prefs.speed)) && Number(prefs.speed) > 0) state.prefs.speed = Number(prefs.speed);
    writeStore(syncKeys.prefs, state.prefs);
    syncRuntime.lastPrefs = syncPrefsSignature();
    voiceChanged = previousVoice !== state.prefs.voice;
  }
  state.mastery = { ...state.mastery, ...(data.mastery || {}) };
  writeStore(syncKeys.mastery, state.mastery);
  const local = syncLocalStats();
  const list = savedCustom ?? (Array.isArray(data.saved_custom) ? data.saved_custom : []);
  state.server = {
    online: true,
    synced: true,
    pairMastery: data.pair_mastery && typeof data.pair_mastery === "object" ? data.pair_mastery : local.pairMastery,
    confusion: data.confusion || local.confusion,
    streak: data.streak || local.streak,
    reviews: data.reviews && typeof data.reviews === "object" ? data.reviews : null,
    savedCustom: list,
  };
  writeStore(syncKeys.savedCustom, list);
  return voiceChanged;
}

function syncHasLocalData() {
  const hasMastery = Object.keys(state.mastery || {}).length > 0;
  return Boolean(state.profile) || hasMastery;
}

function syncServerIsEmpty(data) {
  return !data.profile && Object.keys(data.mastery || {}).length === 0;
}

async function syncFlushLocalSaved(serverList) {
  const pending = syncStoredSaved().filter((row) => String(row.id).startsWith("local-"));
  let list = serverList.slice();
  for (const row of pending) {
    if (list.some((entry) => syncSavedKey(entry) === syncSavedKey(row))) continue;
    try {
      const response = await syncRequest("POST", "/api/state/saved-custom", { pinyin: row.pinyin, hanzi: row.hanzi || "" });
      if (response && Array.isArray(response.saved_custom)) {
        list = response.saved_custom.slice();
      } else if (response && response.pinyin) {
        list = [response, ...list];
      }
    } catch {
      list = [row, ...list];
    }
  }
  return list;
}

async function syncBoot() {
  try {
    let data = await syncRequest("GET", "/api/state");
    if (syncServerIsEmpty(data) && syncHasLocalData() && !readStore(syncKeys.imported, false)) {
      try {
        data = await syncRequest("POST", "/api/state/import", {
          profile: state.profile,
          mastery: state.mastery,
          prefs: syncPrefsPayload(),
        });
        writeStore(syncKeys.imported, true);
      } catch {
        data = data || {};
      }
    }
    const savedCustom = await syncFlushLocalSaved(Array.isArray(data.saved_custom) ? data.saved_custom : []);
    const voiceChanged = syncApplyOnline(data, { full: true, savedCustom });
    applySyncedState({ voiceChanged });
  } catch {
    syncGoOffline(syncStoredSaved());
    applySyncedState();
  }
}

async function syncRefresh() {
  const ticket = ++syncRuntime.refreshing;
  const mutations = syncRuntime.mutations;
  try {
    const data = await syncRequest("GET", "/api/state");
    if (ticket !== syncRuntime.refreshing) return true;
    const savedCustom = mutations === syncRuntime.mutations ? undefined : state.server.savedCustom;
    syncApplyOnline(data, { full: false, savedCustom });
    applySyncedState();
    return true;
  } catch {
    if (ticket !== syncRuntime.refreshing) return false;
    syncGoOffline(state.server.savedCustom);
    applySyncedState();
    return false;
  }
}

function syncOnAnalysis({ result, custom }) {
  if (custom || !result) return;
  syncRecordLocal(result);
  window.clearTimeout(syncRuntime.refreshTimer);
  if (state.server.online) {
    syncRuntime.refreshTimer = window.setTimeout(syncRefresh, 700);
    return;
  }
  if (state.server.synced) {
    syncGoOffline(state.server.savedCustom);
    applySyncedState();
  }
}

function syncOnCurriculum() {
  if (!state.server.synced) return;
  if (!state.server.online) syncGoOffline(state.server.savedCustom);
  applySyncedState();
}

async function syncOnProfile(profile) {
  if (!state.server.online) return;
  try {
    if (profile) await syncRequest("PUT", "/api/state/profile", profile);
    else await syncRequest("DELETE", "/api/state/profile");
  } catch {
    syncWarnOnce();
  }
}

function syncOnPrefs() {
  window.clearTimeout(syncRuntime.prefsTimer);
  syncRuntime.prefsTimer = window.setTimeout(syncPushPrefs, 500);
}

async function syncPushPrefs() {
  const signature = syncPrefsSignature();
  if (signature === syncRuntime.lastPrefs || !state.server.online) return;
  try {
    await syncRequest("PUT", "/api/state/prefs", syncPrefsPayload());
    syncRuntime.lastPrefs = signature;
  } catch {
    syncWarnOnce();
  }
}

function syncValidItem(id) {
  return typeof id === "string" && state.byId.has(id);
}

function syncValidateSteps(steps) {
  const modes = ["listen_echo", "speak", "duel"];
  return steps.filter((step) => {
    if (!step || !modes.includes(step.mode) || !syncValidItem(step.item_id)) return false;
    if (step.mode !== "duel") return true;
    return state.duels.some((duel) => duel.id === step.duel_id);
  });
}

function syncReindex(steps) {
  return steps.map((step, index) => ({ ...step, index }));
}

async function syncFetchSprint(length = 10) {
  const wanted = Math.max(1, Math.min(30, Math.round(Number(length)) || 10));
  const remote = state.server.online ? await syncRequest("GET", `/api/sprint?length=${wanted}`).catch(() => null) : null;
  const steps = syncValidateSteps(Array.isArray(remote?.steps) ? remote.steps : []);
  if (steps.length) return { steps: syncReindex(steps) };
  return { steps: syncReindex(syncBuildSprint(wanted)) };
}

function syncSpreadByPair(items) {
  const groups = new Map();
  items.forEach((item) => {
    const key = item.pair_key || item.id;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  });
  const queues = Array.from(groups.values());
  const out = [];
  while (queues.some((queue) => queue.length)) {
    queues.forEach((queue) => {
      if (queue.length) out.push(queue.shift());
    });
  }
  return out;
}

function syncTake(pool, count, used) {
  const picked = [];
  for (const item of pool) {
    if (picked.length >= count) break;
    if (used.has(item.id)) continue;
    used.add(item.id);
    picked.push(item);
  }
  return picked;
}

function syncRankDuel(duel) {
  const scores = [duel.item_a_id, duel.item_b_id].map((id) => {
    const entry = masteryEntry(id);
    return entry ? entry.ema : 60;
  });
  return Math.min(...scores);
}

function syncInterleave(queues) {
  const initial = Object.fromEntries(Object.entries(queues).map(([mode, list]) => [mode, list.length]));
  const out = [];
  let last = null;
  for (;;) {
    const open = Object.keys(queues).filter((mode) => queues[mode].length);
    if (!open.length) break;
    const options = open.filter((mode) => mode !== last);
    const choices = options.length ? options : open;
    choices.sort((a, b) => queues[b].length / initial[b] - queues[a].length / initial[a]);
    last = choices[0];
    out.push(queues[last].shift());
  }
  return out;
}

function syncBuildSprint(length) {
  const items = state.items.filter((item) => item && item.id);
  if (!items.length) return [];
  const pairs = state.lists.pair.length ? state.lists.pair : items;
  const insight = syncLocalStats().confusion.insights[0] || null;
  const used = new Set();
  const duelCount = state.duels.length ? Math.min(2, state.duels.length, Math.floor(length / 4)) : 0;
  const listenTarget = Math.round((length - duelCount) * 0.35);
  const speakTarget = length - duelCount - listenTarget;
  const speakPool = syncSpreadByPair(pairs.slice().sort((a, b) => syncItemRank(a) - syncItemRank(b)));
  const speak = syncTake(speakPool, speakTarget, used);
  const listenPool = (insight ? items.filter((item) => syncItemTones(item).includes(insight.expected_tone)) : items)
    .slice()
    .sort((a, b) => syncItemRank(a) - syncItemRank(b));
  const listen = syncTake(listenPool, listenTarget, used);
  const duels = state.duels.slice().sort((a, b) => syncRankDuel(a) - syncRankDuel(b)).slice(0, duelCount);
  const shortfall = length - speak.length - listen.length - duels.length;
  if (shortfall > 0) {
    speak.push(...syncTake(speakPool, shortfall, used));
    const rest = length - speak.length - listen.length - duels.length;
    if (rest > 0) speak.push(...syncTake(items, rest, used));
  }
  const speakReason = (item) => (masteryEntry(item.id) ? "weakest pair" : "untried pair");
  const listenReason = insight ? `T${insight.expected_tone}→T${insight.detected_tone} blind spot` : "ear check";
  return syncInterleave({
    speak: speak.map((item) => ({ mode: "speak", item_id: item.id, reason: speakReason(item) })),
    listen_echo: listen.map((item) => ({ mode: "listen_echo", item_id: item.id, reason: listenReason })),
    duel: duels.map((duel) => ({
      mode: "duel",
      item_id: duel.item_a_id,
      item_b_id: duel.item_b_id,
      duel_id: duel.id,
      reason: "contrast duel",
    })),
  });
}

function syncNormalizePinyin(text) {
  return String(text || "").trim().toLowerCase().split(/\s+/).filter(Boolean).join(" ");
}

function syncNormalizeHanzi(text) {
  return String(text || "").replace(/\s/g, "");
}

function syncSavedKey(row) {
  return `${syncNormalizePinyin(row.pinyin)}|${syncNormalizeHanzi(row.hanzi)}`;
}

function syncPinyinValid(text) {
  const tokens = String(text || "").trim().split(/\s+/).filter(Boolean);
  return tokens.length > 0 && tokens.every((token) => /^[a-züv]+[1-5]?$/i.test(token));
}

function syncUpdatePin() {
  els.sandboxPin.disabled = !syncPinyinValid(els.sandboxPinyin.value);
}

async function syncPinCurrent() {
  if (!syncPinyinValid(els.sandboxPinyin.value)) return;
  const pinyin = syncNormalizePinyin(els.sandboxPinyin.value);
  const hanzi = syncNormalizeHanzi(els.sandboxHanzi.value);
  const list = state.server.savedCustom || [];
  if (list.some((row) => syncSavedKey(row) === syncSavedKey({ pinyin, hanzi }))) {
    showToast("Already pinned.");
    return;
  }
  let row = null;
  let serverList = null;
  if (state.server.online) {
    try {
      const response = await syncRequest("POST", "/api/state/saved-custom", { pinyin, hanzi });
      if (response && Array.isArray(response.saved_custom)) {
        serverList = response.saved_custom;
      } else if (response && response.pinyin) {
        row = response;
      }
    } catch (error) {
      if (error.status && error.status >= 400 && error.status < 500 && error.status !== 404) {
        showToast(error.message);
        return;
      }
    }
  }
  if (serverList) {
    syncSetSaved(serverList);
  } else {
    if (!row) row = { id: `local-${Date.now()}`, pinyin, hanzi, created_at: new Date().toISOString() };
    syncSetSaved([row, ...(state.server.savedCustom || []).filter((entry) => String(entry.id) !== String(row.id))]);
  }
  showToast(`Pinned ${hanzi || pinyin}.`);
}

function syncSetSaved(list) {
  syncRuntime.mutations += 1;
  state.server = { ...state.server, savedCustom: list };
  writeStore(syncKeys.savedCustom, list);
  emitHook("server", state.server);
}

async function syncRemoveSaved(id) {
  const list = state.server.savedCustom || [];
  const local = String(id).startsWith("local-");
  if (state.server.online && !local) {
    try {
      const response = await syncRequest("DELETE", `/api/state/saved-custom/${encodeURIComponent(id)}`);
      if (response && Array.isArray(response.saved_custom)) {
        syncSetSaved(response.saved_custom);
        return;
      }
    } catch {
      showToast("Could not remove it from Tower. Try again.");
      return;
    }
  }
  syncSetSaved(list.filter((row) => String(row.id) !== String(id)));
}

function syncOnSavedClick(event) {
  const remove = event.target.closest("[data-saved-remove]");
  if (remove) {
    syncRemoveSaved(remove.dataset.savedRemove);
    return;
  }
  const load = event.target.closest("[data-saved-id]");
  if (!load) return;
  const row = (state.server.savedCustom || []).find((entry) => String(entry.id) === String(load.dataset.savedId));
  if (!row) return;
  els.sandboxPinyin.value = row.pinyin;
  els.sandboxHanzi.value = row.hanzi || "";
  syncUpdatePin();
  runSandboxPreview({ load: true });
}

function syncPinnedLegend(row) {
  const date = new Date(row.created_at);
  if (Number.isNaN(date.getTime())) return "pinned";
  return `pinned ${date.toLocaleDateString(undefined, { day: "numeric", month: "short" }).toLowerCase()}`;
}

function syncRowMarkup(row) {
  const hanzi = syncNormalizeHanzi(row.hanzi);
  const tones = (String(row.pinyin).match(/[1-5]/g) || []).map((digit, index) => `<span class="block" data-tone="${digit}">${Array.from(hanzi)[index] ? `<span class="block-han" lang="zh-Hans">${escapeHtml(Array.from(hanzi)[index])}</span>` : toneShape(Number(digit))}</span>`).join("");
  const label = hanzi || row.pinyin;
  const id = escapeHtml(row.id);
  return `<li><div class="saved-row"><button class="drill-row" type="button" data-saved-id="${id}"><span class="blocks drill-row-han">${tones}</span><span class="drill-row-text"><span class="drill-row-pinyin">${escapeHtml(row.pinyin)}</span><span class="drill-row-gloss">${escapeHtml(syncPinnedLegend(row))}</span></span></button><button class="key key-icon key-ghost" type="button" data-saved-remove="${id}" aria-label="Remove ${escapeHtml(label)} from pinned phrases"><svg class="icon" aria-hidden="true"><use href="#icon-trash"/></svg></button></div></li>`;
}

function syncRenderSaved() {
  const list = state.server.savedCustom || [];
  if (!list.length) {
    els.savedCustomList.innerHTML = `<li><p class="panel-hint">Pin phrases you keep coming back to. They sync to Tower.</p></li>`;
    return;
  }
  els.savedCustomList.innerHTML = list.map(syncRowMarkup).join("");
}
