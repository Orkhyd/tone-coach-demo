"use strict";

const humConfig = {
  fullSeconds: 0.42,
  neutralSeconds: 0.24,
  gapSeconds: 0.06,
  attack: 0.025,
  decay: 0.06,
  release: 0.07,
  sustain: 0.8,
  peak: 0.22,
  octaveGain: 0.18,
  lowpassHz: 1800,
  leadIn: 0.05,
  pollMs: 300,
  defaultRanges: { female: { low: 165, high: 330 }, male: { low: 95, high: 190 } },
};

const humState = { run: null };

function humActive() {
  return humState.run !== null;
}

function humBlocked() {
  if (!state.current) return true;
  if (take.session || take.pending) return true;
  return Boolean(document.body && document.body.dataset.blind === "hidden");
}

function humSync() {
  if (!els.playHum) return;
  els.playHum.disabled = humBlocked() && !humActive();
}

function humSchedulePoll() {
  window.setTimeout(() => {
    humSync();
    humSchedulePoll();
  }, humConfig.pollMs);
}

function humRange() {
  const profile = state.profile;
  if (profile && profile.f0_low_hz > 0 && profile.f0_high_hz > profile.f0_low_hz) return voiceRangeHz();
  return humConfig.defaultRanges[state.prefs.voice] || humConfig.defaultRanges.female;
}

function humChaoToHz(chao, range) {
  const span = Math.max(4.5, 12 * Math.log2(range.high / range.low));
  const semitones = ((chao - 1) * span) / 4;
  return range.low * 2 ** (semitones / 12);
}

function humSyllables(item, range, speed) {
  return item.syllables.map((syllable, index) => {
    const previous = item.syllables[index - 1]?.spoken_tone;
    const chao = targetCurve(syllable.spoken_tone, syllable.tone_variant, previous);
    const base = syllable.spoken_tone === 5 || syllable.tone_variant === "neutral" ? humConfig.neutralSeconds : humConfig.fullSeconds;
    return { seconds: base / speed, hz: chao.map((value) => humChaoToHz(value, range)) };
  });
}

function humTimeline(syllables, gap) {
  let cursor = 0;
  return syllables.map((syllable) => {
    const start = cursor;
    cursor += syllable.seconds + gap;
    return { start, end: start + syllable.seconds };
  });
}

function humBuildVoice(context) {
  const lead = context.createOscillator();
  lead.type = "triangle";
  const octave = context.createOscillator();
  octave.type = "sine";
  const octaveGain = context.createGain();
  octaveGain.gain.value = humConfig.octaveGain;
  const mix = context.createGain();
  const filter = context.createBiquadFilter();
  filter.type = "lowpass";
  filter.frequency.value = humConfig.lowpassHz;
  const envelope = context.createGain();
  envelope.gain.value = 0;
  lead.connect(mix);
  octave.connect(octaveGain);
  octaveGain.connect(mix);
  mix.connect(filter);
  filter.connect(envelope);
  envelope.connect(context.destination);
  return { lead, octave, envelope };
}

function humScheduleSyllable(voice, syllable, start) {
  const end = start + syllable.seconds;
  const lead = Float32Array.from(syllable.hz);
  const octave = Float32Array.from(syllable.hz, (hz) => hz * 2);
  voice.lead.frequency.setValueCurveAtTime(lead, start, syllable.seconds);
  voice.octave.frequency.setValueCurveAtTime(octave, start, syllable.seconds);
  const gain = voice.envelope.gain;
  const releaseStart = Math.max(start + humConfig.attack + humConfig.decay, end - humConfig.release);
  gain.setValueAtTime(0, start);
  gain.linearRampToValueAtTime(humConfig.peak, start + humConfig.attack);
  gain.linearRampToValueAtTime(humConfig.peak * humConfig.sustain, start + humConfig.attack + humConfig.decay);
  gain.setValueAtTime(humConfig.peak * humConfig.sustain, releaseStart);
  gain.linearRampToValueAtTime(0, end);
}

function humPlayheadX(timeline, elapsed) {
  const layout = state.scopeLayout;
  const model = layout?.model;
  if (!model || model.syllables.length !== timeline.length) return null;
  for (let index = 0; index < timeline.length; index += 1) {
    const slot = timeline[index];
    const span = model.syllables[index].span;
    if (elapsed <= slot.end) {
      const fraction = clamp((elapsed - slot.start) / (slot.end - slot.start), 0, 1);
      return layout.xOf(span.start + (span.end - span.start) * fraction);
    }
    const next = timeline[index + 1];
    const nextSpan = model.syllables[index + 1]?.span;
    if (next && nextSpan && elapsed < next.start) {
      const fraction = clamp((elapsed - slot.end) / (next.start - slot.end), 0, 1);
      return layout.xOf(span.end + (nextSpan.start - span.end) * fraction);
    }
  }
  return layout.xOf(model.syllables[model.syllables.length - 1].span.end);
}

function humClearPlayhead() {
  const playhead = document.getElementById("playhead");
  if (playhead) playhead.dataset.active = "false";
}

function humTick(run) {
  if (humState.run !== run || !run.active) return;
  if (take.session || take.pending || playback.audio) {
    humStop();
    return;
  }
  const elapsed = run.context.currentTime - run.startAt;
  if (elapsed >= run.total) {
    humStop();
    return;
  }
  const layout = state.scopeLayout;
  const playhead = document.getElementById("playhead");
  const x = elapsed >= 0 ? humPlayheadX(run.timeline, elapsed) : null;
  if (playhead && layout && x !== null) {
    const visible = x >= layout.geometry.left && x <= layout.geometry.left + layout.geometry.plotWidth;
    playhead.setAttribute("x1", x.toFixed(1));
    playhead.setAttribute("x2", x.toFixed(1));
    playhead.dataset.active = String(visible);
  }
  run.frame = window.requestAnimationFrame(() => humTick(run));
}

function humStop() {
  const run = humState.run;
  if (!run) return;
  humState.run = null;
  run.active = false;
  window.cancelAnimationFrame(run.frame);
  try {
    run.lead.stop();
    run.octave.stop();
  } catch {
    run.frame = 0;
  }
  try {
    run.context.close();
  } catch {
    run.frame = 0;
  }
  humClearPlayhead();
  if (els.playHum) els.playHum.dataset.playing = "false";
  humSync();
}

function humPlay(item = state.current) {
  if (!item || humBlocked()) return;
  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextClass) {
    showToast("This browser can't synthesise audio.");
    return;
  }
  const context = new AudioContextClass();
  if (context.state === "suspended") context.resume();
  stopAllAudio();

  const speed = playbackSpeed();
  const syllables = humSyllables(item, humRange(), speed);
  const timeline = humTimeline(syllables, humConfig.gapSeconds);
  const voice = humBuildVoice(context);
  const startAt = context.currentTime + humConfig.leadIn;
  syllables.forEach((syllable, index) => humScheduleSyllable(voice, syllable, startAt + timeline[index].start));
  const total = timeline[timeline.length - 1].end;
  voice.lead.frequency.value = syllables[0].hz[0];
  voice.octave.frequency.value = syllables[0].hz[0] * 2;
  voice.lead.start(startAt);
  voice.octave.start(startAt);
  voice.lead.stop(startAt + total + 0.05);
  voice.octave.stop(startAt + total + 0.05);

  const run = { context, startAt, total, timeline, active: true, frame: 0, lead: voice.lead, octave: voice.octave };
  humState.run = run;
  voice.lead.onended = () => {
    if (humState.run === run) humStop();
  };
  if (els.playHum) els.playHum.dataset.playing = "true";
  humSync();
  run.frame = window.requestAnimationFrame(() => humTick(run));
}

function humToggle() {
  if (humActive()) {
    humStop();
    return;
  }
  if (!els.playHum || els.playHum.disabled) return;
  humPlay(state.current);
}

function humInit() {
  if (!els.playHum) return;
  els.playHum.title = "Hum the pure target melody";
  els.playHum.setAttribute("aria-label", "Hum the pure target melody");
  els.playHum.dataset.playing = "false";
  els.playHum.addEventListener("click", humToggle);
  onHook("select", () => {
    humStop();
    humSync();
  });
  onHook("analysis", humSync);
  onHook("curriculum", humSync);
  onHook("prefs", () => {
    if (humActive()) humStop();
  });
  humSync();
  humSchedulePoll();
}
