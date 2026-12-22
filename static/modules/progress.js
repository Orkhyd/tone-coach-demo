"use strict";

const progressConfig = {
  path: "/api/progress?days=30&weeks=12",
  ttlMs: 45000,
  plotHeight: 56,
  plotPad: 4,
  ranges: [
    { id: "daily", label: "Daily", window: "the last 30 days", unit: "days", key: "daily" },
    { id: "weekly", label: "Weekly", window: "the last 12 weeks", unit: "weeks", key: "weekly" },
  ],
  series: [
    { id: "t1", name: "tone 1 accuracy", short: "T1", tone: 1, percent: true },
    { id: "t2", name: "tone 2 accuracy", short: "T2", tone: 2, percent: true },
    { id: "t3", name: "tone 3 accuracy", short: "T3", tone: 3, percent: true },
    { id: "t4", name: "tone 4 accuracy", short: "T4", tone: 4, percent: true },
    { id: "score", name: "average score", short: "score", percent: false, scored: true },
    { id: "takes", name: "takes", short: "takes", percent: false, count: true },
  ],
};

const progressState = {
  data: null,
  status: "idle",
  error: "",
  fetchedAt: 0,
  range: "daily",
  pending: null,
  selected: null,
};

function progressRange() {
  return progressConfig.ranges.find((range) => range.id === progressState.range) || progressConfig.ranges[0];
}

function progressBuckets() {
  const data = progressState.data;
  const list = data && data[progressRange().key];
  return Array.isArray(list) ? list : [];
}

function progressValue(bucket, series) {
  if (!bucket) return null;
  if (series.tone) {
    const entry = bucket.tones && bucket.tones[String(series.tone)];
    return entry && Number.isFinite(entry.accuracy) ? entry.accuracy * 100 : null;
  }
  if (series.scored) return Number.isFinite(bucket.avg_score) ? bucket.avg_score : null;
  return Number.isFinite(bucket.takes) ? bucket.takes : 0;
}

function progressFormat(value, series) {
  if (value === null || value === undefined) return "–";
  return series.percent ? `${Math.round(value)}%` : String(Math.round(value));
}

function progressHasData(buckets) {
  return buckets.some((bucket) => bucket && bucket.takes > 0);
}

function progressDateLabel(start, weekly) {
  const date = new Date(`${String(start).slice(0, 10)}T00:00:00`);
  if (Number.isNaN(date.getTime())) return String(start);
  const text = date.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  return weekly ? `w/c ${text}` : text;
}

function progressMax(buckets, series) {
  if (!series.count) return 100;
  const peak = Math.max(0, ...buckets.map((bucket) => progressValue(bucket, series) || 0));
  return Math.max(4, peak);
}

function progressX(index, count) {
  return count > 1 ? (index / (count - 1)) * 100 : 50;
}

function progressY(value, max) {
  const { plotHeight, plotPad } = progressConfig;
  const span = plotHeight - plotPad * 2;
  return plotPad + (1 - Math.min(1, Math.max(0, value / max))) * span;
}

function progressSegments(values, max) {
  const count = values.length;
  const segments = [];
  let current = null;
  values.forEach((value, index) => {
    if (value === null) {
      current = null;
      return;
    }
    const point = [progressX(index, count), progressY(value, max)];
    if (!current) {
      current = [];
      segments.push(current);
    }
    current.push(point);
  });
  return segments;
}

function progressPath(points) {
  return points.map((point, index) => `${index ? "L" : "M"}${point[0].toFixed(2)} ${point[1].toFixed(2)}`).join("");
}

function progressSummary(series, values, range, buckets) {
  const present = values.filter((value) => value !== null);
  if (!present.length) return `${series.name}, ${range.window}: no data yet.`;
  const latest = present[present.length - 1];
  const low = Math.min(...present);
  const high = Math.max(...present);
  const unit = series.percent ? " percent" : "";
  return `${series.name}, ${range.window}: latest ${Math.round(latest)}${unit}, lowest ${Math.round(low)}, highest ${Math.round(high)}, ${series.count ? `${buckets.length} ${range.unit}` : `${present.length} of ${buckets.length} ${range.unit} with data`}.`;
}

function progressRowMarkup(series, buckets, range) {
  const values = buckets.map((bucket) => progressValue(bucket, series));
  const max = progressMax(buckets, series);
  const segments = progressSegments(values, max);
  const count = buckets.length;
  const baseline = progressY(0, max).toFixed(2);
  const middle = progressY(max / 2, max).toFixed(2);
  const lines = segments.filter((segment) => segment.length > 1).map((segment) => `<path class="progress-line" d="${progressPath(segment)}"/>`).join("");
  const dots = segments.filter((segment) => segment.length === 1).map((segment) => `<path class="progress-dot" d="M${segment[0][0].toFixed(2)} ${segment[0][1].toFixed(2)}h0"/>`).join("");
  const lastIndex = values.reduce((found, value, index) => (value === null ? found : index), -1);
  const latest = lastIndex >= 0
    ? `<path class="progress-dot progress-dot-latest" d="M${progressX(lastIndex, count).toFixed(2)} ${progressY(values[lastIndex], max).toFixed(2)}h0"/>`
    : "";
  const letter = series.tone ? toneLetter(series.tone, "canonical", "tone-letter progress-letter") : "";
  const shown = lastIndex >= 0 ? values[lastIndex] : null;
  const status = shown !== null && !series.count ? statusForScore(shown) : "none";
  return `<div class="progress-row" data-series="${series.id}"${series.tone ? ` data-tone="${series.tone}"` : ""}>
    <div class="progress-label" aria-hidden="true"><span class="progress-name">${letter}${escapeHtml(series.tone ? fieldName(series.tone) : series.short)}</span><span class="progress-value" data-status="${status}">${progressFormat(shown, series)}</span></div>
    <svg class="progress-plot" viewBox="0 0 100 ${progressConfig.plotHeight}" preserveAspectRatio="none" role="img" aria-label="${escapeHtml(progressSummary(series, values, range, buckets))}"><line class="progress-base" x1="0" x2="100" y1="${baseline}" y2="${baseline}"/><line class="progress-mid" x1="0" x2="100" y1="${middle}" y2="${middle}"/>${lines}${dots}${latest}</svg>
  </div>`;
}

function progressAxisMarkup(buckets, range) {
  const weekly = range.id === "weekly";
  const picks = [0, Math.floor((buckets.length - 1) / 2), buckets.length - 1];
  const labels = picks.map((index) => progressDateLabel(buckets[index].start, weekly));
  return `<div class="progress-axis" aria-hidden="true"><span class="progress-axis-label"></span><span class="progress-axis-ticks"><span>${escapeHtml(labels[0])}</span><span>${escapeHtml(labels[1])}</span><span>${escapeHtml(labels[2])}</span></span></div>`;
}

function progressTableMarkup(buckets, range) {
  const weekly = range.id === "weekly";
  const head = `<tr><th scope="col">${weekly ? "week" : "day"}</th>${progressConfig.series.map((series) => `<th scope="col">${escapeHtml(series.short)}</th>`).join("")}</tr>`;
  const rows = buckets.slice().reverse().map((bucket) => {
    const cells = progressConfig.series.map((series) => `<td>${progressFormat(progressValue(bucket, series), series)}</td>`).join("");
    return `<tr><th scope="row">${escapeHtml(progressDateLabel(bucket.start, weekly))}</th>${cells}</tr>`;
  }).join("");
  return `<details class="progress-table"><summary>Show values as a table</summary><div class="progress-table-scroll"><table><caption class="visually-hidden">Progress values for ${escapeHtml(range.window)}</caption><thead>${head}</thead><tbody>${rows}</tbody></table></div></details>`;
}

function progressSwitchMarkup() {
  const options = progressConfig.ranges.map((range) => `<label class="voice-option"><input type="radio" name="progress-range" value="${range.id}"${range.id === progressState.range ? " checked" : ""}><span>${range.label}</span></label>`).join("");
  return `<div class="voice-switch progress-switch" role="radiogroup" aria-label="Progress time range">${options}</div>`;
}

function progressBodyMarkup() {
  if (!state.server || !state.server.online) {
    return `<p class="insights-quiet">Progress charts need Tower. They come back when it is reachable.</p>`;
  }
  if (!progressState.data) {
    if (progressState.status === "error") return `<p class="insights-quiet">${escapeHtml(progressState.error || "Progress could not load.")} <button class="key key-small key-ghost" type="button" data-progress-retry>Try again</button></p>`;
    return `<p class="insights-quiet">Loading progress…</p>`;
  }
  const buckets = progressBuckets();
  if (!buckets.length || !progressHasData(buckets)) {
    return `<p class="insights-empty">No takes in ${escapeHtml(progressRange().window)}.</p>`;
  }
  const range = progressRange();
  const rows = progressConfig.series.map((series) => progressRowMarkup(series, buckets, range)).join("");
  return `<p class="progress-readout" data-progress-when></p>
    <div class="progress-ladder" tabindex="0" role="group" aria-label="Progress over ${escapeHtml(range.window)}: tone accuracy, average score and takes on one shared time axis. Use the arrow keys to read each ${range.id === "weekly" ? "week" : "day"}." data-count="${buckets.length}">
      ${rows}
      ${progressAxisMarkup(buckets, range)}
      <span class="progress-cross" aria-hidden="true" hidden></span>
    </div>
    <p class="insights-legend">Tone accuracy runs from 0 to 100%. Gaps mean no data.</p>
    ${progressTableMarkup(buckets, range)}`;
}

function progressSectionMarkup() {
  return `<section class="insights-section progress-section" aria-labelledby="progress-title" data-progress>
    <div class="progress-head"><h3 class="insights-h" id="progress-title">Practice history</h3>${progressSwitchMarkup()}</div>
    ${progressBodyMarkup()}
  </section>`;
}

function progressSelect(index) {
  const ladder = document.querySelector(".progress-ladder");
  if (!ladder) return;
  const buckets = progressBuckets();
  const last = buckets.length - 1;
  const selected = index === null || index === undefined ? last : Math.min(last, Math.max(0, index));
  progressState.selected = index === null || index === undefined ? null : selected;
  const range = progressRange();
  const bucket = buckets[selected];
  progressConfig.series.forEach((series) => {
    const row = ladder.querySelector(`[data-series="${series.id}"] .progress-value`);
    if (!row) return;
    const value = progressValue(bucket, series);
    row.textContent = progressFormat(value, series);
    row.dataset.status = value !== null && !series.count ? statusForScore(value) : "none";
  });
  const when = document.querySelector("[data-progress-when]");
  if (when) {
    const label = progressDateLabel(bucket.start, range.id === "weekly");
    when.textContent = progressState.selected === null ? `latest · ${label}` : label;
  }
  const cross = ladder.querySelector(".progress-cross");
  if (cross) {
    cross.hidden = progressState.selected === null;
    cross.style.setProperty("--x", String(buckets.length > 1 ? selected / (buckets.length - 1) : 0.5));
  }
}

function progressIndexAt(event) {
  const ladder = event.currentTarget;
  const plot = ladder.querySelector(".progress-plot");
  const count = Number(ladder.dataset.count) || 0;
  if (!plot || count < 1) return null;
  const rect = plot.getBoundingClientRect();
  if (!rect.width) return null;
  const fraction = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
  return Math.round(fraction * (count - 1));
}

function progressOnPointer(event) {
  if (!event.currentTarget.classList || !event.currentTarget.classList.contains("progress-ladder")) return;
  const index = progressIndexAt(event);
  if (index !== null) progressSelect(index);
}

function progressOnKey(event) {
  const buckets = progressBuckets();
  if (!buckets.length) return;
  const last = buckets.length - 1;
  const current = progressState.selected === null ? last : progressState.selected;
  const moves = { ArrowLeft: current - 1, ArrowRight: current + 1, Home: 0, End: last };
  if (!(event.key in moves)) return;
  event.preventDefault();
  event.stopPropagation();
  progressSelect(Math.min(last, Math.max(0, moves[event.key])));
}

function progressBindLadder() {
  const ladder = document.querySelector(".progress-ladder");
  if (!ladder) return;
  ladder.addEventListener("pointermove", progressOnPointer);
  ladder.addEventListener("pointerdown", progressOnPointer);
  ladder.addEventListener("pointerleave", () => progressSelect(null));
  ladder.addEventListener("keydown", progressOnKey);
  ladder.addEventListener("blur", () => progressSelect(null));
  progressSelect(null);
}

function progressRefresh() {
  const body = document.getElementById("insights-body");
  const node = body && body.querySelector("[data-progress]");
  if (!node) return;
  const focusRange = document.activeElement && document.activeElement.name === "progress-range";
  node.outerHTML = progressSectionMarkup();
  progressBindLadder();
  if (focusRange) {
    const checked = body.querySelector("input[name=progress-range]:checked");
    if (checked) checked.focus();
  }
}

function progressLoad({ force = false } = {}) {
  if (!state.server || !state.server.online) return Promise.resolve(null);
  const fresh = progressState.data && Date.now() - progressState.fetchedAt < progressConfig.ttlMs;
  if (fresh && !force) return Promise.resolve(progressState.data);
  if (progressState.pending) return progressState.pending;
  progressState.status = progressState.data ? "ready" : "loading";
  progressState.pending = requestJson(progressConfig.path)
    .then((data) => {
      progressState.data = data && typeof data === "object" ? data : null;
      progressState.status = progressState.data ? "ready" : "error";
      progressState.error = progressState.data ? "" : "The server sent no progress data.";
      progressState.fetchedAt = Date.now();
      return progressState.data;
    })
    .catch((error) => {
      progressState.status = "error";
      progressState.error = error.status === 404 ? "Progress needs the latest Tower update." : error.message;
      return null;
    })
    .finally(() => {
      progressState.pending = null;
      progressRefresh();
    });
  return progressState.pending;
}

function progressOnBodyChange(event) {
  const input = event.target;
  if (!input || input.name !== "progress-range" || !input.checked) return;
  progressState.range = input.value === "weekly" ? "weekly" : "daily";
  progressState.selected = null;
  progressRefresh();
}

function progressOnBodyClick(event) {
  if (event.target.closest && event.target.closest("[data-progress-retry]")) progressLoad({ force: true });
}

function progressInit() {
  const body = document.getElementById("insights-body");
  if (body) {
    body.addEventListener("change", progressOnBodyChange);
    body.addEventListener("click", progressOnBodyClick);
  }
  onHook("analysis", () => {
    progressState.fetchedAt = 0;
  });
}
