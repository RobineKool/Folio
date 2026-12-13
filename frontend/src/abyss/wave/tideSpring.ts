// Pure continuous tide physics for holding hover rise (涨潮) & leave ebb (退潮).
// Supports user-tunable riseSpeed and ebbSpeed multipliers without DOM dependencies.

export type TideBodyState = {
  /** Tide coverage [0 = completely dry/ebbed, 1 = full high tide]. */
  level: number;
  /** Signed flow speed: > 0 surging in (涨潮), ~0 lapping at peak, < 0 ebbing out (退潮). */
  velocity: number;
  /** Residual wet film [0..1] lingering briefly after ebb for delicate sparkle dissipation. */
  wetness: number;
  /** Target state: 1 while hovered, 0 when pointer leaves. */
  target: 0 | 1;
};

export type TideDynamics = {
  riseSpeed?: number;
  ebbSpeed?: number;
};

export function createTideBody(): TideBodyState {
  return {level: 0, velocity: 0, wetness: 0, target: 0};
}

/**
 * Advance one holding tide by `dtSec` (clamped for tab-resume stability).
 * Asymmetric ocean dynamics:
 * - Rising tide (target = 1): crisp, lively surge scaled by `riseSpeed`
 * - Ebbing tide (target = 0): smooth gravity pull-back scaled by `ebbSpeed`
 * - Interruptible at any instant: reverses smoothly from current shoreline without jumps.
 */
export function stepTideBody(state: TideBodyState, dtSec: number, dynamics?: TideDynamics): boolean {
  const dt = Math.max(0.001, Math.min(0.05, dtSec));
  const riseMult = Math.max(0.4, Math.min(2.0, dynamics?.riseSpeed ?? 1.0));
  const ebbMult = Math.max(0.4, Math.min(2.0, dynamics?.ebbSpeed ?? 1.0));
  const prev = state.level;

  if (state.target === 1) {
    const rate = 5.4 * riseMult;
    state.level += (1 - state.level) * (1 - Math.exp(-rate * dt));
    if (state.level > 0.996) state.level = 1;
    state.wetness = Math.min(1, Math.max(state.wetness, state.level));
  } else {
    const rate = 3.8 * ebbMult;
    state.level += (0 - state.level) * (1 - Math.exp(-rate * dt));
    if (state.level < 0.004) state.level = 0;
    const wetRate = 2.6 * ebbMult;
    state.wetness += (state.level - state.wetness) * (1 - Math.exp(-wetRate * dt));
    if (state.level === 0 && state.wetness < 0.005) state.wetness = 0;
  }

  const instantVel = (state.level - prev) / dt;
  state.velocity += (instantVel - state.velocity) * Math.min(1, dt * 14);
  if (state.level === 0 && state.target === 0 && Math.abs(state.velocity) < 0.02) {
    state.velocity = 0;
  }

  return state.target === 1 || state.level > 0 || state.wetness > 0;
}

/** Deterministic [0, 1) hash from a holding ID so neighboring rows/cards have distinct wave shapes. */
export function holdingWaveSeed(id: string): number {
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) {
    h ^= id.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 10000) / 10000;
}
