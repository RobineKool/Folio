// Apply a pixel budget only to the two procedural canvases. Never create a
// context to infer device capabilities, or change the resolution of the UI.
export type RenderPath = 'software' | 'vmware' | 'native';

export function renderPath(gl: WebGLRenderingContext): RenderPath {
  const info = gl.getExtension('WEBGL_debug_renderer_info');
  if (!info) return 'native';
  const name = String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL));
  if (/basic render driver|swiftshader|llvmpipe|software raster/i.test(name)) return 'software';
  return /vmware svga/i.test(name) ? 'vmware' : 'native';
}

export function sceneScale(path: RenderPath, layer: 'ocean' | 'wave', width: number, height: number, preferred: number) {
  if (path === 'native') return preferred;
  // Keep procedural ocean/wave crisp while preventing OOM/TDR on virtual GPUs
  // and catastrophic stalls on CPU software renderers.
  const pixels = path === 'software' ? (layer === 'ocean' ? 140000 : 120000) : (layer === 'ocean' ? 700000 : 750000);
  return Math.min(preferred, Math.sqrt(pixels / Math.max(1, width * height)));
}

export function oceanInterval(_path: RenderPath) {
  return 33;
}

let waveBusy = false;
export function setWaveBusy(active: boolean) { waveBusy = active; }
export function isWaveBusy() { return waveBusy; }

// Checking COMPILE_STATUS immediately can stall the first frames. Submit both
// shaders together and ask for LINK_STATUS only once the driver has finished.
export function prepareScene(
  gl: WebGLRenderingContext, vertex: string, fragment: string,
  ready: (program: WebGLProgram) => void, failed: () => void,
) {
  const parallel = gl.getExtension('KHR_parallel_shader_compile');
  const program = gl.createProgram();
  if (!program) { failed(); return () => {}; }
  let raf = 0;
  let disposed = false;
  const dispose = () => {
    if (disposed) return;
    disposed = true;
    cancelAnimationFrame(raf);
    gl.deleteProgram(program);
  };
  const check = () => {
    if (disposed) return;
    try {
      if (gl.isContextLost()) throw new Error('WebGL context lost');
      if (parallel && !gl.getProgramParameter(program, parallel.COMPLETION_STATUS_KHR)) {
        raf = requestAnimationFrame(check);
        return;
      }
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error('WebGL link failed');
      gl.useProgram(program);
      ready(program);
    } catch {
      dispose();
      failed();
    }
  };
  try {
    for (const [kind, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]] as const) {
      const shader = gl.createShader(kind);
      if (!shader) throw new Error('WebGL shader unavailable');
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
      gl.deleteShader(shader);
    }
    gl.linkProgram(program);
    raf = requestAnimationFrame(check);
  } catch {
    dispose();
    failed();
  }
  return dispose;
}
