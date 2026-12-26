// Headless, DOM-free transition state machine & refraction phase curve for the ocean wave effect.
// Separated from WebGL code so it can be unit-tested directly under Node `--experimental-strip-types`.

export type WaveDirMode = 0 | 1 | 2 | 3;

export type WaveFrameState = {
  /** Normalized transition progress [0, 1]. */
  progress: number;
  /** SVG displacement filter scale (px) synced with glass droplets. */
  refractionScale: number;
  /** Downward gravity shift in normalized [0, 1] viewport height. */
  dropletSlideY: number;
  /** True while the transition is actively animating. */
  running: boolean;
};

/** Opaque wave peak instant at which the underlying DOM page swaps cleanly with zero flicker. */
export const WAVE_MIDPOINT = 0.38;

/** Keep a cold layout/paint from skipping the whole crest or retreat. Recover
 * at up to 1.25x on subsequent frames, with at most 80ms of outstanding lag. */
export class WaveFrameClock {
  private last = 0;
  private lag = 0;

  start(now: number) {
    this.last = now;
    this.lag = 0;
    return now;
  }

  tick(now: number) {
    // rAF timestamps can precede a click handled within the same frame.
    const delta = Math.max(0, now - this.last);
    this.last += delta;
    this.lag = delta > 50
      ? Math.min(80, this.lag + delta - 32)
      : Math.max(0, this.lag - delta * 0.25);
    return this.last - this.lag;
  }
}

/**
 * Pure helper computing synchronized live-DOM refraction strength from transition progress.
 */
export function computeWaveFrameMetrics(progress: number): {refractionScale: number; dropletSlideY: number} {
  const p = Math.max(0, Math.min(1, progress));
  if (p < 0.45) {
    return {refractionScale: 0, dropletSlideY: 0};
  }
  const drainT = Math.max(0, Math.min(1, (p - 0.48) / 0.52));
  const dropletSlideY = 0.018 * Math.pow(drainT, 1.55);

  const rise = Math.max(0, Math.min(1, (p - 0.46) / 0.14));
  const fall = 1 - Math.max(0, Math.min(1, (p - 0.64) / 0.36));
  const easeFall = fall * fall * (3 - 2 * fall);
  const refractionScale = 15 * rise * easeFall;
  return {refractionScale, dropletSlideY};
}

/**
 * Interruptible transition controller:
 * - Page commit fires once at the opaque wave peak (`WAVE_MIDPOINT = 0.38`).
 * - Rapid clicks BEFORE midpoint swap the pending commit seamlessly on the same rising wave.
 * - Rapid clicks AFTER midpoint smoothly re-surge into a fresh wave for the latest page.
 */
export class WaveTransitionMachine {
  private active = false;
  private startMs = 0;
  private durationMs = 1080;
  private committed = false;
  private pendingCommit: (() => void) | null = null;
  private seed = 0.17;
  private dirMode: WaveDirMode = 0;

  get isRunning() { return this.active; }
  get currentSeed() { return this.seed; }
  get currentDirMode() { return this.dirMode; }

  trigger(nowMs: number, durationMs: number, dirMode: WaveDirMode, onMidpointCommit?: () => void): void {
    // An in-place settings preview must never supersede an in-flight navigation.
    if (!onMidpointCommit && this.active) return;
    this.durationMs = Math.max(350, durationMs);
    this.dirMode = dirMode;

    if (this.active && !this.committed) {
      this.pendingCommit = onMidpointCommit ?? null;
      return;
    }

    const jumpStart = this.active && this.committed ? this.durationMs * 0.06 : 0;
    this.active = true;
    this.committed = false;
    this.pendingCommit = onMidpointCommit ?? null;
    this.startMs = nowMs - jumpStart;
    this.seed = (this.seed + 0.3719) % 1;
  }

  step(nowMs: number): WaveFrameState {
    if (!this.active) {
      return {progress: 0, refractionScale: 0, dropletSlideY: 0, running: false};
    }
    const elapsed = Math.max(0, nowMs - this.startMs);
    const progress = Math.min(1, elapsed / this.durationMs);

    if (!this.committed && progress >= WAVE_MIDPOINT) {
      this.committed = true;
      const fn = this.pendingCommit;
      this.pendingCommit = null;
      fn?.();
    }

    if (progress >= 1) {
      this.active = false;
      return {progress: 1, refractionScale: 0, dropletSlideY: 0, running: false};
    }

    const {refractionScale, dropletSlideY} = computeWaveFrameMetrics(progress);
    return {progress, refractionScale, dropletSlideY, running: true};
  }

  abort(flushCommit = true): void {
    const fn = this.pendingCommit;
    this.pendingCommit = null;
    this.active = false;
    this.committed = true;
    if (flushCommit) fn?.();
  }
}
