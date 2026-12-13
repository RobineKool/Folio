// Deterministic screen-space glass water droplet generator.
// Produces TWO strictly pixel-aligned textures in a single offscreen pass (~4ms):
// 1. `webglCanvas`: R=nx, G=ny, B=convex mask height, A=per-droplet evaporation order (0..255)
// 2. `svgNormalUrl`: R=nx, G=ny, B=128, A=255 EVERYWHERE (neutral 128,128 outside drops)
//    so SVG <feDisplacementMap> refracts live DOM without premultiplied-alpha edge artifacts.

export type DropletTextureBundle = {
  width: number;
  height: number;
  webglCanvas: HTMLCanvasElement;
  svgNormalUrl: string;
};

type DropSpec = {
  cx: number;
  cy: number;
  rx: number;
  ry: number;
  sag: number;
  trailLen: number;
  trailWobble: number;
  trailPhase: number;
  evapOrder: number;
  strength: number;
};

function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function createDropletSpecs(width: number, height: number, seed: number): DropSpec[] {
  const rnd = mulberry32(seed);
  const drops: DropSpec[] = [];

  // Layer 1: Plump heavy droplets with subtle delicate gravity trails (matching video 00:03).
  const heavyCount = 22;
  for (let i = 0; i < heavyCount; i++) {
    const col = (i + 0.15 + rnd() * 0.7) / heavyCount;
    const cx = (col * 0.94 + 0.03) * width;
    const cy = (0.10 + rnd() * 0.82) * height;
    const rx = 6.2 + rnd() * 5.2;
    const ry = rx * (1.06 + rnd() * 0.28);
    // Only ~55% of heavy drops carry a slender trail so the glass feels organic rather than uniform.
    const hasTrail = rnd() < 0.55;
    const trailLen = hasTrail ? (26 + rnd() * 58) * (height / 512) : 0;
    drops.push({
      cx,
      cy,
      rx,
      ry,
      sag: 0.14 + rnd() * 0.14,
      trailLen,
      trailWobble: 1.2 + rnd() * 2.0,
      trailPhase: rnd() * Math.PI * 2,
      evapOrder: 0.66 + rnd() * 0.34,
      strength: 1.0,
    });

    if (hasTrail) {
      const trailBeads = 2 + Math.floor(rnd() * 3);
      for (let b = 0; b < trailBeads; b++) {
        const frac = 0.28 + ((b + rnd() * 0.55) / (trailBeads + 0.3)) * 0.7;
        const by = cy - trailLen * frac;
        if (by < 6) continue;
        const wobbleX = Math.sin(frac * 5.0 + drops[drops.length - 1].trailPhase) * (1.2 + rnd() * 1.4);
        const r = 1.8 + rnd() * 2.2;
        drops.push({
          cx: cx + wobbleX,
          cy: by,
          rx: r,
          ry: r * (0.98 + rnd() * 0.18),
          sag: 0.05,
          trailLen: 0,
          trailWobble: 0,
          trailPhase: 0,
          evapOrder: 0.24 + rnd() * 0.38,
          strength: 0.8,
        });
      }
    }
  }

  // Layer 2: Abundant medium round/oval water beads scattered across the entire viewport.
  const medCount = 86;
  for (let i = 0; i < medCount; i++) {
    const cx = (0.02 + rnd() * 0.96) * width;
    const cy = (0.02 + rnd() * 0.96) * height;
    const rx = 3.0 + rnd() * 4.4;
    const ry = rx * (0.94 + rnd() * 0.26);
    drops.push({
      cx,
      cy,
      rx,
      ry,
      sag: 0.06 + rnd() * 0.12,
      trailLen: 0,
      trailWobble: 0,
      trailPhase: 0,
      evapOrder: 0.30 + rnd() * 0.50,
      strength: 0.9,
    });
  }

  // Layer 3: Crisp fine spray micro-beads for realistic wet-lens mist.
  const fineCount = 190;
  for (let i = 0; i < fineCount; i++) {
    const cx = (0.01 + rnd() * 0.98) * width;
    const cy = (0.01 + rnd() * 0.98) * height;
    const r = 1.3 + rnd() * 2.1;
    drops.push({
      cx,
      cy,
      rx: r,
      ry: r * (0.92 + rnd() * 0.22),
      sag: 0.03,
      trailLen: 0,
      trailWobble: 0,
      trailPhase: 0,
      evapOrder: 0.04 + rnd() * 0.36,
      strength: 0.72,
    });
  }

  return drops;
}

/**
 * Generates synchronized WebGL and SVG normal/height textures on offscreen 512×512 canvases.
 */
export function buildDropletTextures(seed = 20261126, width = 512, height = 512): DropletTextureBundle {
  const glCanvas = document.createElement('canvas');
  glCanvas.width = width;
  glCanvas.height = height;
  const glCtx = glCanvas.getContext('2d')!;

  const svgCanvas = document.createElement('canvas');
  svgCanvas.width = width;
  svgCanvas.height = height;
  const svgCtx = svgCanvas.getContext('2d')!;

  const count = width * height;
  const nxBuf = new Float32Array(count);
  const nyBuf = new Float32Array(count);
  const maskBuf = new Float32Array(count);
  const evapBuf = new Float32Array(count);

  const drops = createDropletSpecs(width, height, seed);

  const stampCell = (idx: number, nx: number, ny: number, h: number, evap: number) => {
    if (h > maskBuf[idx]) {
      const blend = Math.min(1, h * 1.45);
      nxBuf[idx] = nxBuf[idx] * (1 - blend) + nx * blend;
      nyBuf[idx] = nyBuf[idx] * (1 - blend) + ny * blend;
      maskBuf[idx] = h;
      evapBuf[idx] = Math.max(evapBuf[idx], evap);
    }
  };

  for (const d of drops) {
    if (d.trailLen > 1) {
      const yTop = Math.max(0, Math.floor(d.cy - d.trailLen));
      const yBot = Math.min(height - 1, Math.ceil(d.cy));
      const halfWBase = Math.max(1.1, d.rx * 0.24);
      for (let py = yTop; py <= yBot; py++) {
        const t = (d.cy - py) / d.trailLen;
        if (t < 0 || t > 1) continue;
        const taper = (1 - t) * (1 - 0.65 * t);
        const halfW = halfWBase * (0.28 + 0.72 * taper);
        const center = d.cx + Math.sin(t * 5.0 + d.trailPhase) * d.trailWobble * t;
        const x0 = Math.max(0, Math.floor(center - halfW - 1));
        const x1 = Math.min(width - 1, Math.ceil(center + halfW + 1));
        for (let px = x0; px <= x1; px++) {
          const ux = (px - center) / halfW;
          const r2 = ux * ux;
          if (r2 >= 1) continue;
          const dome = Math.sqrt(1 - r2);
          const h = dome * (0.14 + 0.28 * taper);
          const idx = py * width + px;
          stampCell(idx, ux * 0.42 * taper, -0.06 * taper, h, d.evapOrder * (0.45 + 0.35 * (1 - t)));
        }
      }
    }

    const pad = 2;
    const x0 = Math.max(0, Math.floor(d.cx - d.rx - pad));
    const x1 = Math.min(width - 1, Math.ceil(d.cx + d.rx + pad));
    const y0 = Math.max(0, Math.floor(d.cy - d.ry - pad));
    const y1 = Math.min(height - 1, Math.ceil(d.cy + d.ry + pad));

    for (let py = y0; py <= y1; py++) {
      const vyRaw = (py - d.cy) / d.ry;
      const widthScale = Math.max(0.55, 1 + d.sag * vyRaw);
      for (let px = x0; px <= x1; px++) {
        const vx = (px - d.cx) / (d.rx * widthScale);
        const r2 = vx * vx + vyRaw * vyRaw;
        if (r2 >= 1) continue;
        const dist = Math.sqrt(r2);
        const dome = Math.sqrt(1 - r2);
        const edgeFade = dist > 0.84 ? Math.max(0, (1 - dist) / 0.16) : 1;
        const h = Math.pow(dome, 0.68) * edgeFade;
        const lens = Math.min(1, (0.32 + 0.82 * dist) * d.strength);
        const nx = Math.max(-1, Math.min(1, vx * lens));
        const ny = Math.max(-1, Math.min(1, vyRaw * lens));
        const idx = py * width + px;
        stampCell(idx, nx, ny, h, d.evapOrder);
      }
    }
  }

  const glImg = glCtx.createImageData(width, height);
  const svgImg = svgCtx.createImageData(width, height);
  const glData = glImg.data;
  const svgData = svgImg.data;

  for (let i = 0; i < count; i++) {
    const o = i * 4;
    const h = maskBuf[i];
    const r = Math.max(0, Math.min(255, Math.round(128 + nxBuf[i] * 127)));
    const g = Math.max(0, Math.min(255, Math.round(128 + nyBuf[i] * 127)));
    const m = Math.max(0, Math.min(255, Math.round(h * 255)));
    const ev = Math.max(0, Math.min(255, Math.round(evapBuf[i] * 255)));

    glData[o] = r;
    glData[o + 1] = g;
    glData[o + 2] = m;
    glData[o + 3] = ev;

    svgData[o] = h > 0.01 ? r : 128;
    svgData[o + 1] = h > 0.01 ? g : 128;
    svgData[o + 2] = 128;
    svgData[o + 3] = 255;
  }

  glCtx.putImageData(glImg, 0, 0);
  svgCtx.putImageData(svgImg, 0, 0);

  return {
    width,
    height,
    webglCanvas: glCanvas,
    svgNormalUrl: svgCanvas.toDataURL('image/png'),
  };
}
