// Deep-sea backdrop: one full-screen fragment shader (moving Voronoi seams + value-noise warp).
// Original code, no third-party shader source. Renders at up to half resolution, caps at 30 fps and
// pauses when the tab is hidden or motion is off. Without WebGL the page uses a CSS gradient.
import {isWaveBusy, oceanInterval, prepareScene, renderPath, sceneScale, type RenderPath} from './sceneGl';

const VERT = 'attribute vec2 aPos;void main(){gl_Position=vec4(aPos,0.0,1.0);}';
const FRAG = `
precision highp float;
uniform vec2 uRes;
uniform float uScale;
uniform float uTime;
uniform float uDepth;
uniform float uDive;
uniform float uBright;

float hash(vec2 p) { p = fract(p * vec2(234.34, 435.345)); p += dot(p, p + 34.23); return fract(p.x * p.y); }
vec2 hash2(vec2 p) { float a = hash(p); return vec2(a, hash(p + a + 19.19)); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x), u.y);
}
float fbm(vec2 p) {
  float s = 0.0, a = 0.5;
  mat2 m = mat2(1.6, 1.2, -1.2, 1.6);
  for (int i = 0; i < 4; i++) { s += a * noise(p); p = m * p; a *= 0.5; }
  return s;
}
float seam(vec2 x, float t) {
  vec2 n = floor(x), f = fract(x);
  float d1 = 9.0, d2 = 9.0;
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      vec2 g = vec2(float(i), float(j));
      vec2 o = 0.5 + 0.42 * sin(t + 6.2831853 * hash2(n + g));
      vec2 r = g + o - f;
      float d = dot(r, r);
      if (d < d1) { d2 = d1; d1 = d; } else if (d < d2) { d2 = d; }
    }
  }
  return sqrt(d2) - sqrt(d1);
}
float caustic(vec2 p, float t, float aa) {
  vec2 w = vec2(fbm(p * 0.5 + vec2(t * 0.05, 1.3)), fbm(p * 0.5 + vec2(4.1, -t * 0.04)));
  p += (w - 0.5) * 1.8;
  float a = 1.0 - smoothstep(0.0, 0.08 * aa, seam(p, t * 0.6));
  float b = 1.0 - smoothstep(0.0, 0.055 * aa, seam(p * 1.8 + 2.7, t * 0.75 + 1.9));
  return a * a * 0.8 + b * b * 0.45 + a * b * 0.5;
}
void main() {
  vec2 css = uRes / uScale;
  vec2 px = vec2(gl_FragCoord.x, uRes.y - gl_FragCoord.y) / uScale;
  vec2 uv = px / css;
  float depth = uv.y * 0.92 + (uv.x - 0.5) * 0.10 + uDive;
  vec3 surf  = mix(vec3(0.20, 0.52, 0.98), vec3(0.10, 0.31, 0.84), uDepth);
  vec3 mid   = mix(vec3(0.08, 0.27, 0.93), vec3(0.05, 0.16, 0.60), uDepth);
  vec3 deep  = mix(vec3(0.05, 0.14, 0.70), vec3(0.028, 0.075, 0.33), uDepth);
  vec3 abyss = mix(vec3(0.03, 0.07, 0.33), vec3(0.015, 0.032, 0.15), uDepth);
  vec3 col = mix(surf, mid, smoothstep(-0.05, 0.42, depth));
  col = mix(col, deep, smoothstep(0.3, 0.9, depth));
  col = mix(col, abyss, smoothstep(0.8, 1.35, depth));
  vec2 q = (px + vec2(0.0, uDive * 900.0)) / 240.0;
  float swell = fbm(q * 0.38 + vec2(uTime * 0.03, -uTime * 0.022));
  col *= 0.86 + 0.3 * smoothstep(0.25, 0.8, swell);
  float reach = 1.0 - smoothstep(0.05, 1.05, depth);
  float patches = smoothstep(0.32, 0.72, fbm(q * 0.42 + 9.0 + uTime * 0.012));
  float aa = max(1.0, 0.45 / max(uScale, 0.1));
  float c = caustic(q * 1.55, uTime * 0.9, aa);
  col = mix(col, vec3(0.72, 0.94, 1.0), c * (0.2 + 0.12 * (1.0 - uDepth)) * patches * reach * uBright);
  float along = dot(px, normalize(vec2(0.92, 0.39)));
  float sh = fbm(vec2(along * 0.0042 + uTime * 0.028, uTime * 0.012));
  float shafts = smoothstep(0.5, 0.82, sh) * (1.0 - smoothstep(-0.1, 0.85, depth));
  col += vec3(0.42, 0.80, 1.0) * shafts * (0.15 + 0.1 * (1.0 - uDepth)) * uBright;
  vec2 g = px / 64.0 + vec2(uTime * 0.04, -uTime * 0.18);
  vec2 id = floor(g);
  vec2 f = fract(g) - 0.5;
  vec2 o = (hash2(id) - 0.5) * 0.6;
  float snow = smoothstep(0.07 * aa, 0.0, length(f - o)) * step(0.86, hash(id + 4.7));
  col += vec3(0.55, 0.82, 1.0) * snow * 0.28 * (1.0 - 0.6 * clamp(depth, 0.0, 1.0));
  vec2 d = uv - 0.5;
  col *= 1.0 - 0.42 * smoothstep(0.12, 0.62, dot(d, d) * 1.7);
  col += (hash(gl_FragCoord.xy + fract(uTime * 3.1) * 91.0) - 0.5) * 0.012;
  gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}`;

type Uniform = 'uRes' | 'uScale' | 'uTime' | 'uDepth' | 'uDive' | 'uBright';

export class Ocean {
  private gl: WebGLRenderingContext | null = null;
  private path: RenderPath = 'native';
  private release?: () => void;
  private buffer: WebGLBuffer | null = null;
  private loc = {} as Record<Uniform, WebGLUniformLocation | null>;
  private raf = 0;
  private last = 0;
  private running = false;
  private wanted = false;
  private dive = 0;
  // `fixed` holds the frame time while motion is off; `shift` lets the sea continue from that frame.
  private fixed: number | null = null;
  private shift = 0;
  private readonly started = performance.now();
  private readonly onResize = () => this.render(this.now());
  private readonly onVisibility = () => (document.hidden ? this.pause() : this.resume());
  private readonly unavailable = () => {
    this.pause();
    this.gl = null;
    document.documentElement.classList.add('no-webgl');
  };

  constructor(private canvas: HTMLCanvasElement, private opts = {depth: 0.42, bright: 1.15, scale: 0.5}) {
    try {
      const gl = canvas.getContext('webgl', {antialias: false, depth: false, stencil: false, alpha: false, powerPreference: 'low-power'});
      if (!gl) throw new Error('WebGL unavailable');
      this.path = renderPath(gl);
      this.release = prepareScene(gl, VERT, FRAG, (prog) => {
        this.buffer = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
        const a = gl.getAttribLocation(prog, 'aPos');
        gl.enableVertexAttribArray(a);
        gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
        for (const n of ['uRes', 'uScale', 'uTime', 'uDepth', 'uDive', 'uBright'] as Uniform[]) this.loc[n] = gl.getUniformLocation(prog, n);
        this.gl = gl;
        document.documentElement.classList.remove('no-webgl');
        if (this.fixed !== null) this.render(this.fixed);
        else this.resume();
      }, this.unavailable);
    } catch {
      this.unavailable();
      return;
    }
    canvas.addEventListener('webglcontextlost', this.unavailable);
    addEventListener('resize', this.onResize);
    document.addEventListener('visibilitychange', this.onVisibility);
  }


  get ok() { return !!this.gl; }
  private live() { return (performance.now() - this.started) / 1000 + 20 - this.shift; }
  private now() { return this.fixed !== null ? this.fixed : this.live(); }

  render(t: number) {
    const gl = this.gl;
    if (!gl) return;
    const scale = sceneScale(this.path, 'ocean', innerWidth, innerHeight, this.opts.scale);
    const w = Math.max(1, Math.round(innerWidth * scale));
    const h = Math.max(1, Math.round(innerHeight * scale));
    if (this.canvas.width !== w || this.canvas.height !== h) { this.canvas.width = w; this.canvas.height = h; }
    gl.viewport(0, 0, w, h);
    gl.uniform2f(this.loc.uRes, w, h);
    gl.uniform1f(this.loc.uScale, scale);
    gl.uniform1f(this.loc.uTime, t);
    gl.uniform1f(this.loc.uDepth, this.opts.depth);
    gl.uniform1f(this.loc.uDive, this.dive);
    gl.uniform1f(this.loc.uBright, this.opts.bright);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  private loop = (ts: number) => {
    this.raf = requestAnimationFrame(this.loop);
    if (this.path !== 'native' && isWaveBusy()) return;
    if (ts - this.last < oceanInterval(this.path)) return;
    this.last = ts;
    this.render(this.now());
  };

  start() {
    if (this.fixed !== null) { this.shift += this.live() - this.fixed; this.fixed = null; }
    this.wanted = true;
    this.resume();
  }
  private resume() {
    if (!this.gl || this.running || !this.wanted || document.hidden) return;
    this.running = true;
    this.raf = requestAnimationFrame(this.loop);
  }
  private pause() { this.running = false; cancelAnimationFrame(this.raf); }
  /** Motion off: draw one frame and keep it, including while scrolling (no parallax). */
  still() {
    if (this.fixed === null) this.fixed = this.live();
    this.wanted = false;
    this.pause();
    this.render(this.fixed);
  }
  setDive(value: number) {
    if (this.fixed !== null) return;
    this.dive = value;
    if (!this.running) this.render(this.now());
  }
  destroy() {
    this.wanted = false;
    this.pause();
    this.canvas.removeEventListener('webglcontextlost', this.unavailable);
    this.gl?.deleteBuffer(this.buffer);
    this.release?.();
    this.gl = null;
    removeEventListener('resize', this.onResize);
    document.removeEventListener('visibilitychange', this.onVisibility);
  }
}
