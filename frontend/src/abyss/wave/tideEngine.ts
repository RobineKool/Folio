// Single shared offscreen WebGL1 pool rendering real-time rising/ebbing isotropic ocean tides
// onto any number of holding rows and cards via lightweight 2D canvas blits.
// Guarantees: max 1 WebGL context regardless of portfolio size, 0 CPU/GPU cost when idle.

import {createTideBody, stepTideBody, type TideBodyState} from './tideSpring';
import {TIDE_FRAG, TIDE_VERT} from './tideShader';
import {loadWaveConfig, subscribeWaveConfig, type TideDirection, type WaveConfig} from './waveFlag';

type TideUniform =
  | 'uRes'
  | 'uCssSize'
  | 'uLevel'
  | 'uVelocity'
  | 'uWetness'
  | 'uTime'
  | 'uSeed'
  | 'uDirMode'
  | 'uPalette'
  | 'uFoamDensity'
  | 'uFoamScale'
  | 'uWaveAmp'
  | 'uOpacity'
  | 'uMaxLevel'
  | 'uSparkle';

type RegisteredTide = {
  id: string;
  canvas: HTMLCanvasElement;
  ctx2d: CanvasRenderingContext2D | null;
  view: 'list' | 'cards';
  seed: number;
  body: TideBodyState;
  active: boolean;
  onLevel?: (level: number) => void;
};

export function resolveTideDirMode(dir: TideDirection): 0 | 1 | 2 | 3 {
  if (dir === 'bottom-up') return 0;
  if (dir === 'top-down') return 1;
  if (dir === 'left-right') return 2;
  return 3;
}

class HoldingTidePool {
  private offscreen: HTMLCanvasElement | null = null;
  private gl: WebGLRenderingContext | null = null;
  private loc = {} as Record<TideUniform, WebGLUniformLocation | null>;
  private initTried = false;
  private items = new Map<string, RegisteredTide>();
  private raf = 0;
  private lastTs = 0;
  private config: WaveConfig = loadWaveConfig();
  private unsubConfig: (() => void) | null = null;
  private readonly onVisibility = () => {
    if (document.hidden) {
      this.stopLoop();
    } else {
      for (const item of this.items.values()) {
        if (item.active || item.body.target === 1 || item.body.level > 0) {
          item.active = true;
          this.startLoop();
          break;
        }
      }
    }
  };

  private ensureInit(): boolean {
    if (this.initTried) return this.gl !== null;
    this.initTried = true;
    try {
      const offscreen = document.createElement('canvas');
      offscreen.width = 560;
      offscreen.height = 360;
      const gl = offscreen.getContext('webgl', {
        antialias: false,
        depth: false,
        stencil: false,
        alpha: true,
        premultipliedAlpha: true,
        preserveDrawingBuffer: true,
        powerPreference: 'low-power',
      });
      if (!gl) return false;
      const prog = gl.createProgram();
      if (!prog) return false;
      gl.attachShader(prog, this.compile(gl, gl.VERTEX_SHADER, TIDE_VERT));
      gl.attachShader(prog, this.compile(gl, gl.FRAGMENT_SHADER, TIDE_FRAG));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
        throw new Error(gl.getProgramInfoLog(prog) || 'tide shader link failed');
      }
      gl.useProgram(prog);
      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      const aPos = gl.getAttribLocation(prog, 'aPos');
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

      const names: TideUniform[] = [
        'uRes', 'uCssSize', 'uLevel', 'uVelocity', 'uWetness', 'uTime', 'uSeed',
        'uDirMode', 'uPalette', 'uFoamDensity', 'uFoamScale', 'uWaveAmp', 'uOpacity', 'uMaxLevel', 'uSparkle',
      ];
      for (const n of names) this.loc[n] = gl.getUniformLocation(prog, n);

      this.offscreen = offscreen;
      this.gl = gl;
      this.config = loadWaveConfig();
      this.unsubConfig = subscribeWaveConfig((next) => {
        this.config = next;
        // Re-wake loop immediately if any item is active or preview-locked so slider edits reflect at 60fps.
        for (const item of this.items.values()) {
          if (item.active || item.body.level > 0 || item.body.target === 1) {
            this.startLoop();
            break;
          }
        }
      });
      document.addEventListener('visibilitychange', this.onVisibility);
      return true;
    } catch {
      this.gl = null;
      return false;
    }
  }

  private compile(gl: WebGLRenderingContext, type: number, src: string): WebGLShader {
    const s = gl.createShader(type);
    if (!s) throw new Error('createShader failed');
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      throw new Error(gl.getShaderInfoLog(s) || 'tide shader compile failed');
    }
    return s;
  }

  get ok(): boolean {
    return this.ensureInit();
  }

  register(id: string, canvas: HTMLCanvasElement, view: 'list' | 'cards', seed: number, onLevel?: (level: number) => void): boolean {
    if (!this.ensureInit()) return false;
    const existing = this.items.get(id);
    const body = existing ? existing.body : createTideBody();
    const ctx2d = canvas.getContext('2d');
    this.items.set(id, {id, canvas, ctx2d, view, seed, body, active: existing?.active ?? false, onLevel});
    return true;
  }

  update(id: string, hovered: boolean, view: 'list' | 'cards'): void {
    const item = this.items.get(id);
    if (!item) return;
    item.view = view;
    const nextTarget: 0 | 1 = hovered ? 1 : 0;
    if (item.body.target === nextTarget && !nextTarget && !item.active) return;
    item.body.target = nextTarget;
    if (nextTarget === 1 || item.body.level > 0 || item.body.wetness > 0) {
      item.active = true;
      this.startLoop();
    }
  }

  /** Pulse a gentle surge -> ebb preview on one item (used by the HUD replay button). */
  pulse(id: string): void {
    const item = this.items.get(id);
    if (!item) return;
    item.body.level = 0.02;
    item.body.velocity = 1.6;
    item.body.wetness = 0.02;
    item.body.target = 1;
    item.active = true;
    this.startLoop();
    const itemTide = this.config.tide[item.view];
    const holdMs = Math.round(540 / Math.max(0.4, itemTide.riseSpeed));
    window.setTimeout(() => {
      const latest = this.items.get(id);
      if (latest) latest.body.target = 0;
    }, holdMs);
  }

  unregister(id: string): void {
    const item = this.items.get(id);
    if (item?.ctx2d) {
      item.ctx2d.clearRect(0, 0, item.canvas.width, item.canvas.height);
    }
    this.items.delete(id);
    if (this.items.size === 0) this.stopLoop();
  }

  private startLoop(): void {
    if (this.raf || !this.gl) return;
    this.lastTs = performance.now();
    this.raf = requestAnimationFrame(this.loop);
  }

  private stopLoop(): void {
    if (this.raf) {
      cancelAnimationFrame(this.raf);
      this.raf = 0;
    }
  }

  private renderItem(item: RegisteredTide, nowSec: number): void {
    const gl = this.gl;
    const offscreen = this.offscreen;
    const ctx2d = item.ctx2d;
    if (!gl || !offscreen || !ctx2d) return;

    const rect = item.canvas.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return;

    const dpr = Math.min(1.5, window.devicePixelRatio || 1);
    const scale = dpr * 0.85;
    const w = Math.max(32, Math.min(680, Math.round(rect.width * scale)));
    const h = Math.max(24, Math.min(420, Math.round(rect.height * scale)));

    if (item.canvas.width !== w || item.canvas.height !== h) {
      item.canvas.width = w;
      item.canvas.height = h;
    }
    if (offscreen.width < w || offscreen.height < h) {
      offscreen.width = Math.max(offscreen.width, w);
      offscreen.height = Math.max(offscreen.height, h);
    }

    const tide = this.config.tide[item.view];
    const dirMode = resolveTideDirMode(tide.direction);

    gl.viewport(0, 0, w, h);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.uniform2f(this.loc.uRes, w, h);
    gl.uniform2f(this.loc.uCssSize, rect.width, rect.height);
    gl.uniform1f(this.loc.uLevel, item.body.level);
    gl.uniform1f(this.loc.uVelocity, item.body.velocity);
    gl.uniform1f(this.loc.uWetness, item.body.wetness);
    gl.uniform1f(this.loc.uTime, nowSec);
    gl.uniform1f(this.loc.uSeed, item.seed);
    gl.uniform1f(this.loc.uDirMode, dirMode);
    gl.uniform1f(this.loc.uPalette, tide.palette === 'teal' ? 1.0 : 0.0);
    gl.uniform1f(this.loc.uFoamDensity, tide.foamDensity);
    gl.uniform1f(this.loc.uFoamScale, tide.foamScale);
    gl.uniform1f(this.loc.uWaveAmp, tide.waveAmp);
    gl.uniform1f(this.loc.uOpacity, tide.opacity);
    gl.uniform1f(this.loc.uMaxLevel, tide.maxLevel);
    gl.uniform1f(this.loc.uSparkle, tide.sparkle ? 1.0 : 0.0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    ctx2d.clearRect(0, 0, w, h);
    ctx2d.drawImage(offscreen, 0, offscreen.height - h, w, h, 0, 0, w, h);
  }

  private loop = (ts: number) => {
    const dtSec = Math.max(0.001, (ts - this.lastTs) / 1000);
    this.lastTs = ts;
    const nowSec = ts * 0.001;
    let anyActive = false;

    for (const item of this.items.values()) {
      if (!item.active) continue;
      const itemTide = this.config.tide[item.view];
      const keepGoing = stepTideBody(item.body, dtSec, {riseSpeed: itemTide.riseSpeed, ebbSpeed: itemTide.ebbSpeed});
      item.onLevel?.(item.body.level);
      if (!keepGoing) {
        item.active = false;
        if (item.ctx2d) item.ctx2d.clearRect(0, 0, item.canvas.width, item.canvas.height);
        continue;
      }
      this.renderItem(item, nowSec);
      anyActive = true;
    }

    if (anyActive && !document.hidden) {
      this.raf = requestAnimationFrame(this.loop);
    } else {
      this.raf = 0;
    }
  };

  destroy(): void {
    this.stopLoop();
    this.unsubConfig?.();
    this.unsubConfig = null;
    document.removeEventListener('visibilitychange', this.onVisibility);
    this.items.clear();
    this.gl = null;
    this.offscreen = null;
    this.initTried = false;
  }
}

export const holdingTidePool = new HoldingTidePool();
