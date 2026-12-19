export type MotionPreference = 'auto' | 'full' | 'light';

export function readMotionPreference(saved: string | null): MotionPreference {
  return saved === 'full' || saved === 'light' ? saved : 'auto';
}

type DeviceHints = {deviceMemory?: number; hardwareConcurrency?: number};

// These are approximate browser hints. Do not probe WebGL to choose a mode:
// creating the context itself can stall the first frames on a slow renderer.
export function shouldUseLightEffects(preference: MotionPreference, hints: DeviceHints): boolean {
  if (preference !== 'auto') return preference === 'light';
  const {deviceMemory: memory = 0, hardwareConcurrency: threads = 0} = hints;
  return memory > 0 && memory <= 4 && threads > 0 && threads <= 4;
}
