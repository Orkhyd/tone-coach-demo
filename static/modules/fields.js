"use strict";

const fieldsConfig = {
  names: { 1: "high", 2: "rising", 3: "dipping", 4: "falling", 5: "neutral" },
  inkTones: [0, 1, 5],
  words: { great: "Great", close: "Close", off: "Off" },
  rulerWide: 28,
  rulerNarrow: 18,
  rulerNarrowUnder: 560,
  groupGap: 10,
  stackedUnder: 112,
  wordFrom: 90,
  captionFrom: 260,
  longerLineFrom: 420,
  promptFrom: 440,
};

function fieldTone(tone, variant) {
  if (variant === "neutral") return 5;
  return fieldsConfig.names[tone] ? Number(tone) : 0;
}

function fieldName(tone, variant) {
  if (variant === "half3") return "low";
  return fieldsConfig.names[fieldTone(tone, variant)] || "unclear";
}

function fieldWord(status, unsure) {
  return unsure ? "Unclear" : fieldsConfig.words[status] || "";
}

function fieldCaption(syllable, width) {
  const name = fieldName(syllable.tone, syllable.variant);
  if (width < fieldsConfig.captionFrom) return name;
  if (syllable.heard && !syllable.unsure && syllable.heard !== syllable.tone) return `${name}, heard ${fieldName(syllable.heard)}`;
  if (syllable.written && syllable.written !== syllable.tone) return width < fieldsConfig.longerLineFrom ? `${name}, not T${syllable.written}` : `${name}, written as tone ${syllable.written}`;
  return name;
}

function fieldGeometry(width, height) {
  const stacked = width < fieldsConfig.stackedUnder;
  const basis = Math.min(width, height * 1.25);
  const pad = clamp(width * 0.055, 6, 28);
  const rise = clamp(basis * 0.05, 8, 20);
  const pinyin = clamp(basis * 0.145, 15, 56);
  const score = clamp(basis * 0.2, 21, 92);
  const caption = stacked ? 12 : width < fieldsConfig.captionFrom ? 14 : 18;
  const pinyinY = rise + pinyin * 0.78;
  const captionY = pinyinY + Math.max(caption * 1.3, pinyin * 0.26 + caption * 0.95);
  const scoreY = stacked ? captionY + score * 0.98 : rise + score * 0.74;
  const wordY = stacked ? scoreY : scoreY + caption * 1.4;
  const head = Math.max(captionY, scoreY, wordY) + (stacked ? 8 : 14);
  const foot = clamp(height * 0.06, 10, 40);
  const plot = Math.max(20, height - head - foot);
  const y = (chao) => head + ((CHAO_VIEW.high - chao) / (CHAO_VIEW.high - CHAO_VIEW.low)) * plot;
  return {
    width,
    height,
    stacked,
    pad,
    pinyin,
    score,
    caption,
    pinyinY,
    captionY,
    scoreY,
    wordY,
    head,
    foot,
    plot,
    y,
    band: clamp(Math.min(width * 0.16, plot * 0.13), 10, 54),
    voice: clamp(4.5 + width * 0.033, 6, 17),
    hanzi: Math.min(width * 0.8, plot * 0.62, 340),
  };
}

function fieldRuns(points, span) {
  const length = span.end - span.start;
  const runs = [];
  let run = null;
  (points || []).forEach((point) => {
    if (point.chao === null || length <= 0 || point.x < span.start || point.x > span.end) {
      run = null;
      return;
    }
    if (!run) {
      run = [];
      runs.push(run);
    }
    run.push([(point.x - span.start) / length, clamp(point.chao, CHAO_VIEW.low - 0.3, CHAO_VIEW.high + 0.3)]);
  });
  return runs.filter((points_) => points_.length > 1);
}

function fieldHanziY(target, geometry) {
  const mean = target.reduce((total, chao) => total + chao, 0) / Math.max(1, target.length);
  const spare = geometry.plot - geometry.hanzi;
  const center = mean < 3
    ? geometry.head + geometry.hanzi / 2 + spare * 0.08
    : geometry.height - geometry.foot - geometry.hanzi / 2 - spare * 0.08;
  return center + geometry.hanzi * 0.38;
}

function fieldShapePaths(target, geometry) {
  const reach = geometry.band;
  const last = Math.max(1, target.length - 1);
  const points = target.map((chao, index) => [(index / last) * geometry.width, geometry.y(chao)]);
  const edge = [[-reach, points[0][1]], ...points, [geometry.width + reach, points[points.length - 1][1]]];
  const line = polylinePath(edge);
  const floor = geometry.height + 4;
  return { line, area: `${line}L${(geometry.width + reach).toFixed(1)} ${floor}L${-reach.toFixed(1)} ${floor}Z` };
}

function fieldRunPath(run, geometry) {
  return polylinePath(run.map(([x, chao]) => [x * geometry.width, geometry.y(chao)]));
}

function fieldLevels(geometry) {
  return [1, 2, 3, 4, 5].map((level) => {
    const y = geometry.y(level).toFixed(1);
    return `<line class="field-level" x1="0" x2="${geometry.width.toFixed(1)}" y1="${y}" y2="${y}"/>`;
  }).join("");
}

function fieldMarkup(syllable, geometry, { x, index, active = false, dim = false }) {
  const { width, height } = geometry;
  const tone = fieldTone(syllable.tone, syllable.variant);
  const shape = fieldShapePaths(syllable.target, geometry);
  const scored = syllable.status !== null && syllable.status !== undefined;
  const right = (width - geometry.pad).toFixed(1);
  const left = geometry.pad.toFixed(1);
  const parts = [
    `<svg class="field" data-index="${index}" data-tone="${tone}" data-dim="${dim}" x="${x.toFixed(1)}" y="0" width="${width.toFixed(1)}" height="${height}">`,
    `<rect class="field-ground" width="100%" height="100%"/>`,
    `<path class="field-area" d="${shape.area}"/>`,
    `<path class="field-band" stroke-width="${geometry.band.toFixed(1)}" d="${shape.line}"/>`,
    fieldLevels(geometry),
  ];
  (syllable.native || []).forEach((run) => {
    parts.push(`<path class="native-curve" d="${fieldRunPath(run, geometry)}"/>`);
  });
  if (syllable.label) {
    parts.push(`<text class="field-hanzi" lang="zh-Hans" x="${(width / 2).toFixed(1)}" y="${fieldHanziY(syllable.target, geometry).toFixed(1)}" font-size="${geometry.hanzi.toFixed(1)}" text-anchor="middle">${escapeHtml(syllable.label)}</text>`);
  }
  (syllable.voice || []).forEach((run, order) => {
    const path = fieldRunPath(run, geometry);
    const place = `data-order="${index + order * 0.5}" pathLength="1" d="${path}"`;
    if (fieldsConfig.inkTones.includes(tone)) parts.push(`<path class="voice-curve voice-halo" stroke-width="${(geometry.voice + 7).toFixed(1)}" ${place}/>`);
    parts.push(`<path class="voice-curve" stroke-width="${geometry.voice.toFixed(1)}" ${place}/>`);
  });
  parts.push(`<text class="field-pinyin" x="${left}" y="${geometry.pinyinY.toFixed(1)}" font-size="${geometry.pinyin.toFixed(1)}">${escapeHtml(syllable.pinyin || "")}</text>`);
  parts.push(`<text class="field-caption" x="${left}" y="${geometry.captionY.toFixed(1)}" font-size="${geometry.caption}">${escapeHtml(fieldCaption(syllable, width))}</text>`);
  if (scored) {
    const value = syllable.unsure ? "?" : Math.round(syllable.score ?? 0);
    const word = fieldWord(syllable.status, syllable.unsure);
    if (geometry.stacked) {
      const inline = width >= fieldsConfig.wordFrom ? `<tspan class="field-caption" dx="4" font-size="${geometry.caption}">${word}</tspan>` : "";
      parts.push(`<text class="field-score" x="${left}" y="${geometry.scoreY.toFixed(1)}" font-size="${geometry.score.toFixed(1)}">${value}${inline}</text>`);
    } else {
      parts.push(`<text class="field-score" x="${right}" y="${geometry.scoreY.toFixed(1)}" font-size="${geometry.score.toFixed(1)}" text-anchor="end">${value}</text>`);
      parts.push(`<text class="field-caption" x="${right}" y="${geometry.wordY.toFixed(1)}" font-size="${geometry.caption}" text-anchor="end">${word}</text>`);
    }
  }
  parts.push(`<rect class="field-focus" data-index="${index}" data-active="${active}" x="3" y="3" width="${Math.max(0, width - 6).toFixed(1)}" height="${Math.max(0, height - 6)}"/></svg>`);
  return parts.join("");
}

function fieldsLayout(width, height, counts) {
  const ruler = width < fieldsConfig.rulerNarrowUnder ? fieldsConfig.rulerNarrow : fieldsConfig.rulerWide;
  const total = counts.reduce((sum, count) => sum + count, 0) || 1;
  const field = Math.max(10, (width - ruler - fieldsConfig.groupGap * (counts.length - 1)) / total);
  let left = ruler;
  const groups = counts.map((count) => {
    const group = { left, width: field * count };
    left += group.width + fieldsConfig.groupGap;
    return group;
  });
  return { ruler, field, groups, geometry: fieldGeometry(field, height) };
}

function fieldsXOf(spans, left, field) {
  return (norm) => {
    for (let index = 0; index < spans.length; index += 1) {
      const { start, end } = spans[index];
      if (norm <= start) return left + index * field;
      if (norm < end) return left + (index + (norm - start) / (end - start)) * field;
    }
    return left + spans.length * field;
  };
}

function fieldsRulerMarkup(ruler, geometry) {
  const labels = [5, 4, 3, 2, 1].map((level) => `<text class="field-ruler-level" x="${ruler / 2}" y="${(geometry.y(level) + 4).toFixed(1)}" text-anchor="middle">${level}<title>${CHAO_LEVEL_NAMES[level]}</title></text>`).join("");
  return `<rect class="field-ruler" width="${ruler}" height="${geometry.height}"/>${labels}`;
}

function fieldsWrap(text, limit) {
  return String(text || "").split(" ").reduce((lines, word) => {
    const last = lines[lines.length - 1];
    if (last && last.length + word.length < limit) lines[lines.length - 1] = `${last} ${word}`;
    else if (word) lines.push(word);
    return lines;
  }, []);
}

function fieldsClosedMarkup(width, height, geometry, ruler, prompt = "") {
  const span = Math.max(0, width - ruler);
  const size = clamp(span * 0.062, 22, 46);
  const left = clamp(span * 0.045, 12, 32);
  const lines = span < fieldsConfig.promptFrom ? [] : fieldsWrap(prompt, (span - left * 2) / (size * 0.52));
  const text = lines.map((line, index) => `<tspan x="${left.toFixed(1)}" y="${(left + size * (0.72 + index * 1.08)).toFixed(1)}">${escapeHtml(line)}</tspan>`).join("");
  return `<svg class="field field-closed" x="${ruler}" y="0" width="${span}" height="${height}"><rect class="field-ground" width="100%" height="100%"/>${fieldLevels({ ...geometry, width: span })}<text class="field-prompt" font-size="${size.toFixed(1)}">${text}</text></svg>`;
}

function toneShape(tone, variant, previousTone) {
  const curve = targetCurve(tone, variant, previousTone);
  const points = curve.map((chao, index) => [(index / (curve.length - 1)) * 100, 8 + ((CHAO_VIEW.high - chao) / 5) * 84]);
  const line = polylinePath([[-20, points[0][1]], ...points, [120, points[points.length - 1][1]]]);
  return `<svg class="shape" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true" focusable="false"><path class="shape-area" d="${line}L120 104L-20 104Z"/><path class="shape-band" d="${line}"/></svg>`;
}

function toneBlocks(syllables, { hanzi = true, pinyin = false, name = false, shape = false, className = "" } = {}) {
  const blocks = (syllables || []).map((syllable, index) => {
    const tone = syllable.spoken_tone ?? syllable.expected_tone;
    const previous = index ? syllables[index - 1].spoken_tone ?? syllables[index - 1].expected_tone : undefined;
    const parts = [shape ? toneShape(tone, syllable.tone_variant, previous) : ""];
    if (hanzi && syllable.hanzi) parts.push(`<span class="block-han" lang="zh-Hans">${escapeHtml(syllable.hanzi)}</span>`);
    if (pinyin || !hanzi || !syllable.hanzi) parts.push(`<span class="block-pinyin">${escapeHtml(syllable.pinyin_spoken || "")}</span>`);
    if (name) parts.push(`<span class="block-name">${escapeHtml(fieldName(tone, syllable.tone_variant))}</span>`);
    return `<span class="block" data-tone="${fieldTone(tone, syllable.tone_variant)}">${parts.join("")}</span>`;
  }).join("");
  return `<span class="blocks${className ? ` ${className}` : ""}" data-count="${(syllables || []).length}">${blocks}</span>`;
}
