"use strict";

const insightsState = { dismissed: {}, driftDirection: "" };
const insightsTones = [1, 2, 3, 4];

function insightsStreak() {
  const streak = state.server && state.server.streak;
  return {
    days: Number(streak && streak.current_days) || 0,
    today: Number(streak && streak.today_takes) || 0,
    total: Number(streak && streak.total_takes) || 0,
  };
}

function insightsPlural(count, singular, plural) {
  return count === 1 ? singular : plural;
}

function insightsOrdinal(value) {
  const number = Number(value);
  if (!Number.isFinite(number) || number < 1) return String(value);
  const rest = number % 100;
  if (rest >= 11 && rest <= 13) return `${number}th`;
  const suffix = { 1: "st", 2: "nd", 3: "rd" }[number % 10] || "th";
  return `${number}${suffix}`;
}

function insightsPositionLegend(position) {
  if (position === null || position === undefined || position === "") return "";
  if (typeof position === "number" || /^\d+$/.test(String(position))) return `${insightsOrdinal(position)} syllable`;
  return String(position);
}

function insightsRenderChip() {
  if (!els.statsChipStreak || !els.statsChipLabel || !els.statsOpen) return;
  const streak = insightsStreak();
  const active = streak.days > 0 || streak.today > 0;
  els.statsChipStreak.textContent = String(streak.days);
  els.statsChipLabel.textContent = active ? `day streak · ${streak.today} today` : "blind spots";
  els.statsOpen.setAttribute(
    "aria-label",
    active
      ? `${streak.days}-day streak, ${streak.today} ${insightsPlural(streak.today, "take", "takes")} today. Open blind spots.`
      : "Open blind spots",
  );
}

function insightsHeatRow(expected, matrix, totals) {
  const rowTotal = Number(totals[expected]) || insightsTones.reduce((sum, heard) => sum + (Number(matrix[`${expected}->${heard}`]) || 0), 0);
  const head = `<div class="heat-rowhead" role="rowheader"><span class="visually-hidden">Expected T${expected}</span>${toneLetterSvg(expected)}<span class="heat-rowhead-label" aria-hidden="true">T${expected}</span></div>`;
  const cells = insightsTones.map((heard) => {
    const count = Number(matrix[`${expected}->${heard}`]) || 0;
    const rate = rowTotal > 0 ? count / rowTotal : 0;
    const percent = Math.round(rate * 100);
    const diagonal = expected === heard;
    let kind = "empty";
    let heat = 0;
    if (count > 0) {
      kind = diagonal ? "hit" : "miss";
      heat = diagonal ? Math.min(60, Math.round(rate * 60)) : Math.min(72, Math.round(12 + rate * 190));
    }
    const label = `Expected T${expected}, heard as T${heard}: ${count} of ${rowTotal} ${insightsPlural(rowTotal, "take", "takes")}, ${percent} percent`;
    return `<div class="heat-cell" role="cell" data-kind="${kind}" style="--heat:${heat}%" aria-label="${escapeHtml(label)}"><span aria-hidden="true">${count > 0 ? `${percent}%` : "·"}</span></div>`;
  });
  return `<div class="heat-row" role="row">${head}${cells.join("")}</div>`;
}

function insightsHeatmapMarkup(confusion) {
  const matrix = (confusion && confusion.matrix) || {};
  const totals = (confusion && confusion.totals_by_expected) || {};
  const hasData = insightsTones.some((expected) => (Number(totals[expected]) || 0) > 0)
    || Object.values(matrix).some((count) => Number(count) > 0);
  const columns = insightsTones
    .map((heard) => `<div class="heat-colhead" role="columnheader"><span class="visually-hidden">Heard as T${heard}</span>${toneLetterSvg(heard)}<span class="heat-rowhead-label" aria-hidden="true">T${heard}</span></div>`)
    .join("");
  const rows = insightsTones.map((expected) => insightsHeatRow(expected, matrix, totals)).join("");
  const note = hasData ? "" : `<p class="insights-empty">Record a few takes; your tone confusions show up here.</p>`;
  return `<section class="insights-section" aria-labelledby="insights-heat-title">
    <h3 class="insights-h" id="insights-heat-title">tone confusions</h3>
    <div class="heat" role="table" aria-label="Expected tone against detected tone" data-empty="${hasData ? "false" : "true"}">
      <div class="heat-row" role="row"><div class="heat-corner" role="columnheader"><span class="visually-hidden">Expected tone</span></div>${columns}</div>
      ${rows}
    </div>
    <p class="insights-legend">rows: what you aimed for · columns: what was heard</p>
    ${note}
  </section>`;
}

function insightsDueReadout(readout) {
  const reviews = state.server && state.server.online ? state.server.reviews : null;
  const due = reviews ? Number(reviews.due_today) : NaN;
  if (!Number.isFinite(due)) return "";
  return readout(String(due), "due today");
}

function insightsPracticeMarkup() {
  const streak = insightsStreak();
  const readout = (value, label) => `<div class="insights-readout"><dt>${label}</dt><dd>${value}</dd></div>`;
  return `<section class="insights-section" aria-label="Practice">
    <dl class="insights-readouts">
      ${readout(`${streak.days}<span class="insights-unit">${insightsPlural(streak.days, "day", "days")}</span>`, "streak")}
      ${readout(String(streak.today), "takes today")}
      ${readout(String(streak.total), "total")}
      ${insightsDueReadout(readout)}
    </dl>
  </section>`;
}

function insightsList() {
  const confusion = state.server && state.server.confusion;
  return confusion && Array.isArray(confusion.insights) ? confusion.insights : [];
}

function insightsDrillItems(insight) {
  const ids = Array.isArray(insight && insight.suggested_item_ids) ? insight.suggested_item_ids : [];
  return ids.filter((id) => state.byId.has(id));
}

function insightsTopMarkup() {
  const insights = insightsList();
  if (!insights.length) {
    const confusion = state.server && state.server.confusion;
    if (!confusion || !confusion.matrix || !Object.keys(confusion.matrix).length) return "";
    return `<section class="insights-section" aria-label="Top blind spot"><p class="insights-quiet">No standout blind spot yet. Keep recording.</p></section>`;
  }
  const top = insights[0];
  const legend = insightsPositionLegend(top.position);
  const drillCount = insightsDrillItems(top).length;
  const drill = drillCount
    ? `<button class="key key-primary" type="button" data-insight="0"><svg class="icon" aria-hidden="true"><use href="#icon-target"/></svg><span>drill these ${drillCount}</span></button>`
    : "";
  const more = insights.slice(1, 3).map((insight, offset) => {
    const count = insightsDrillItems(insight).length;
    const button = count
      ? `<button class="key key-small key-ghost" type="button" data-insight="${offset + 1}">drill ${count}</button>`
      : "";
    return `<li><span>${escapeHtml(insight.message || "")}</span>${button}</li>`;
  }).join("");
  return `<section class="insights-section" aria-labelledby="insights-top-title">
    <h3 class="insights-h" id="insights-top-title">top blind spot</h3>
    <p class="insights-top-message">${escapeHtml(top.message || "")}</p>
    ${legend ? `<p class="insights-legend">${escapeHtml(legend)}</p>` : ""}
    ${drill ? `<div class="insights-actions">${drill}</div>` : ""}
    ${more ? `<ul class="insights-more">${more}</ul>` : ""}
  </section>`;
}

function insightsRenderBody() {
  if (!els.insightsBody) return;
  const confusion = state.server && state.server.confusion;
  const offline = state.server && state.server.online
    ? ""
    : `<p class="insights-offline">offline · stats kept in this browser until Tower is reachable</p>`;
  const progress = typeof progressSectionMarkup === "function" ? progressSectionMarkup() : "";
  els.insightsBody.innerHTML = insightsPracticeMarkup() + insightsHeatmapMarkup(confusion) + insightsTopMarkup() + progress + offline;
  if (typeof progressBindLadder === "function") progressBindLadder();
}

function insightsOpen() {
  if (!els.insightsDialog) return;
  insightsRenderBody();
  if (!els.insightsDialog.open) els.insightsDialog.showModal();
  if (typeof progressLoad === "function") progressLoad();
  if (typeof syncRefresh === "function") {
    const pending = syncRefresh();
    if (pending && typeof pending.catch === "function") pending.catch(() => undefined);
  }
}

function insightsClose() {
  if (els.insightsDialog && els.insightsDialog.open) els.insightsDialog.close();
}

function insightsDrill(index) {
  const insight = insightsList()[index];
  if (!insight) return;
  const ids = insightsDrillItems(insight);
  if (!ids.length) return;
  const reason = `T${insight.expected_tone}→T${insight.detected_tone} blind spot`;
  insightsClose();
  if (typeof sprintRun === "function") {
    sprintRun(ids.map((id) => ({ mode: "speak", item_id: id, reason })), { title: "blind-spot drill" });
    return;
  }
  const items = ids.map((id) => state.byId.get(id));
  setQueue(items, "blind spot");
  selectItem(items[0], { reveal: true });
}

function insightsDriftMessage(drift) {
  if (drift.message) return String(drift.message);
  const semitones = Math.abs(Number(drift.semitones));
  const amount = Number.isFinite(semitones) ? semitones.toFixed(1) : "2.4";
  const lower = /low|down|below/i.test(String(drift.direction || ""));
  return `Your voice sat ${amount} semitones ${lower ? "lower" : "higher"} than your calibrated range.`;
}

function insightsHideDrift() {
  if (!els.driftNudge) return;
  els.driftNudge.hidden = true;
  els.driftNudge.innerHTML = "";
  insightsState.driftDirection = "";
}

function insightsShowDrift(drift) {
  if (!els.driftNudge) return;
  const direction = String(drift.direction || "drift");
  if (insightsState.dismissed[direction]) {
    insightsHideDrift();
    return;
  }
  insightsState.driftDirection = direction;
  els.driftNudge.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#icon-sweep"/></svg>
    <p class="drift-nudge-text">${escapeHtml(insightsDriftMessage(drift))}</p>
    <button class="key key-small" type="button" data-drift="recalibrate">recalibrate</button>
    <button class="key key-icon key-ghost" type="button" data-drift="dismiss" aria-label="Dismiss"><svg class="icon" aria-hidden="true"><use href="#icon-close"/></svg></button>`;
  els.driftNudge.hidden = false;
}

function insightsOnAnalysis(payload) {
  insightsRenderChip();
  const result = payload && payload.result;
  const drift = result && result.calibration_drift;
  if (drift) insightsShowDrift(drift);
  else insightsHideDrift();
}

function insightsOnDriftClick(event) {
  const button = event.target.closest && event.target.closest("[data-drift]");
  if (!button) return;
  if (button.dataset.drift === "dismiss") {
    if (insightsState.driftDirection) insightsState.dismissed[insightsState.driftDirection] = true;
    insightsHideDrift();
    return;
  }
  if (typeof openCalibration === "function") openCalibration();
}

function insightsOnBodyClick(event) {
  const button = event.target.closest && event.target.closest("[data-insight]");
  if (!button) return;
  insightsDrill(Number(button.dataset.insight));
}

function insightsOnDialogClick(event) {
  if (event.target === els.insightsDialog) insightsClose();
}

function insightsInit() {
  if (els.statsOpen) els.statsOpen.addEventListener("click", insightsOpen);
  if (els.insightsClose) els.insightsClose.addEventListener("click", insightsClose);
  if (els.insightsDialog) els.insightsDialog.addEventListener("click", insightsOnDialogClick);
  if (els.insightsBody) els.insightsBody.addEventListener("click", insightsOnBodyClick);
  if (els.driftNudge) els.driftNudge.addEventListener("click", insightsOnDriftClick);
  onHook("server", () => {
    insightsRenderChip();
    if (!els.insightsDialog || !els.insightsDialog.open) return;
    insightsRenderBody();
    if (state.server && state.server.online && typeof progressLoad === "function") progressLoad();
  });
  onHook("analysis", insightsOnAnalysis);
  onHook("profile", insightsHideDrift);
  insightsRenderChip();
}
