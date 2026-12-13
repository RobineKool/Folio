// WebGL1 ocean wave transition renderer + interruptible phase state machine.
// Zero rAF / GPU cost when idle; falls back gracefully if WebGL is unavailable.

import {buildDropletTextures, type DropletTextureBundle} from './dropletMap';
import {WAVE_FRAG, WAVE_VERT} from './waveShader';
import type {WaveConfig} from './waveFlag';
import {playWaveSurf} from './waveAudio';
import {WaveTransitionMachine, type WaveDirMode, type WaveFrameState} from './waveMachine';

export {computeWaveFrameMetrics, WAVE_MIDPOINT, WaveTransitionMachine, type WaveDirMode, type WaveFrameState} from './waveMachine';

type UniformName = 'uRes' | 'uProgress' | 'uTime' | 'uSeed' | 'uDirMode' | 'uPassThrough' | 'uFoamDensity' | 'uPalette' | 'uDroplets';

export class WaveRenderer {
  private gl: WebGLRenderingContext | null = null;
  private loc = {} as Record<UniformName, WebGLUniformLocation | null>;
  private dropletTex: WebGLTexture | null = null;
  private droplets: DropletTextureBundle | null = null;
  private raf = 0;
  private readonly machine = new WaveTransitionMachine();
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

  constructor(private canvas: HTMLCanvasElement, initialConfig: WaveConfig, onFrame?: (state: WaveFrameState) => void) {
    this.config = initialConfig;
    this.onFrame = onFrame;
    this.initGl();
    document.addEventListener('visibilitychange', this.onVisibility);
  }

  get ok(): boolean { return this.gl !== null; }
  get svgNormalUrl(): string { return this.droplets?.svgNormalUrl ?? ''; }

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
      if (!gl) return;
      const prog = gl.createProgram();
      if (!prog) return;
      gl.attachShader(prog, this.compile(gl, gl.VERTEX_SHADER, WAVE_VERT));
      gl.attachShader(prog, this.compile(gl, gl.FRAGMENT_SHADER, WAVE_FRAG));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
        throw new Error(gl.getProgramInfoLog(prog) || 'wave shader link failed');
      }
      gl.useProgram(prog);
      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      const aPos = gl.getAttribLocation(prog, 'aPos');
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

      const names: UniformName[] = ['uRes', 'uProgress', 'uTime', 'uSeed', 'uDirMode', 'uPassThrough', 'uFoamDensity', 'uPalette', 'uDroplets'];
      for (const n of names) this.loc[n] = gl.getUniformLocation(prog, n);

      this.droplets = buildDropletTextures();
      const tex = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, 0);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, this.droplets.webglCanvas);
      gl.uniform1i(this.loc.uDroplets, 0);
      this.dropletTex = tex;
      this.gl = gl;
      this.clearCanvas();
    } catch {
      this.gl = null;
    }
  }

  private compile(gl: WebGLRenderingContext, type: number, src: string): WebGLShader {
    const shader = gl.createShader(type);
    if (!shader) throw new Error('createShader failed');
    gl.shaderSource(shader, src);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      throw new Error(gl.getShaderInfoLog(shader) || 'wave shader compile failed');
    }
    return shader;
  }

  /** Start or seamlessly redirect a wave transition. Falls back synchronously if WebGL unavailable. */
  trigger(dirMode: WaveDirMode, onMidpointCommit?: () => void): boolean {
    if (!this.gl) {
      onMidpointCommit?.();
      return false;
    }
    const now = performance.now();
    this.machine.trigger(now, this.config.durationMs, dirMode, onMidpointCommit);
    if (this.config.audio) playWaveSurf(this.config.durationMs);
    this.canvas.classList.add('is-active');
    if (!this.raf) {
      this.raf = requestAnimationFrame(this.loop);
    }
    return true;
  }

  private clearCanvas(): void {
    const gl = this.gl;
    if (!gl) return;
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    this.canvas.classList.remove('is-active');
  }

  private stopLoop(): void {
    if (this.raf) {
      cancelAnimationFrame(this.raf);
      this.raf = 0;
    }
  }

  private drawFrame(progress: number, nowMs: number): void {
    const gl = this.gl;
    if (!gl) return;
    const rect = this.canvas.getBoundingClientRect();
    const scale = Math.min(1.25, Math.max(0.75, (window.devicePixelRatio || 1) * 0.8));
    const w = Math.max(1, Math.round((rect.width || innerWidth) * scale));
    const h = Math.max(1, Math.round((rect.height || innerHeight) * scale));
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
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

  private loop = (nowMs: number) => {
    const state = this.machine.step(nowMs);
    this.onFrame?.(state);
    if (!state.running) {
      this.raf = 0;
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
    this.abort(true);
    document.removeEventListener('visibilitychange', this.onVisibility);
    if (this.gl && this.dropletTex) {
      this.gl.deleteTexture(this.dropletTex);
      this.dropletTex = null;
    }
    this.gl = null;
  }
}
