import test from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_TIDE_CARDS_CONFIG,
  DEFAULT_TIDE_LIST_CONFIG,
  DEFAULT_WAVE_CONFIG,
  loadWaveConfig,
  normalizeHighlightStyle,
  normalizeTideDirection,
  normalizeTideViews,
  normalizeWaveDirection,
  parseWaveConfigFromSearch,
  PRESET_DURATION_MS,
} from '../src/abyss/wave/waveFlag.ts';
import {computeWaveFrameMetrics, WAVE_MIDPOINT, WaveFrameClock, WaveTransitionMachine} from '../src/abyss/wave/waveMachine.ts';
import {createTideBody, holdingWaveSeed, stepTideBody} from '../src/abyss/wave/tideSpring.ts';
import {buildDropletTextures} from '../src/abyss/wave/dropletMap.ts';

test('worker-ready water maps share normals and keep transparent glass neutral', () => {
  const maps = buildDropletTextures();
  const {glData, svgData, width, height} = structuredClone(maps, {
    transfer: [maps.glData.buffer, maps.svgData.buffer],
  });
  assert.equal(glData.length, width * height * 4);
  assert.equal(svgData.length, glData.length);
  let glass = 0, drops = 0;
  for (let i = 0; i < glData.length; i += 4) {
    assert.equal(svgData[i + 2], 128);
    assert.equal(svgData[i + 3], 255);
    if (glData[i + 2] === 0) {
      assert.equal(svgData[i], 128);
      assert.equal(svgData[i + 1], 128);
      glass++;
    } else if (glData[i + 2] > 3) {
      assert.equal(svgData[i], glData[i]);
      assert.equal(svgData[i + 1], glData[i + 1]);
      assert.ok(glData[i + 3] > 0);
      drops++;
    }
  }
  assert.ok(drops > 0 && glass > drops);
});

test('URL overrides can disable wave mode or override palette, direction, retreat style, scope and speed presets', () => {
  assert.deepEqual(parseWaveConfigFromSearch(''), {});
  assert.equal(parseWaveConfigFromSearch('?wave=0').active, false);
  assert.equal(parseWaveConfigFromSearch('?wave=off').active, false);

  const cfg = parseWaveConfigFromSearch('?wave=teal&waveDir=left-right&waveStyle=passthrough&waveScope=stage&waveSpeed=cinematic');
  assert.equal(cfg.active, true);
  assert.equal(cfg.palette, 'teal');
  assert.equal(cfg.direction, 'left-right');
  assert.equal(cfg.retreatStyle, 'passthrough');
  assert.equal(cfg.scope, 'stage');
  assert.equal(cfg.preset, 'cinematic');
  assert.equal(cfg.durationMs, PRESET_DURATION_MS.cinematic);

  assert.equal(normalizeWaveDirection('vertical'), 'bottom-up');
  assert.equal(normalizeWaveDirection('horizontal'), 'left-right');
  assert.equal(normalizeWaveDirection('top-down'), 'top-down');
  assert.equal(normalizeWaveDirection('right-left'), 'right-left');
  assert.equal(normalizeWaveDirection('auto'), 'auto');
  assert.equal(normalizeWaveDirection('invalid'), null);
});

test('a cold paint cannot skip the retreat and the next wave starts on time', () => {
  const clock = new WaveFrameClock();
  assert.equal(clock.start(1000), 1000);
  assert.equal(clock.tick(998), 1000);
  assert.equal(clock.tick(1016), 1016);
  assert.equal(clock.tick(1106), 1048);
  assert.equal(clock.tick(1122), 1068);
  for (let now = 1138; now <= 1362; now += 16) clock.tick(now);
  assert.equal(clock.tick(1378), 1378);
  assert.equal(clock.tick(1578), 1498);
  assert.equal(clock.start(1600), 1600);
  assert.equal(clock.tick(1616), 1616);
});

test('transition machine commits DOM swap once at opaque wave peak and settles cleanly', () => {
  const m = new WaveTransitionMachine();
  const commits = [];
  m.trigger(1000, 1000, 0, () => commits.push('analysis'));

  const early = m.step(1200);
  assert.equal(early.running, true);
  assert.equal(commits.length, 0);
  assert.equal(early.refractionScale, 0);

  const peak = m.step(1000 + Math.ceil(1000 * WAVE_MIDPOINT));
  assert.equal(peak.running, true);
  assert.deepEqual(commits, ['analysis']);

  const droplets = m.step(1620);
  assert.equal(droplets.running, true);
  assert.ok(droplets.refractionScale > 8);
  assert.ok(droplets.dropletSlideY > 0);

  const done = m.step(2000);
  assert.equal(done.running, false);
  assert.equal(done.refractionScale, 0);
  assert.deepEqual(commits, ['analysis']);
});

test('rapid clicks before midpoint supersede the pending page on the same rising wave', () => {
  const m = new WaveTransitionMachine();
  const commits = [];
  m.trigger(0, 1000, 0, () => commits.push('analysis'));
  m.step(150);
  assert.equal(commits.length, 0);

  m.trigger(200, 1000, 0, () => commits.push('sync'));
  m.step(400);
  assert.deepEqual(commits, ['sync']);
  m.step(1050);
  assert.equal(m.isRunning, false);
  assert.deepEqual(commits, ['sync']);
});

test('rapid click after midpoint starts a fresh surge and commits the next target', () => {
  const m = new WaveTransitionMachine();
  const commits = [];
  m.trigger(0, 1000, 0, () => commits.push('analysis'));
  m.step(500);
  assert.deepEqual(commits, ['analysis']);

  m.trigger(550, 1000, 2, () => commits.push('settings'));
  assert.equal(m.isRunning, true);
  assert.equal(m.currentDirMode, 2);
  m.step(1000);
  assert.deepEqual(commits, ['analysis', 'settings']);
});

test('settings replay preserves pending navigation and navigation can interrupt a preview', () => {
  const machine = new WaveTransitionMachine();
  const commits = [];
  machine.trigger(0, 1000, 0);
  machine.trigger(50, 1000, 2, () => commits.push('analysis'));
  machine.trigger(100, 780, 1);
  machine.step(400);
  assert.deepEqual(commits, ['analysis']);
  assert.equal(machine.currentDirMode, 2);
});

test('invalid stored timing falls back to a finite navigation duration', (t) => {
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', {configurable: true, value: {
    getItem: () => JSON.stringify({preset: 'old-preset', durationMs: 'invalid'}),
  }});
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
    else delete globalThis.localStorage;
  });
  const config = loadWaveConfig('');
  assert.equal(config.preset, 'balanced');
  assert.equal(config.durationMs, PRESET_DURATION_MS.balanced);
});

test('abort flushes pending commit immediately so reduced-motion or tab hide never stalls navigation', () => {
  const m = new WaveTransitionMachine();
  const commits = [];
  m.trigger(0, 1000, 0, () => commits.push('collection'));
  m.step(120);
  assert.equal(commits.length, 0);

  m.abort(true);
  assert.equal(m.isRunning, false);
  assert.deepEqual(commits, ['collection']);
});

test('droplet refraction metrics stay silent during surge, peak on exposed wet glass, and vanish cleanly at end', () => {
  assert.equal(computeWaveFrameMetrics(0.1).refractionScale, 0);
  assert.equal(computeWaveFrameMetrics(0.4).refractionScale, 0);
  const mid = computeWaveFrameMetrics(0.62);
  assert.ok(mid.refractionScale > 12);
  assert.ok(mid.dropletSlideY > 0);
  const end = computeWaveFrameMetrics(1.0);
  assert.equal(end.refractionScale, 0);
});

test('holding tide spring rises smoothly on hover, stays alive at high tide, reverses mid-rise, and ebbs completely dry', () => {
  const body = createTideBody();
  assert.equal(body.level, 0);

  body.target = 1;
  let running = true;
  for (let i = 0; i < 12; i++) running = stepTideBody(body, 1 / 60);
  assert.equal(running, true);
  assert.ok(body.level > 0.5 && body.level < 0.95);
  assert.ok(body.velocity > 0);

  const peakBeforeLeave = body.level;
  body.target = 0;
  for (let i = 0; i < 15; i++) stepTideBody(body, 1 / 60);
  assert.ok(body.level < peakBeforeLeave);
  assert.ok(body.velocity < 0);

  for (let i = 0; i < 180; i++) running = stepTideBody(body, 1 / 60);
  assert.equal(running, false);
  assert.equal(body.level, 0);
  assert.equal(body.wetness, 0);

  const s1 = holdingWaveSeed('h-nvda');
  const s2 = holdingWaveSeed('h-msft');
  assert.ok(s1 >= 0 && s1 < 1);
  assert.notEqual(s1, s2);

  const fast = createTideBody();
  const slow = createTideBody();
  fast.target = 1;
  slow.target = 1;
  for (let i = 0; i < 8; i++) {
    stepTideBody(fast, 1 / 60, {riseSpeed: 1.8});
    stepTideBody(slow, 1 / 60, {riseSpeed: 0.5});
  }
  assert.ok(fast.level > slow.level + 0.2);

  // Verify curated user defaults, highlight style normalizer, cardinal-only directions & per-view tide configs
  assert.equal(normalizeHighlightStyle(null), 'cut');
  assert.equal(normalizeHighlightStyle('cut'), 'cut');
  assert.equal(normalizeHighlightStyle('tide'), 'tide');
  assert.equal(normalizeHighlightStyle('wave'), 'wave');
  assert.equal(normalizeHighlightStyle('unknown'), 'cut');
  assert.equal(normalizeTideDirection('bottom-up'), 'bottom-up');
  assert.equal(normalizeTideDirection('left-right'), 'left-right');
  assert.equal(normalizeTideDirection('top-down'), 'top-down');
  assert.equal(normalizeTideDirection('right-left'), 'right-left');
  assert.equal(normalizeTideDirection('adaptive'), null);
  assert.equal(normalizeTideDirection('bad'), null);
  assert.equal(DEFAULT_WAVE_CONFIG.active, false);
  assert.equal(DEFAULT_TIDE_LIST_CONFIG.direction, 'left-right');
  assert.equal(DEFAULT_TIDE_CARDS_CONFIG.direction, 'bottom-up');
  assert.equal(DEFAULT_TIDE_LIST_CONFIG.riseSpeed, 1.2);
  assert.equal(DEFAULT_TIDE_LIST_CONFIG.ebbSpeed, 1.5);
  assert.equal(DEFAULT_TIDE_LIST_CONFIG.foamDensity, 0.80);
  assert.equal(DEFAULT_TIDE_LIST_CONFIG.foamScale, 0.7);
  assert.equal(DEFAULT_TIDE_LIST_CONFIG.opacity, 0.90);

  // Per-view configs stay independent
  const split = normalizeTideViews({
    list: {palette: 'abyss', direction: 'left-right', foamDensity: 0.75, riseSpeed: 1.4},
    cards: {palette: 'teal', direction: 'top-down', foamDensity: 1.35, riseSpeed: 0.9},
  });
  assert.equal(split.list.palette, 'abyss');
  assert.equal(split.list.direction, 'left-right');
  assert.equal(split.list.foamDensity, 0.75);
  assert.equal(split.list.riseSpeed, 1.4);
  assert.equal(split.cards.palette, 'teal');
  assert.equal(split.cards.direction, 'top-down');
  assert.equal(split.cards.foamDensity, 1.35);
  assert.equal(split.cards.riseSpeed, 0.9);

  // Legacy flat schema migrates seamlessly (adaptive -> list left-right, cards bottom-up)
  const migratedAdaptive = normalizeTideViews({palette: 'teal', direction: 'adaptive', riseSpeed: 1.6});
  assert.equal(migratedAdaptive.list.palette, 'teal');
  assert.equal(migratedAdaptive.list.direction, 'left-right');
  assert.equal(migratedAdaptive.list.riseSpeed, 1.6);
  assert.equal(migratedAdaptive.cards.palette, 'teal');
  assert.equal(migratedAdaptive.cards.direction, 'bottom-up');
  assert.equal(migratedAdaptive.cards.riseSpeed, 1.6);

  const migratedExplicit = normalizeTideViews({direction: 'right-left', opacity: 0.75});
  assert.equal(migratedExplicit.list.direction, 'right-left');
  assert.equal(migratedExplicit.cards.direction, 'right-left');
  assert.equal(migratedExplicit.cards.opacity, 0.75);
});
