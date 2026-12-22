"use strict";

const todayConfig = {
  storeKey: "tonestudio.lastTake",
  secondsPerTake: 30,
  firstTones: [1, 2, 3, 4],
  secondTones: [1, 2, 3, 4, 5],
  modes: { speak: ["mic", "Speak"], listen_echo: ["ear", "Listen"], duel: ["duel", "Duels"] },
  staffHeight: 190,
};

const todayState = { plan: null, loading: false, stale: true, token: 0, lastTake: null, section: 1 };
const todayEls = {};

function todayReady() {
  return state.items.length > 0 && Boolean(state.server && state.server.synced);
}

function todaySprintRunning() {
  return typeof sprintActive === "function" && sprintActive() && sprintState.phase !== "summary";
}

function todayEntryStep(steps) {
  return steps.find((step) => step.mode === "speak") || steps.find((step) => step.mode === "duel") || null;
}

function todayTakes(steps) {
  return steps.reduce((total, step) => total + (step.mode === "duel" ? 2 : 1), 0);
}

function todayComposition(steps) {
  const counts = steps.reduce((tally, step) => ({ ...tally, [step.mode]: (tally[step.mode] || 0) + 1 }), {});
  return Object.entries(todayConfig.modes)
    .filter(([mode]) => counts[mode])
    .map(([mode, [icon, label]]) => `<span><svg class="icon" aria-hidden="true"><use href="#icon-${icon}"/></svg>${label} <b class="mono">${counts[mode]}</b></span>`)
    .join("");
}

function todayToneMarkup(item) {
  if (!item) return todayConfig.firstTones.map((tone) => `<div class="hero-field" data-tone="${tone}">${toneShape(tone, "canonical")}<span class="hero-name">${fieldName(tone)}</span></div>`).join("");
  return item.syllables.map((syllable, index) => {
    const tone = syllable.spoken_tone;
    const previous = item.syllables[index - 1]?.spoken_tone;
    const curve = targetCurve(tone, syllable.tone_variant, previous);
    const mean = curve.reduce((total, chao) => total + chao, 0) / curve.length;
    const caption = fieldCaption({ tone, variant: syllable.tone_variant, written: syllable.lexical_tone }, fieldsConfig.longerLineFrom);
    return `<div class="hero-field" data-tone="${fieldTone(tone, syllable.tone_variant)}" data-room="${mean < 3 ? "above" : "below"}">
      ${toneShape(tone, syllable.tone_variant, previous)}
      <span class="hero-pinyin">${escapeHtml(syllable.pinyin_spoken)}</span>
      <span class="hero-name">${escapeHtml(caption)}</span>
      <span class="hero-han" lang="zh-Hans">${escapeHtml(syllable.hanzi || "")}</span>
    </div>`;
  }).join("");
}

async function todayLoadPlan() {
  if (!todayReady() || todayState.loading || typeof syncFetchSprint !== "function") return;
  todayState.loading = true;
  const token = ++todayState.token;
  todayRenderEntry();
  let steps = [];
  try {
    const plan = await syncFetchSprint(10);
    steps = plan && Array.isArray(plan.steps) ? plan.steps.filter((step) => state.byId.has(step.item_id)) : [];
  } catch {
    steps = [];
  }
  if (token !== todayState.token) return;
  todayState.loading = false;
  todayState.stale = false;
  todayState.plan = steps.length ? { steps } : null;
  todayRenderEntry();
}

function todayRenderEntry() {
  if (!todayEls.entry) return;
  const running = todaySprintRunning();
  const steps = todayState.plan ? todayState.plan.steps : [];
  todayEls.entry.setAttribute("aria-busy", String(todayState.loading && !steps.length));
  todayEls.startLabel.textContent = running ? "Resume practice" : "Start practice";
  todayEls.start.disabled = !running && !steps.length;
  if (!steps.length) {
    if (!todayState.loading && todayReady()) {
      todayEls.hanzi.textContent = "";
      todayEls.lead.textContent = "";
      todayEls.pinyin.textContent = "Nothing to plan yet";
      todayEls.numbered.textContent = "";
      todayEls.gloss.textContent = "";
      todayEls.tones.innerHTML = todayToneMarkup(null);
      todayEls.plan.innerHTML = "";
      todayEls.budget.textContent = "";
    }
    return;
  }
  const step = todayEntryStep(steps);
  const item = step ? state.byId.get(step.item_id) : null;
  const minutes = Math.max(1, Math.round((todayTakes(steps) * todayConfig.secondsPerTake) / 60));
  todayEls.budget.textContent = `${steps.length} steps, about ${minutes} min`;
  todayEls.lead.textContent = item ? "Starts with" : "";
  todayEls.tones.dataset.count = String(item ? item.syllables.length : todayConfig.firstTones.length);
  todayEls.hanzi.textContent = item ? item.hanzi || spokenPinyin(item) : "";
  todayEls.pinyin.textContent = item ? spokenPinyin(item) : "Ear checks first";
  todayEls.numbered.textContent = item ? item.pinyin_numbered || "" : "";
  todayEls.gloss.textContent = item ? item.english || "" : "";
  todayEls.tones.innerHTML = todayToneMarkup(item);
  todayEls.plan.innerHTML = todayComposition(steps);
}

function todayStart() {
  if (todaySprintRunning()) {
    todayResume();
    return;
  }
  if (take.session || take.pending) return;
  const steps = todayState.plan ? todayState.plan.steps : [];
  todayState.stale = true;
  if (steps.length) sprintRun(steps, { title: "daily 10" });
  else if (typeof sprintStart === "function") sprintStart();
}

function todayResume() {
  callModule("shellShow", "practice", { push: true });
  if (sprintState.phase !== "step") return;
  const step = sprintState.steps[sprintState.index];
  if (!step) return;
  const blindRunning = typeof blindActive === "function" && blindActive();
  const duelRunning = typeof duelActive === "function" && duelActive();
  if ((step.mode === "listen_echo" && !blindRunning) || (step.mode === "duel" && !duelRunning)) sprintBeginStep();
}

function todayReviews() {
  const reviews = state.server && state.server.online ? state.server.reviews : null;
  if (!reviews) return null;
  const ids = (Array.isArray(reviews.due_item_ids) ? reviews.due_item_ids : []).filter((id) => state.byId.has(id));
  return { due: Number(reviews.due_today) || 0, ids, scheduled: Number(reviews.scheduled) || 0, next: reviews.next_due || null };
}

function todayShortDate(iso) {
  const date = new Date(`${iso}T12:00:00`);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
}

function todayStripMarkup({ action, n, title, note, quiet = false, icon = "" }) {
  const lead = icon ? `<svg class="icon" aria-hidden="true"><use href="#${icon}"/></svg>` : escapeHtml(n);
  const text = `<span class="strip-n" aria-hidden="${icon ? "true" : "false"}">${lead}</span><span class="strip-text"><b>${escapeHtml(title)}</b><span>${escapeHtml(note)}</span></span>`;
  if (!action) return `<div class="strip${quiet ? " strip-quiet" : ""}" role="status">${text}</div>`;
  return `<button class="strip${quiet ? " strip-quiet" : ""}" type="button" data-today-strip="${action}">${text}<svg class="icon" aria-hidden="true"><use href="#icon-next"/></svg></button>`;
}

function todayRenderStrips() {
  if (!todayEls.strips) return;
  const strips = [];
  const reviews = todayReviews();
  if (reviews && reviews.due > 0) {
    strips.push(todayStripMarkup({
      action: "reviews",
      n: String(reviews.due),
      title: reviews.due === 1 ? "Review due" : "Reviews due",
      note: "Words you scored before, back on schedule",
    }));
  } else if (reviews && reviews.scheduled > 0 && reviews.next) {
    strips.push(todayStripMarkup({ n: "0", title: "No reviews due", note: `Next one ${todayShortDate(reviews.next)}`, quiet: true }));
  }
  if (!state.profile) {
    strips.push(todayStripMarkup({
      action: "calibrate",
      icon: "icon-sweep",
      title: "Set your voice range",
      note: "Calibrate your pitch in 3 seconds",
      quiet: Boolean(reviews && reviews.due > 0),
    }));
  }
  if (state.server && state.server.synced && !state.server.online) {
    strips.push(todayStripMarkup({ n: "·", title: "Offline", note: "Takes are kept in this browser until Tower answers", quiet: true }));
  }
  todayEls.strips.innerHTML = strips.join("");
}

function todayOnStripClick(event) {
  const strip = event.target.closest && event.target.closest("[data-today-strip]");
  if (!strip) return;
  const action = strip.dataset.todayStrip;
  if (action === "calibrate") {
    openCalibration();
    return;
  }
  if (action !== "reviews" || take.session || take.pending) return;
  const reviews = todayReviews();
  if (!reviews || !reviews.ids.length) return;
  todayState.stale = true;
  sprintRun(reviews.ids.slice(0, 20).map((id) => ({ mode: "speak", item_id: id, reason: "due review" })), { title: "reviews" });
}

function todayCompactTake(item, result) {
  const model = state.current === item && state.analysis === result ? buildScopeModel() : null;
  const round = (value) => (Number.isFinite(value) ? Math.round(value * 1000) / 1000 : null);
  let voice = [];
  let syllables = [];
  if (model && model.mode === "result") {
    const stride = Math.max(1, Math.ceil(model.voice.length / 120));
    voice = model.voice.filter((_, index) => index % stride === 0).map((point) => [round(point.x), round(point.chao)]);
    syllables = model.syllables.map((syllable) => ({
      start: round(syllable.span.start),
      end: round(syllable.span.end),
      status: syllable.status || "close",
      label: syllable.label,
      pinyin: syllable.pinyin,
      tone: syllable.tone,
      variant: syllable.variant,
      heard: syllable.heard,
      score: round(syllable.score),
      unsure: syllable.unsure,
      target: (syllable.target || []).filter((_, index, list) => list.length <= 20 || index % Math.ceil(list.length / 20) === 0).map(round),
    }));
  }
  const score = Math.round(Number(result.overall_score) || 0);
  return {
    itemId: item.id,
    hanzi: item.hanzi || "",
    said: spokenPinyin(item),
    written: hasSandhi(item) ? lexicalPinyin(item) : "",
    score,
    status: statusForScore(score),
    summary: String(result.summary || ""),
    at: new Date().toISOString(),
    syllables,
    voice,
  };
}

function todayOnAnalysis(payload) {
  todayState.stale = true;
  if (!payload || !payload.item || !payload.result || payload.custom) return;
  if (typeof blindState === "object" && blindState.phase === "hidden") return;
  if (!Number.isFinite(Number(payload.result.overall_score))) return;
  todayState.lastTake = todayCompactTake(payload.item, payload.result);
  writeStore(todayConfig.storeKey, todayState.lastTake);
}

function todayTakeSyllables(record) {
  const item = state.byId.get(record.itemId);
  const voice = (record.voice || []).map(([x, chao]) => ({ x, chao }));
  return record.syllables.map((syllable, index) => {
    const known = item?.syllables[index];
    const span = { start: syllable.start, end: syllable.end };
    return {
      ...syllable,
      tone: syllable.tone ?? known?.spoken_tone,
      variant: syllable.variant ?? known?.tone_variant,
      label: "",
      pinyin: syllable.pinyin ?? known?.pinyin_spoken ?? "",
      status: Number.isFinite(syllable.score) || syllable.unsure ? syllable.status : null,
      target: syllable.target.filter((value) => value !== null),
      voice: fieldRuns(voice, span),
    };
  }).filter((syllable) => syllable.target.length > 1);
}

function todayStaffMarkup(record, width) {
  const syllables = todayTakeSyllables(record);
  if (!syllables.length) return "";
  const field = width / syllables.length;
  const geometry = fieldGeometry(field, todayConfig.staffHeight);
  return syllables.map((syllable, index) => fieldMarkup(syllable, geometry, { x: index * field, index })).join("");
}

function todayDrawTake() {
  const staff = document.getElementById("today-take-staff");
  const record = todayState.lastTake;
  if (!staff || !record) return;
  const width = staff.clientWidth;
  if (!width) return;
  staff.setAttribute("viewBox", `0 0 ${width} ${todayConfig.staffHeight}`);
  staff.innerHTML = todayStaffMarkup(record, width);
}

function todayRenderTake() {
  if (!todayEls.take) return;
  const record = todayState.lastTake;
  const heading = `<h2 class="run-head" id="today-take-title">Last take</h2>`;
  if (!record || !record.hanzi) {
    todayEls.take.innerHTML = `${heading}<p class="take-note" data-empty="true">Say a word and your pitch, score and next tip show up here.</p>`;
    return;
  }
  const pinyin = record.written
    ? `${escapeHtml(record.written)} → <b>${escapeHtml(record.said)}</b>`
    : `<b>${escapeHtml(record.said)}</b>`;
  const label = `Practise ${record.hanzi} again, last scored ${record.score}`;
  const staff = record.syllables && record.syllables.length && record.voice && record.voice.length ? `<svg class="take-staff" id="today-take-staff" height="${todayConfig.staffHeight}" aria-hidden="true" focusable="false"></svg>` : "";
  todayEls.take.innerHTML = `${heading}
    <div class="take-line">
      <button class="take-word" type="button" data-today-take="${escapeHtml(record.itemId)}" aria-label="${escapeHtml(label)}">
        <span class="take-han" lang="zh-Hans">${escapeHtml(record.hanzi)}</span>
        <span class="take-py">${pinyin}</span>
      </button>
      <span class="take-score" data-status="${escapeHtml(record.status)}" aria-hidden="true">${escapeHtml(record.score)}</span>
    </div>
    ${staff}
    ${record.summary ? `<p class="take-note">${escapeHtml(record.summary)}</p>` : ""}`;
  todayDrawTake();
}

function todayOnTakeClick(event) {
  const button = event.target.closest && event.target.closest("[data-today-take]");
  if (!button) return;
  const item = state.byId.get(button.dataset.todayTake);
  if (item) selectItem(item, { reveal: true });
}

function todayPairRanking() {
  const keys = todayConfig.firstTones.flatMap((first) => todayConfig.secondTones.map((second) => `${first}-${second}`))
    .filter((key) => state.pairGroups.has(key));
  const rows = keys.map((key) => ({ key, ...pairSummary(key) }));
  const tried = rows.filter((row) => row.ema !== null).sort((a, b) => a.ema - b.ema || a.attempts - b.attempts);
  const untried = rows.filter((row) => row.ema === null);
  return { ordered: [...tried, ...untried], tried: tried.length, total: rows.length };
}

function todayRenderRoster() {
  if (!todayEls.roster) return;
  const ranking = todayPairRanking();
  todayEls.roster.dataset.ranked = String(ranking.tried > 0);
  todayEls.rosterTitle.textContent = ranking.tried ? "Pairs, weakest first" : "Tone pairs";
  todayEls.rosterCount.textContent = ranking.total ? `${ranking.tried}/${ranking.total} tried` : "";
  todayEls.roster.innerHTML = ranking.ordered.map((row) => {
    const status = row.ema === null ? "untried" : statusForScore(row.ema);
    const label = row.ema === null
      ? `Tones ${pairLabel(row.key)}, not tried yet`
      : `Tones ${pairLabel(row.key)}, running score ${row.ema} across ${row.tried} of ${row.total} words`;
    const pick = pairPick(row.key);
    const word = pick?.hanzi || "";
    const score = row.ema === null ? "" : `<b class="mastery-pill" data-mastery="${status}">${row.ema}</b>`;
    return `<button class="roster-cell" type="button" data-today-pair="${escapeHtml(row.key)}" data-status="${status}" aria-label="${escapeHtml(`${word}, ${label}`)}">
      ${pick ? toneBlocks(pick.syllables, { shape: true, className: "roster-han" }) : ""}
      <span class="roster-result"><span>${escapeHtml(pairLabel(row.key))}</span>${score}</span>
    </button>`;
  }).join("");
}

function todayOnRosterClick(event) {
  const cell = event.target.closest && event.target.closest("[data-today-pair]");
  if (!cell) return;
  const item = pairPick(cell.dataset.todayPair);
  if (item) selectItem(item, { reveal: true });
}

function todayThumbMarkup(first, current) {
  const cells = todayConfig.secondTones.map((second) => {
    const key = `${first}-${second}`;
    const summary = pairSummary(key);
    const status = summary.ema === null ? "untried" : statusForScore(summary.ema);
    const depth = summary.ema === null ? 0 : Math.min(3, 1 + Math.floor((summary.attempts || 0) / 4));
    return { key, status, depth, ema: summary.ema };
  });
  const tried = cells.filter((cell) => cell.ema !== null);
  const weakest = tried.slice().sort((a, b) => a.ema - b.ema)[0];
  const label = `Tone ${first} first, ${fieldName(first)}: ${tried.length} of ${cells.length} pairs tried${weakest ? `, weakest ${pairLabel(weakest.key)} at ${weakest.ema}` : ""}`;
  const marks = cells.map((cell) => `<i data-status="${cell.status}" data-depth="${cell.depth}"></i>`).join("");
  return `<button class="thumb-tab" type="button" data-tone="${first}" data-thumb="${first}" aria-label="${escapeHtml(label)}"${current ? ` aria-current="true"` : ""}>${toneShape(first, "canonical")}<span class="thumb-n" aria-hidden="true">${fieldName(first)}</span><span class="thumb-cells" aria-hidden="true">${marks}</span></button>`;
}

function todayRenderThumbs() {
  if (!state.pairGroups.size) return;
  if (todayEls.thumbs) todayEls.thumbs.innerHTML = todayConfig.firstTones.map((first) => todayThumbMarkup(first, false)).join("");
  if (todayEls.drillThumbs) todayEls.drillThumbs.innerHTML = todayConfig.firstTones.map((first) => todayThumbMarkup(first, first === todayState.section)).join("");
}

function todaySetSection(first, { focus = false, scroll = false } = {}) {
  const section = clamp(Math.round(Number(first)) || 1, 1, 4);
  todayState.section = section;
  if (els.matrix) els.matrix.dataset.section = String(section);
  if (todayEls.drillThumbs && todayEls.drillThumbs.querySelectorAll) {
    todayEls.drillThumbs.querySelectorAll("[data-thumb]").forEach((tab) => {
      if (Number(tab.dataset.thumb) === section) tab.setAttribute("aria-current", "true");
      else tab.removeAttribute("aria-current");
    });
  }
  if (!els.matrix || !els.matrix.querySelector) return;
  const row = els.matrix.querySelector(`.matrix-row[data-first="${section}"]`);
  if (!row) return;
  const roving = els.matrix.querySelector(".matrix-cell[tabindex='0']");
  if (!roving || !row.contains(roving)) {
    const target = row.querySelector(".matrix-cell[data-current='true']") || row.querySelector(".matrix-cell");
    if (target) {
      els.matrix.querySelectorAll(".matrix-cell").forEach((cell) => {
        cell.tabIndex = cell === target ? 0 : -1;
      });
    }
  }
  if (scroll && typeof row.scrollIntoView === "function") {
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const behavior = reduce ? "auto" : "smooth";
    if (todayEls.drillThumbs?.offsetHeight) els.tabs[0].scrollIntoView({ block: "start", behavior });
    else row.scrollIntoView({ block: "nearest", behavior });
  }
  if (focus) {
    const cell = row.querySelector(".matrix-cell[tabindex='0']") || row.querySelector(".matrix-cell");
    if (cell) cell.focus({ preventScroll: Boolean(scroll) });
  }
}

function todayOnThumbClick(event) {
  const tab = event.target.closest && event.target.closest("[data-thumb]");
  if (!tab) return;
  const first = Number(tab.dataset.thumb);
  if (event.currentTarget === todayEls.thumbs) {
    callModule("shellShow", "drills");
    setTab("pairs");
    todaySetSection(first, { focus: true, scroll: true });
    return;
  }
  todaySetSection(first);
}

function todayTocRows() {
  const has = (selector) => Boolean(document.querySelector(selector));
  const rows = [
    { key: "drills:pairs", label: "Tone pairs", count: state.pairGroups.size, when: has("[data-tab='pairs']") },
    { key: "drills:single", label: "Single tones", count: (state.lists.single || []).length, when: has("[data-tab='single']") },
    { key: "drills:sandhi", label: "Sandhi and traps", count: (state.lists.sandhi || []).length, when: has("[data-tab='sandhi']") },
    { key: "drills:duels", label: "Contrast duels", count: state.duels.length, when: has("[data-tab='duels']") },
    { key: "drills:packs", label: "Survival packs", count: state.packs.length, when: has("[data-tab='packs']") },
    { key: "drills:custom", label: "Custom phrases", count: "", when: has("[data-tab='custom']") },
    { key: "talk", label: "Talk scenes", count: typeof talkData === "object" && talkData.scenarios.length ? talkData.scenarios.length : "", when: has("[data-nav='talk']") },
    { key: "progress", label: "Progress", count: "", when: has("[data-nav='progress']") },
    { key: "calibrate", label: "Voice range", count: state.profile ? "set" : "unset", when: true },
    { key: "testset", label: "Learner test set", count: "", when: has("#testset-open") },
  ];
  return rows.filter((row) => row.when);
}

function todayRenderToc() {
  if (!todayEls.toc) return;
  todayEls.toc.innerHTML = todayTocRows().map((row) => `<li><button class="toc-row" type="button" data-toc="${row.key}"><span class="toc-label">${escapeHtml(row.label)}</span><span class="toc-leader" aria-hidden="true"></span><span class="toc-count">${escapeHtml(row.count)}</span><svg class="icon" aria-hidden="true"><use href="#icon-next"/></svg></button></li>`).join("");
}

function todayOnTocClick(event) {
  const row = event.target.closest && event.target.closest("[data-toc]");
  if (!row) return;
  const [view, tab] = row.dataset.toc.split(":");
  if (view === "calibrate") {
    openCalibration();
    return;
  }
  if (view === "testset") {
    const opener = document.getElementById("testset-open");
    if (opener) opener.click();
    return;
  }
  callModule("shellShow", view, { focus: true });
  if (tab) setTab(tab);
}

function todayRender() {
  todayRenderEntry();
  todayRenderStrips();
  todayRenderTake();
  todayRenderRoster();
  todayRenderThumbs();
  todayRenderToc();
  if (todayState.stale && !todaySprintRunning()) todayLoadPlan();
}

function todayOnView({ name }) {
  if (name === "today") {
    todayRender();
    todayDrawTake();
    return;
  }
  if (name === "drills" && state.current && state.current.category === "pair" && state.current.pair_key) {
    todaySetSection(Number(state.current.pair_key.split("-")[0]));
  }
}

function todayOnServer() {
  todayRenderStrips();
  todayRenderRoster();
  todayRenderThumbs();
  todayRenderToc();
  if (todayState.stale && !todaySprintRunning()) todayLoadPlan();
}

function todayOnCurriculum() {
  todayRender();
  if (state.current && state.current.pair_key) todaySetSection(Number(state.current.pair_key.split("-")[0]));
  else todaySetSection(todayState.section);
}

function todayInit() {
  const ids = {
    entry: "today-entry", lead: "today-lead", budget: "today-budget", hanzi: "today-hanzi", pinyin: "today-pinyin", numbered: "today-numbered",
    gloss: "today-gloss", tones: "today-tones", plan: "today-plan", start: "today-start", startLabel: "today-start-label", strips: "today-strips", take: "today-take",
    roster: "today-roster", rosterCount: "today-roster-count", rosterTitle: "today-roster-title", toc: "today-toc", thumbs: "today-thumbs", drillThumbs: "drills-thumbs",
  };
  Object.entries(ids).forEach(([key, id]) => {
    todayEls[key] = document.getElementById(id);
  });
  if (!todayEls.entry || !todayEls.start) return;
  todayState.lastTake = readStore(todayConfig.storeKey, null);
  todayEls.start.addEventListener("click", todayStart);
  todayEls.strips.addEventListener("click", todayOnStripClick);
  todayEls.take.addEventListener("click", todayOnTakeClick);
  todayEls.roster.addEventListener("click", todayOnRosterClick);
  todayEls.toc.addEventListener("click", todayOnTocClick);
  if (todayEls.thumbs) todayEls.thumbs.addEventListener("click", todayOnThumbClick);
  if (todayEls.drillThumbs) todayEls.drillThumbs.addEventListener("click", todayOnThumbClick);
  window.addEventListener("resize", todayDrawTake);
  onHook("view", todayOnView);
  onHook("server", todayOnServer);
  onHook("curriculum", todayOnCurriculum);
  onHook("analysis", todayOnAnalysis);
  onHook("profile", () => {
    todayRenderStrips();
    todayRenderToc();
  });
  todayRenderTake();
  todayRenderEntry();
}
