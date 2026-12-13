// Optional procedural Web Audio ocean surf whoosh (zero audio asset files, muted by default).

let sharedCtx: AudioContext | null = null;
let noiseBuffer: AudioBuffer | null = null;

function ensureAudio(): {ctx: AudioContext; buffer: AudioBuffer} | null {
  try {
    const AudioCtor = window.AudioContext || (window as unknown as {webkitAudioContext?: typeof AudioContext}).webkitAudioContext;
    if (!AudioCtor) return null;
    if (!sharedCtx) sharedCtx = new AudioCtor();
    if (sharedCtx.state === 'suspended') void sharedCtx.resume();
    if (!noiseBuffer) {
      // 2-second pink-ish noise buffer (Paul Kellet's approximation) for natural surf timbre.
      const len = sharedCtx.sampleRate * 2;
      const buf = sharedCtx.createBuffer(1, len, sharedCtx.sampleRate);
      const out = buf.getChannelData(0);
      let b0 = 0, b1 = 0, b2 = 0, b3 = 0, b4 = 0, b5 = 0, b6 = 0;
      for (let i = 0; i < len; i++) {
        const white = Math.random() * 2 - 1;
        b0 = 0.99886 * b0 + white * 0.0555179;
        b1 = 0.99332 * b1 + white * 0.0750759;
        b2 = 0.96900 * b2 + white * 0.1538520;
        b3 = 0.86650 * b3 + white * 0.3104856;
        b4 = 0.55000 * b4 + white * 0.5329522;
        b5 = -0.7616 * b5 - white * 0.0168980;
        out[i] = (b0 + b1 + b2 + b3 + b4 + b5 + b6 + white * 0.5362) * 0.06;
        b6 = white * 0.115926;
      }
      noiseBuffer = buf;
    }
    return {ctx: sharedCtx, buffer: noiseBuffer};
  } catch {
    return null;
  }
}

export function playWaveSurf(durationMs: number): void {
  const audio = ensureAudio();
  if (!audio) return;
  const {ctx, buffer} = audio;
  const now = ctx.currentTime;
  const dur = Math.max(0.55, Math.min(1.8, durationMs / 1000));

  const src = ctx.createBufferSource();
  src.buffer = buffer;

  const filter = ctx.createBiquadFilter();
  filter.type = 'bandpass';
  filter.Q.setValueAtTime(0.85, now);
  filter.frequency.setValueAtTime(240, now);
  filter.frequency.exponentialRampToValueAtTime(1250, now + dur * 0.34);
  filter.frequency.exponentialRampToValueAtTime(340, now + dur * 0.95);

  const gain = ctx.createGain();
  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.linearRampToValueAtTime(0.22, now + dur * 0.28);
  gain.gain.exponentialRampToValueAtTime(0.07, now + dur * 0.68);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + dur);

  src.connect(filter);
  filter.connect(gain);
  gain.connect(ctx.destination);
  src.start(now);
  src.stop(now + dur + 0.04);
}
