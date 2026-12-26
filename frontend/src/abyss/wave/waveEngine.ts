// WebGL1 ocean wave transition renderer + interruptible phase state machine.
// Zero rAF / GPU cost when idle; falls back gracefully if WebGL is unavailable.

import {prepareScene, renderPath, sceneScale, setWaveBusy, type RenderPath} from '../sceneGl';
import {loadDroplets} from './loadDroplets';
import {WAVE_FRAG, WAVE_VERT} from './waveShader';
import type {WaveConfig} from './waveFlag';
import {playWaveSurf} from './waveAudio';
import {WaveFrameClock, WaveTransitionMachine, type WaveDirMode, type WaveFrameState} from './waveMachine';

export {computeWaveFrameMetrics, WAVE_MIDPOINT, WaveTransitionMachine, type WaveDirMode, type WaveFrameState} from './waveMachine';

type UniformName = 'uRes' | 'uProgress' | 'uTime' | 'uSeed' | 'uDirMode' | 'uPassThrough' | 'uFoamDensity' | 'uPalette' | 'uDroplets';

export class WaveRenderer {
  private gl: WebGLRenderingContext | null = null;
  private loc = {} as Record<UniformName, WebGLUniformLocation | null>;
  private dropletTex: WebGLTexture | null = null;
  private buffer: WebGLBuffer | null = null;
  private path: RenderPath = 'native';
  private release?: () => void;
  private width = 1;
  private height = 1;
  private readonly unavailable = () => {
    if (this.disposed) return;
    this.gl = null;
    this.abort(true);
    this.onReady('unavailable');
  };
  private raf = 0;
  private warmupRaf = 0;
  private disposed = false;
  private readonly machine = new WaveTransitionMachine();
  private readonly clock = new WaveFrameClock();
  private config: WaveConfig;
  private onFrame?: (state: WaveFrameState) => void;
  private readonly onVisibility = () => {
    if (document.hidden && this.machine.isRunning) {
      // Flush commit immediately when tab backgrounds so navigation never stalls.
      this.machine.abort(true);
      this.stopLoop();
      this.clearCanvas();
      this.onFrame?.({progress: 1, refractionScale: 0, dropletSlideY: 0, running: false});
    }
  };

  constructor(private canvas: HTMLCanvasElement, initialConfig: WaveConfig, private onReady: (path: RenderPath | 'unavailable') => void, onFrame?: (state: WaveFrameState) => void) {
    this.config = initialConfig;
    this.onFrame = onFrame;
    this.canvas.addEventListener('webglcontextlost', this.unavailable);
    this.initGl();
    document.addEventListener('visibilitychange', this.onVisibility);
  }

  setConfig(config: WaveConfig): void {
    this.config = config;
  }

  private initGl(): void {
    try {
      const gl = this.canvas.getContext('webgl', {
        antialias: false,
        depth: false,
        stencil: false,
        alpha: true,
        premultipliedAlpha: true,
        powerPreference: 'low-power',
      });
      if (!gl) return this.unavailable();
      this.path = renderPath(gl);
      const maps = loadDroplets();
      this.release = prepareScene(gl, WAVE_VERT, WAVE_FRAG, (prog) => {
        this.buffer = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
        const aPos = gl.getAttribLocation(prog, 'aPos');
        gl.enableVertexAttribArray(aPos);
        gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

        const names: UniformName[] = ['uRes', 'uProgress', 'uTime', 'uSeed', 'uDirMode', 'uPassThrough', 'uFoamDensity', 'uPalette', 'uDroplets'];
        for (const n of names) this.loc[n] = gl.getUniformLocation(prog, n);

        const tex = gl.createTexture();
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, 0);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.uniform1i(this.loc.uDroplets, 0);
        this.dropletTex = tex;
        this.gl = gl;
        void maps.then(({width, height, glData}) => {
          if (this.gl !== gl || this.disposed) return;
          gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, glData);
          // Exercise both surf and droplets before exposing the interceptor.
          this.resize();
          this.drawFrame(0.58, performance.now());
          gl.flush();
          this.warmupRaf = requestAnimationFrame(() => {
            this.warmupRaf = 0;
            if (!this.gl) return;
            if (!this.machine.isRunning) this.clearCanvas();
            this.onReady(this.path);
          });
        }).catch(this.unavailable);
      }, this.unavailable);
    } catch {
      this.unavailable();
    }
  }

  /** Start or seamlessly redirect a wave transition. Falls back synchronously if WebGL unavailable. */
  trigger(dirMode: WaveDirMode, onMidpointCommit?: () => void): boolean {
    if (!this.gl) {
      onMidpointCommit?.();
      return false;
    }
    const now = performance.now();
    const start = this.machine.isRunning ? this.clock.tick(now) : this.clock.start(now);
    this.machine.trigger(start, this.config.durationMs, dirMode, onMidpointCommit);
    if (this.config.audio) playWaveSurf(this.config.durationMs);
    setWaveBusy(true);
    this.canvas.classList.add('is-active');
    if (!this.raf) {
      this.raf = requestAnimationFrame(this.loop);
    }
    return true;
  }

  private clearCanvas(): void {
    const gl = this.gl;
    this.canvas.classList.remove('is-active');
    if (!gl) return;
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
  }

  private stopLoop(): void {
    setWaveBusy(false);
    if (this.raf) {
      cancelAnimationFrame(this.raf);
      this.raf = 0;
    }
  }

  resize(): void {
    if (!this.gl) return;
    const rect = this.canvas.getBoundingClientRect();
    const width = rect.width || innerWidth;
    const height = rect.height || innerHeight;
    const preferred = Math.min(1.25, Math.max(0.75, (window.devicePixelRatio || 1) * 0.8));
    const scale = sceneScale(this.path, 'wave', width, height, preferred);
    this.width = Math.max(1, Math.round(width * scale));
    this.height = Math.max(1, Math.round(height * scale));
    if (this.canvas.width !== this.width) this.canvas.width = this.width;
    if (this.canvas.height !== this.height) this.canvas.height = this.height;
  }

  private drawFrame(progress: number, nowMs: number): void {
    const gl = this.gl;
    if (!gl) return;
    const w = this.width, h = this.height;
    gl.viewport(0, 0, w, h);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.uniform2f(this.loc.uRes, w, h);
    gl.uniform1f(this.loc.uProgress, progress);
    gl.uniform1f(this.loc.uTime, nowMs * 0.001);
    gl.uniform1f(this.loc.uSeed, this.machine.currentSeed);
    gl.uniform1f(this.loc.uDirMode, this.machine.currentDirMode);
    gl.uniform1f(this.loc.uPassThrough, this.config.retreatStyle === 'passthrough' ? 1.0 : 0.0);
    gl.uniform1f(this.loc.uFoamDensity, this.config.foamDensity);
    gl.uniform1f(this.loc.uPalette, this.config.palette === 'teal' ? 1.0 : 0.0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  private loop = (timestamp: number) => {
    const nowMs = this.clock.tick(timestamp);
    const state = this.machine.step(nowMs);
    this.onFrame?.(state);
    if (!state.running) {
      this.raf = 0;
      setWaveBusy(false);
      this.clearCanvas();
      return;
    }
    this.drawFrame(state.progress, nowMs);
    this.raf = requestAnimationFrame(this.loop);
  };

  /** Halt immediately (e.g., when user turns off 动态视觉 mid-wave). */
  abort(flushCommit = true): void {
    this.stopLoop();
    this.machine.abort(flushCommit);
    this.clearCanvas();
    this.onFrame?.({progress: 1, refractionScale: 0, dropletSlideY: 0, running: false});
  }

  destroy(): void {
    this.disposed = true;
    cancelAnimationFrame(this.warmupRaf);
    this.warmupRaf = 0;
    this.abort(true);
    document.removeEventListener('visibilitychange', this.onVisibility);
    this.canvas.removeEventListener('webglcontextlost', this.unavailable);
    this.gl?.deleteBuffer(this.buffer);
    this.release?.();
    if (this.gl && this.dropletTex) {
      this.gl.deleteTexture(this.dropletTex);
      this.dropletTex = null;
    }
    this.gl = null;
  }
}
