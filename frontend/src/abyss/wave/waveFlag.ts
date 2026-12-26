// Persistent local configuration for Folio's ocean wave page transitions and "海浪冲刷" holding highlights.
// Stored cleanly in localStorage alongside existing display preferences (motion, view, highlight).

export type WavePalette = 'abyss' | 'teal';
export type WaveDirection = 'bottom-up' | 'left-right' | 'top-down' | 'right-left' | 'auto';
export type WaveRetreatStyle = 'recede' | 'passthrough';
export type WaveScope = 'fullscreen' | 'stage';
export type WavePreset = 'fast' | 'balanced' | 'cinematic';

export type TideView = 'list' | 'cards';
export type TideDirection = 'bottom-up' | 'left-right' | 'top-down' | 'right-left';
/** Three mutually exclusive holding highlight styles: classic cut, classic tide ripples, or WebGL ocean wave. */
export type HighlightStyle = 'cut' | 'tide' | 'wave';

export type TideConfig = {
  palette: WavePalette;
  /** Cardinal surge direction for this view ('list' or 'cards'). */
  direction: TideDirection;
  /** Rising surge speed multiplier (0.4 .. 2.0). */
  riseSpeed: number;
  /** Ebbing retreat speed multiplier (0.4 .. 2.0). */
  ebbSpeed: number;
  /** Lacy seafoam richness (0.4 .. 1.8). */
  foamDensity: number;
  /** Foam web & bubble fineness scale (0.6 .. 1.8). */
  foamScale: number;
  /** Wavefront organic scallop curvature amplitude (0.4 .. 1.8). */
  waveAmp: number;
  /** Water body opacity (0.45 .. 1.0) to balance drama vs. text contrast. */
  opacity: number;
  /** High-tide fill coverage (0.65 .. 1.0). */
  maxLevel: number;
  /** Glistening micro-droplets trailing during ebb. */
  sparkle: boolean;
};

export type TideViewsConfig = {
  list: TideConfig;
  cards: TideConfig;
};

export type WaveConfig = {
  /** Whether the ocean wave page transition is active (false = classic 3-bar diagonal wipe). */
  active: boolean;
  palette: WavePalette;
  direction: WaveDirection;
  retreatStyle: WaveRetreatStyle;
  scope: WaveScope;
  preset: WavePreset;
  durationMs: number;
  foamDensity: number;
  domRefraction: boolean;
  audio: boolean;
  /** Independent list & card configurations for the "海浪冲刷" holding highlight style. */
  tide: TideViewsConfig;
};

export const PRESET_DURATION_MS: Record<WavePreset, number> = {
  fast: 780,
  balanced: 1080,
  cinematic: 1550,
};

/** User-tuned defaults for list rows: lively left-to-right surf with balanced seafoam. */
export const DEFAULT_TIDE_LIST_CONFIG: TideConfig = {
  palette: 'abyss',
  direction: 'left-right',
  riseSpeed: 1.2,
  ebbSpeed: 1.5,
  foamDensity: 0.80,
  foamScale: 0.7,
  waveAmp: 1.0,
  opacity: 0.90,
  maxLevel: 0.96,
  sparkle: true,
};

/** Default card view config: natural bottom-up surf, independently customizable from list view. */
export const DEFAULT_TIDE_CARDS_CONFIG: TideConfig = {
  ...DEFAULT_TIDE_LIST_CONFIG,
  direction: 'bottom-up',
};

export const DEFAULT_TIDE_VIEWS_CONFIG: TideViewsConfig = {
  list: {...DEFAULT_TIDE_LIST_CONFIG},
  cards: {...DEFAULT_TIDE_CARDS_CONFIG},
};

export const DEFAULT_WAVE_CONFIG: WaveConfig = {
  active: false,
  palette: 'abyss',
  direction: 'bottom-up',
  retreatStyle: 'recede',
  scope: 'fullscreen',
  preset: 'balanced',
  durationMs: PRESET_DURATION_MS.balanced,
  foamDensity: 1.08,
  domRefraction: true,
  audio: false,
  tide: {
    list: {...DEFAULT_TIDE_LIST_CONFIG},
    cards: {...DEFAULT_TIDE_CARDS_CONFIG},
  },
};

const STORAGE_KEY = 'folio-wave-config';
const HIGHLIGHT_KEY = 'folio-holdings-highlight';

const configListeners = new Set<(config: WaveConfig) => void>();
const highlightListeners = new Set<(style: HighlightStyle) => void>();
const waveReplayListeners = new Set<() => void>();
const readinessListeners = new Set<() => void>();
type WaveReadiness = 'loading' | 'ready' | 'unavailable';
let readiness: WaveReadiness = 'loading';
const tidePulseListeners = new Set<() => void>();

export function subscribeWaveConfig(fn: (config: WaveConfig) => void): () => void {
  configListeners.add(fn);
  return () => { configListeners.delete(fn); };
}

export function subscribeHighlightStyle(fn: (style: HighlightStyle) => void): () => void {
  highlightListeners.add(fn);
  return () => { highlightListeners.delete(fn); };
}

export function subscribeWaveReplay(fn: () => void): () => void {
  waveReplayListeners.add(fn);
  return () => { waveReplayListeners.delete(fn); };
}

export const waveReadiness = () => readiness;
export function subscribeWaveReadiness(fn: () => void) {
  readinessListeners.add(fn);
  return () => { readinessListeners.delete(fn); };
}
export function setWaveReadiness(next: WaveReadiness) {
  if (readiness === next) return;
  readiness = next;
  for (const fn of readinessListeners) fn();
}

export function requestWaveReplay(): void {
  for (const fn of waveReplayListeners) fn();
}

export function subscribeTidePulse(fn: () => void): () => void {
  tidePulseListeners.add(fn);
  return () => { tidePulseListeners.delete(fn); };
}

export function requestTidePulse(): void {
  for (const fn of tidePulseListeners) fn();
}

export function normalizeHighlightStyle(raw: unknown): HighlightStyle {
  if (raw === 'wave') return 'wave';
  if (raw === 'tide') return 'tide';
  return 'cut';
}

export function loadHighlightStyle(): HighlightStyle {
  try {
    return normalizeHighlightStyle(localStorage.getItem(HIGHLIGHT_KEY));
  } catch {
    return 'cut';
  }
}

export function saveHighlightStyle(style: HighlightStyle): void {
  try {
    localStorage.setItem(HIGHLIGHT_KEY, style);
  } catch {
    // Ignore storage errors in locked-down browser profiles.
  }
  for (const fn of highlightListeners) fn(style);
}

export function normalizeWaveDirection(raw: unknown): WaveDirection | null {
  if (typeof raw !== 'string') return null;
  const v = raw.trim().toLowerCase();
  if (v === 'bottom-up' || v === 'vertical' || v === 'up') return 'bottom-up';
  if (v === 'left-right' || v === 'horizontal' || v === 'right' || v === 'ltr') return 'left-right';
  if (v === 'top-down' || v === 'down') return 'top-down';
  if (v === 'right-left' || v === 'left' || v === 'rtl') return 'right-left';
  if (v === 'auto') return 'auto';
  return null;
}

export function normalizeTideDirection(raw: unknown): TideDirection | null {
  if (typeof raw !== 'string') return null;
  const v = raw.trim().toLowerCase();
  if (v === 'bottom-up' || v === 'vertical' || v === 'up') return 'bottom-up';
  if (v === 'left-right' || v === 'horizontal' || v === 'right' || v === 'ltr') return 'left-right';
  if (v === 'top-down' || v === 'down') return 'top-down';
  if (v === 'right-left' || v === 'left' || v === 'rtl') return 'right-left';
  return null;
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return Boolean(v && typeof v === 'object' && !Array.isArray(v));
}

function clamp(v: unknown, min: number, max: number, fallback: number): number {
  const n = Number(v);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, n));
}

export function normalizeTideConfig(raw: unknown, fallback: TideConfig): TideConfig {
  const src = isRecord(raw) ? raw : {};
  return {
    palette: src.palette === 'teal' || src.palette === 'abyss' ? src.palette : fallback.palette,
    direction: normalizeTideDirection(src.direction) ?? fallback.direction,
    riseSpeed: clamp(src.riseSpeed, 0.4, 2.0, fallback.riseSpeed),
    ebbSpeed: clamp(src.ebbSpeed, 0.4, 2.0, fallback.ebbSpeed),
    foamDensity: clamp(src.foamDensity, 0.4, 1.8, fallback.foamDensity),
    foamScale: clamp(src.foamScale, 0.6, 1.8, fallback.foamScale),
    waveAmp: clamp(src.waveAmp, 0.4, 1.8, fallback.waveAmp),
    opacity: clamp(src.opacity, 0.45, 1.0, fallback.opacity),
    maxLevel: clamp(src.maxLevel, 0.65, 1.0, fallback.maxLevel),
    sparkle: typeof src.sparkle === 'boolean' ? src.sparkle : fallback.sparkle,
  };
}

/** Supports both new `{list, cards}` schema and seamless migration from legacy single-object `tide`. */
export function normalizeTideViews(raw: unknown): TideViewsConfig {
  if (!isRecord(raw)) {
    return {
      list: {...DEFAULT_TIDE_LIST_CONFIG},
      cards: {...DEFAULT_TIDE_CARDS_CONFIG},
    };
  }
  if (isRecord(raw.list) || isRecord(raw.cards)) {
    return {
      list: normalizeTideConfig(raw.list, DEFAULT_TIDE_LIST_CONFIG),
      cards: normalizeTideConfig(raw.cards, DEFAULT_TIDE_CARDS_CONFIG),
    };
  }
  // Legacy flat TideConfig migration: legacy 'adaptive'/'auto' maps to list='left-right', cards='bottom-up'.
  const legacyDir = typeof raw.direction === 'string' ? raw.direction.trim().toLowerCase() : '';
  const isLegacyAdaptive = legacyDir === 'adaptive' || legacyDir === 'auto';
  const listSrc = isLegacyAdaptive ? {...raw, direction: 'left-right'} : raw;
  const cardsSrc = isLegacyAdaptive ? {...raw, direction: 'bottom-up'} : raw;
  return {
    list: normalizeTideConfig(listSrc, DEFAULT_TIDE_LIST_CONFIG),
    cards: normalizeTideConfig(cardsSrc, DEFAULT_TIDE_CARDS_CONFIG),
  };
}

/** Optional URL override helper (e.g. `?wave=0` forces classic wipe; `?wave=teal` previews coastal palette). */
export function parseWaveConfigFromSearch(search: string): Partial<WaveConfig> {
  if (!search) return {};
  const params = new URLSearchParams(search);
  const out: Partial<WaveConfig> = {};
  if (params.has('wave')) {
    const raw = (params.get('wave') ?? '').trim().toLowerCase();
    if (raw === '0' || raw === 'false' || raw === 'off') out.active = false;
    else if (raw === 'teal' || raw === 'coastal') { out.active = true; out.palette = 'teal'; }
    else if (raw === 'abyss') { out.active = true; out.palette = 'abyss'; }
    else if (raw === '1' || raw === 'true' || raw === '') out.active = true;
  }

  const dir = normalizeWaveDirection(params.get('waveDir'));
  if (dir) out.direction = dir;

  const style = (params.get('waveStyle') ?? '').trim().toLowerCase();
  if (style === 'recede' || style === 'passthrough') out.retreatStyle = style;

  const scope = (params.get('waveScope') ?? '').trim().toLowerCase();
  if (scope === 'fullscreen' || scope === 'stage') out.scope = scope;

  const preset = (params.get('waveSpeed') ?? '').trim().toLowerCase();
  if (preset === 'fast' || preset === 'balanced' || preset === 'cinematic') {
    out.preset = preset;
    out.durationMs = PRESET_DURATION_MS[preset];
  }
  return out;
}

export function loadWaveConfig(search: string = typeof location !== 'undefined' ? location.search : ''): WaveConfig {
  let saved: Partial<WaveConfig> = {};
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<WaveConfig>;
      if (parsed && typeof parsed === 'object') {
        saved = {...parsed};
        const normalizedDir = normalizeWaveDirection(parsed.direction);
        if (normalizedDir) saved.direction = normalizedDir;
        else delete saved.direction;
      }
    }
  } catch {
    // Browser storage is optional; fall back to defaults.
  }

  const urlOverrides = parseWaveConfigFromSearch(search);
  const tide = normalizeTideViews(saved.tide);

  const merged: WaveConfig = {
    ...DEFAULT_WAVE_CONFIG,
    ...saved,
    ...urlOverrides,
    tide,
  };
  merged.foamDensity = clamp(merged.foamDensity, 0.4, 1.6, DEFAULT_WAVE_CONFIG.foamDensity);
  if (!Object.hasOwn(PRESET_DURATION_MS, merged.preset)) merged.preset = DEFAULT_WAVE_CONFIG.preset;
  merged.durationMs = clamp(merged.durationMs, 450, 2400, PRESET_DURATION_MS[merged.preset]);
  return merged;
}

export function saveWaveConfig(config: WaveConfig): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
  } catch {
    // Ignore storage errors in locked-down browser profiles.
  }
  for (const fn of configListeners) fn(config);
}
