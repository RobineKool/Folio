// Hand-written WebGL1 GLSL ocean swash + full-sheet lacy cellular seafoam + 3D wet-glass droplet shader.
// Zero external dependencies, styled consistently with `../ocean.ts`.

export const WAVE_VERT = 'attribute vec2 aPos;void main(){gl_Position=vec4(aPos,0.0,1.0);}';

export const WAVE_FRAG = `
precision highp float;

uniform vec2 uRes;
uniform float uProgress;      // 0.0 -> 1.0 over full transition
uniform float uTime;          // continuous seconds for lively foam/caustic flow
uniform float uSeed;          // per-transition wave phase randomization
uniform float uDirMode;       // 0=bottom->top, 1=top->bottom, 2=left->right, 3=right->left
uniform float uPassThrough;   // 0.0=recede back to origin edge, 1.0=sweep cleanly through to far edge
uniform float uFoamDensity;   // user-tunable foam richness (0.4 .. 1.6)
uniform float uPalette;       // 0.0 = Folio Abyss Deep-Sea, 1.0 = Reference Coastal Teal
uniform sampler2D uDroplets;  // R=nx, G=ny, B=height mask, A=evap order

float hash(vec2 p) {
  p = fract(p * vec2(234.34, 435.345));
  p += dot(p, p + 34.23);
  return fract(p.x * p.y);
}

vec2 hash2(vec2 p) {
  float a = hash(p);
  return vec2(a, hash(p + a + 19.19));
}

float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x),
    mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
    u.y
  );
}

float fbm(vec2 p) {
  float s = 0.0;
  float a = 0.5;
  mat2 m = mat2(1.6, 1.2, -1.2, 1.6);
  for (int i = 0; i < 4; i++) {
    s += a * noise(p);
    p = m * p;
    a *= 0.5;
  }
  return s;
}

// Voronoi cell border distance (F2 - F1): produces intricate organic lacy seafoam webs & caustics.
float voronoiEdge(vec2 x, float t) {
  vec2 n = floor(x);
  vec2 f = fract(x);
  float d1 = 8.0;
  float d2 = 8.0;
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      vec2 g = vec2(float(i), float(j));
      vec2 o = 0.5 + 0.42 * sin(t + 6.2831853 * hash2(n + g));
      vec2 r = g + o - f;
      float d = dot(r, r);
      if (d < d1) {
        d2 = d1;
        d1 = d;
      } else if (d < d2) {
        d2 = d;
      }
    }
  }
  return sqrt(d2) - sqrt(d1);
}

float easeOutQuart(float t) {
  float k = 1.0 - clamp(t, 0.0, 1.0);
  return 1.0 - k * k * k * k;
}

float easeInOutCubic(float t) {
  t = clamp(t, 0.0, 1.0);
  return t < 0.5 ? 4.0 * t * t * t : 1.0 - pow(-2.0 * t + 2.0, 3.0) * 0.5;
}

void main() {
  // Screen UV with (0,0) at top-left, (1,1) at bottom-right.
  vec2 uv = vec2(gl_FragCoord.x / uRes.x, 1.0 - gl_FragCoord.y / uRes.y);
  float aspect = uRes.x / max(1.0, uRes.y);
  vec2 pUv = vec2((uv.x - 0.5) * aspect + 0.5, uv.y);

  float axis;
  float crossCoord;
  vec2 flowDir;
  if (uDirMode < 0.5) {
    // 0: Bottom -> Top
    axis = 1.0 - uv.y;
    crossCoord = uv.x * aspect;
    flowDir = vec2(0.0, 1.0);
  } else if (uDirMode < 1.5) {
    // 1: Top -> Bottom
    axis = uv.y;
    crossCoord = uv.x * aspect;
    flowDir = vec2(0.0, -1.0);
  } else if (uDirMode < 2.5) {
    // 2: Left -> Right
    axis = uv.x;
    crossCoord = uv.y * 1.25;
    flowDir = vec2(-1.0, 0.0);
  } else {
    // 3: Right -> Left
    axis = 1.0 - uv.x;
    crossCoord = uv.y * 1.25;
    flowDir = vec2(1.0, 0.0);
  }

  float p = clamp(uProgress, 0.0, 1.0);
  float retreatPhase = smoothstep(0.44, 0.52, p);
  float phase = uSeed * 6.2831853;

  // Multi-octave organic swash edge (natural shoreline tongues).
  float swell =
    sin(crossCoord * 3.1 + phase + p * 3.5) * 0.046 +
    sin(crossCoord * 7.8 - phase * 1.7 + p * 5.2) * 0.024 +
    (fbm(vec2(crossCoord * 4.0 + phase, p * 2.4)) - 0.5) * 0.105;

  float d;
  float flowTravel;
  if (uPassThrough < 0.5) {
    // Recede mode (original shore-break physics): surges 0 -> 1, hangs at peak, drains 1 -> 0.
    float baseFront;
    if (p < 0.40) {
      float t = easeOutQuart(p / 0.40);
      baseFront = mix(-0.14, 1.22, t);
      flowTravel = t * 0.90;
    } else if (p < 0.47) {
      float t = (p - 0.40) / 0.07;
      baseFront = mix(1.22, 1.14, t);
      flowTravel = 0.90 + t * 0.05;
    } else if (p < 0.78) {
      float t = easeInOutCubic((p - 0.47) / 0.31);
      baseFront = mix(1.14, -0.20, t);
      flowTravel = 0.95 - t * 0.75;
    } else {
      baseFront = -0.20;
      flowTravel = 0.20;
    }
    float edgeAmp = mix(0.88, 1.18, retreatPhase);
    float front = baseFront + swell * edgeAmp;
    d = front - axis;
  } else {
    // Pass-through sweep mode: leading front sweeps 0 -> 1, then trailing edge also sweeps 0 -> 1.
    float frontIn = p < 0.40 ? mix(-0.14, 1.24, easeOutQuart(p / 0.40)) : 1.26;
    float frontOut = p < 0.46 ? -0.24 : (p < 0.80 ? mix(-0.24, 1.24, easeInOutCubic((p - 0.46) / 0.34)) : 1.26);
    flowTravel = p < 0.40 ? easeOutQuart(p / 0.40) * 0.85 : 0.85 + clamp((p - 0.40) / 0.42, 0.0, 1.0) * 0.65;

    float swellOut =
      sin(crossCoord * 3.4 - phase * 1.3 + p * 3.8) * 0.044 +
      sin(crossCoord * 8.2 + phase * 1.1 - p * 4.6) * 0.024 +
      (fbm(vec2(crossCoord * 4.2 + phase + 4.7, p * 2.6)) - 0.5) * 0.11;

    float dIn = (frontIn + swell * 0.88) - axis;
    float dOut = axis - (frontOut + swellOut * 1.15);
    d = min(dIn, dOut);
  }

  // Beyond the shadow's outer edge both the sheet and its shadow have
  // exactly zero alpha. Only the independent wet-glass pass can contribute.
  vec3 outRgb = vec3(0.0);
  float outAlpha = 0.0;
  float waterAlpha = 0.0;
  if (d > -0.034) {
    // Palette blending: 0.0 = Folio Abyss Deep-Sea, 1.0 = Reference Video Coastal Teal.
    vec3 deepCol    = mix(vec3(0.032, 0.130, 0.460), vec3(0.115, 0.455, 0.510), uPalette);
    vec3 midCol     = mix(vec3(0.085, 0.380, 0.820), vec3(0.220, 0.655, 0.695), uPalette);
    vec3 shallowCol = mix(vec3(0.195, 0.865, 0.955), vec3(0.455, 0.855, 0.870), uPalette);
    vec3 causticCol = mix(vec3(0.540, 0.960, 1.000), vec3(0.760, 0.975, 0.970), uPalette);
    vec3 foamTint   = mix(vec3(0.680, 0.935, 1.000), vec3(0.810, 0.955, 0.965), uPalette);
    vec3 foamPeak   = vec3(0.992, 0.998, 1.000);

    // Domain-warped flow coordinates for turbulent surf body & full-viewport lacy foam webs.
    vec2 advUv = pUv + flowDir * (flowTravel * 0.52);
    vec2 warp1 = vec2(
      fbm(advUv * 2.5 + vec2(uTime * 0.36 + uSeed * 3.1, 1.4)),
      fbm(advUv * 2.5 + vec2(5.1, -uTime * 0.30 + uSeed * 2.7))
    );
    vec2 warp2 = vec2(
      fbm(advUv * 6.2 + warp1 * 1.4 - uTime * 0.25),
      fbm(advUv * 6.2 + warp1 * 1.4 + vec2(3.3, uTime * 0.28))
    );
    vec2 q = advUv + (warp1 - 0.5) * 0.30 + (warp2 - 0.5) * 0.11;

    // Shimmering translucent water body + subtle underwater caustics.
    float swellBody = fbm(q * 3.4 + flowDir * uTime * 0.45);
    float caustEdge = voronoiEdge(q * 5.8 + vec2(uSeed * 4.0), uTime * 1.1);
    float caustics = pow(1.0 - smoothstep(0.0, 0.13, caustEdge), 2.2);
    float caustMask = smoothstep(0.25, 0.78, fbm(q * 2.2 + 3.7));

    float depthGrad = smoothstep(0.02, 0.70, d);
    vec3 waterCol = mix(shallowCol, midCol, smoothstep(0.0, 0.28, d));
    waterCol = mix(waterCol, deepCol, smoothstep(0.26, 0.95, d));
    waterCol *= 0.86 + 0.28 * swellBody;
    waterCol += causticCol * caustics * caustMask * mix(0.32, 0.18, depthGrad);

    // ---- Full-Sheet Fractal Lacy Seafoam Lattice (faithful to video 00:02 & 00:05) ----
    vec2 foamUv = q * (uDirMode < 1.5 ? vec2(1.0, 1.16) : vec2(1.16, 1.0));
    float eMacro = voronoiEdge(foamUv * 5.2 + uSeed * 7.0, uTime * 0.75);
    float eMid   = voronoiEdge(foamUv * 12.2 + vec2(2.7, 4.1) + uSeed * 5.0, uTime * 1.0);
    float eFine  = voronoiEdge(foamUv * 26.0 + vec2(6.3, 1.9), uTime * 1.3);

    float webMacro = 1.0 - smoothstep(0.008, 0.095, eMacro);
    float webMid   = 1.0 - smoothstep(0.008, 0.125, eMid);
    float webFine  = 1.0 - smoothstep(0.012, 0.165, eFine);

    float frothGrain = 0.68 + 0.32 * smoothstep(0.22, 0.78, noise(foamUv * 54.0 + uTime * 0.6));

    float clusterA = fbm(foamUv * 2.8 + vec2(8.4, 2.2) + warp1 * 0.7);
    float clusterB = fbm(foamUv * 5.8 + vec2(1.7, 9.3) - warp2 * 0.6);
    float sheetPatch = smoothstep(0.28, 0.72, clusterA * 0.68 + clusterB * 0.32);
    float frothCore = smoothstep(0.60, 0.84, clusterA * 0.62 + clusterB * 0.38) * (0.6 + 0.4 * webFine);

    // Breaking white lip noise sampled cleanly along the actual travel axis (vertical or horizontal).
    float alongAdv = uDirMode < 1.5 ? advUv.y : advUv.x;
    float lipNoise = fbm(vec2(crossCoord * 12.0 + phase, alongAdv * 9.0));
    float crestLip = exp(-max(d, 0.0) * (15.0 - 4.5 * lipNoise)) * (0.85 + 0.45 * lipNoise);

    float inWater = smoothstep(-0.008, 0.035, d);
    float peakBoost = 0.82 + 0.58 * (smoothstep(0.18, 0.38, p) * (1.0 - smoothstep(0.50, 0.76, p)));
    float fullBodyLace = ((webMacro * 0.62 + webMid * 0.88 + webFine * 0.52) * sheetPatch + frothCore * 0.85) * frothGrain;
    float nearEdgeBoost = 1.0 + 0.55 * exp(-max(d, 0.0) * 4.5);

    float foam = clamp((crestLip * 1.05 + fullBodyLace * inWater * nearEdgeBoost * peakBoost * 0.92) * uFoamDensity, 0.0, 1.0);
    float foamLight = smoothstep(0.20, 0.78, foam + webFine * 0.22);
    vec3 foamCol = mix(foamTint, foamPeak, foamLight);

    float edgeMask = smoothstep(-0.012, 0.022, d);
    float peakOpaque = smoothstep(0.22, 0.35, p) * (1.0 - smoothstep(0.45, 0.62, p));
    float sheetAlpha = mix(0.58, 0.94, smoothstep(0.02, 0.36, d));
    sheetAlpha = mix(sheetAlpha, sheetAlpha * 0.80, retreatPhase);
    waterAlpha = edgeMask * clamp(max(sheetAlpha, peakOpaque * 0.995) + foam * 0.52, 0.0, 1.0);

    float shadowBand = smoothstep(-0.034, 0.0, d) * (1.0 - smoothstep(-0.004, 0.012, d));
    float shadowAlpha = shadowBand * 0.28 * (1.0 - retreatPhase * 0.45);
    vec3 shadowCol = mix(vec3(0.01, 0.04, 0.14), vec3(0.02, 0.12, 0.16), uPalette);

    vec3 waveRgb = mix(waterCol, foamCol, smoothstep(0.12, 0.64, foam));
    outRgb = mix(shadowCol, waveRgb, smoothstep(0.0, 0.18, waterAlpha));
    outAlpha = max(waterAlpha, shadowAlpha);
  }

  // ---- Phase 3 & 4: Crystal-Clear 3D Glass Water Droplets (matching video 00:03) ----
  float wetWindow = smoothstep(0.45, 0.53, p);
  float exposedGlass = 1.0 - smoothstep(-0.035, 0.028, d);
  float dropPresence = wetWindow * exposedGlass;

  if (dropPresence > 0.005) {
    float drainT = clamp((p - 0.48) / 0.52, 0.0, 1.0);
    float slideY = 0.018 * pow(drainT, 1.55);
    vec2 dropUv = vec2(uv.x, uv.y - slideY);

    if (dropUv.y >= 0.0 && dropUv.y <= 1.0) {
      vec4 dTex = texture2D(uDroplets, dropUv);
      float mask = dTex.b;
      if (mask > 0.02) {
        float evapId = dTex.a;
        float evapProg = clamp((p - 0.64) / 0.36, 0.0, 1.0);
        float evapStart = evapId * 0.40;
        float evap = 1.0 - smoothstep(evapStart, evapStart + 0.50, evapProg);
        float dropVis = dropPresence * evap;

        if (dropVis > 0.01) {
          vec2 nXY = (dTex.rg - 0.5) * 2.0;
          float nZ = sqrt(max(0.06, 1.0 - dot(nXY, nXY)));
          vec3 N = normalize(vec3(nXY, nZ));

          vec3 L1 = normalize(vec3(-0.48, -0.68, 0.55));
          float spec1 = pow(max(dot(N, L1), 0.0), 56.0);
          vec3 L2 = normalize(vec3(0.30, -0.45, 0.84));
          float spec2 = pow(max(dot(N, L2), 0.0), 16.0) * 0.24;
          vec3 Lcaust = normalize(vec3(0.28, 0.80, 0.53));
          float causticArc = pow(max(dot(N, Lcaust), 0.0), 3.6) * smoothstep(0.10, 0.70, mask);
          float rimDark = smoothstep(0.04, 0.24, mask) * (1.0 - smoothstep(0.26, 0.64, mask));

          vec3 dropTint = mix(vec3(0.62, 0.94, 1.0), vec3(0.88, 0.99, 1.0), uPalette);
          vec3 darkRimCol = mix(vec3(0.02, 0.08, 0.24), vec3(0.03, 0.14, 0.18), uPalette);

          float rimA = rimDark * 0.30 * dropVis;
          float glowA = clamp((spec1 * 0.98 + spec2 * 0.42 + causticArc * 0.48) * dropVis, 0.0, 0.90);
          float dropAlpha = clamp(max(rimA, glowA), 0.0, 0.90);

          vec3 dropRgb = mix(darkRimCol, dropTint, smoothstep(0.04, 0.38, causticArc + spec2));
          dropRgb += vec3(1.0) * (spec1 * 1.25 + spec2 * 0.45 + causticArc * 0.40);
          dropRgb = clamp(dropRgb, 0.0, 1.0);

          outRgb = mix(outRgb, dropRgb, dropAlpha * (1.0 - waterAlpha * 0.85));
          outAlpha = clamp(max(outAlpha, dropAlpha * (1.0 - waterAlpha * 0.72)), 0.0, 1.0);
        }
      }
    }
  }

  gl_FragColor = vec4(clamp(outRgb, 0.0, 1.0) * outAlpha, outAlpha);
}
`;
