// Isotropic CSS-pixel-space WebGL1 ocean surf shader for Folio's "潮汐套印" holding highlight.
// Uses exact physical CSS pixel coordinates (`uCssSize`) so both 8:1 wide list rows AND tall cards
// exhibit realistic rolling curved ocean wave fronts, frothy breaking crests, and 3-scale lacy seafoam
// matching the full-screen ocean wave transition — with ZERO horizontal aspect stretching!

export const TIDE_VERT = 'attribute vec2 aPos;void main(){gl_Position=vec4(aPos,0.0,1.0);}';

export const TIDE_FRAG = `
precision highp float;

uniform vec2 uRes;           // Backing buffer pixels (w, h)
uniform vec2 uCssSize;       // Actual CSS layout size (px) for 100% isotropic wave & foam proportions
uniform float uLevel;        // 0.0 = dry, 1.0 = high tide
uniform float uVelocity;     // > 0 rising surge, ~0 high-tide lapping, < 0 ebbing out
uniform float uWetness;      // lingering wet sparkle veil after ebb
uniform float uTime;         // continuous seconds
uniform float uSeed;         // per-holding deterministic wave variation
uniform float uDirMode;      // 0 = bottom->top, 1 = top->bottom, 2 = left->right, 3 = right->left
uniform float uPalette;      // 0.0 = Folio Abyss Deep-Sea, 1.0 = Reference Coastal Teal
uniform float uFoamDensity;  // lacy foam & breaking crest richness (0.4 .. 1.8)
uniform float uFoamScale;    // foam web fineness multiplier (0.6 .. 1.8)
uniform float uWaveAmp;      // shoreline undulation curvature (0.4 .. 1.8)
uniform float uOpacity;      // water body opacity (0.45 .. 1.0)
uniform float uMaxLevel;     // high-tide reach (0.65 .. 1.0)
uniform float uSparkle;      // 1.0 = trailing wet micro-beads on ebb, 0.0 = off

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

// Voronoi cell border distance (F2 - F1): produces photographic lacy seafoam webs & underwater caustics.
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

void main() {
  // Exact CSS pixel coordinates: (0,0) top-left -> (uCssSize.x, uCssSize.y) bottom-right.
  vec2 uv = vec2(gl_FragCoord.x / uRes.x, 1.0 - gl_FragCoord.y / uRes.y);
  vec2 px = uv * max(uCssSize, vec2(32.0));

  float level = clamp(uLevel, 0.0, 1.0);
  float phase = uSeed * 6.2831853;

  // Compute physical pixel position along wave travel axis (axisPx) and perpendicular shoreline (crossPx).
  float axisPx;
  float axisLen;
  float crossPx;
  vec2 flowDir;
  if (uDirMode < 0.5) {
    // 0: Bottom -> Top (miniature version of the full-screen ocean wave!)
    axisPx = uCssSize.y - px.y;
    axisLen = uCssSize.y;
    crossPx = px.x;
    flowDir = vec2(0.0, 1.0);
  } else if (uDirMode < 1.5) {
    // 1: Top -> Bottom
    axisPx = px.y;
    axisLen = uCssSize.y;
    crossPx = px.x;
    flowDir = vec2(0.0, -1.0);
  } else if (uDirMode < 2.5) {
    // 2: Left -> Right (with natural organic curling shoreline — ZERO horizontal spikes!)
    axisPx = px.x + (px.y - uCssSize.y * 0.5) * 0.16;
    axisLen = uCssSize.x;
    crossPx = px.y;
    flowDir = vec2(-1.0, 0.0);
  } else {
    // 3: Right -> Left
    axisPx = (uCssSize.x - px.x) - (px.y - uCssSize.y * 0.5) * 0.16;
    axisLen = uCssSize.x;
    crossPx = px.y;
    flowDir = vec2(1.0, 0.0);
  }

  // Gentle breathing surf swell while held at high tide.
  float highHold = smoothstep(0.84, 0.99, level);
  float maxAmpPx = min(axisLen * 0.24, 24.0) * uWaveAmp;
  float breathPx = sin(uTime * 2.1 + phase) * min(axisLen * 0.035, 8.0) * highHold;

  // Isotropic physical ocean shoreline scallops (period ~58px along shoreline, max ~24px depth!).
  // Prevents aspect-ratio spiky artifacts on 8:1 wide list rows while looking lush & organic everywhere!
  float c = crossPx / 58.0;
  float motionEnergy = clamp(abs(uVelocity) * 0.45, 0.0, 0.75);
  float swellShape =
    sin(c * 2.8 + phase + uTime * 2.4) * (0.44 + 0.14 * motionEnergy) +
    sin(c * 6.2 - phase * 1.6 + uTime * 3.6) * 0.20 +
    (fbm(vec2(c * 2.2 + phase, uTime * 0.65 + level * 2.1)) - 0.5) * 0.92;
  float swellPx = swellShape * maxAmpPx * mix(0.88, 1.12, clamp(-uVelocity * 0.4, 0.0, 1.0));

  // Shoreline front in exact CSS pixels:
  // level=0 -> cleanly outside card/row; level=1 -> covers up to uMaxLevel (with lively edge dancing at crest).
  float startPx = -(maxAmpPx * 1.45 + 18.0);
  float endPx = axisLen * mix(0.65, 1.08, (uMaxLevel - 0.65) / 0.35) + maxAmpPx * 0.55;
  float frontPx = mix(startPx, endPx, level) + breathPx + swellPx;

  // Signed distance inside submerged water in exact CSS pixels (>0 submerged, <0 dry).
  float dPx = frontPx - axisPx;

  // Palette: 0.0 = Folio Abyss deep cobalt/cyan, 1.0 = Reference Coastal Teal.
  vec3 deepCol    = mix(vec3(0.030, 0.120, 0.455), vec3(0.080, 0.365, 0.430), uPalette);
  vec3 midCol     = mix(vec3(0.080, 0.340, 0.800), vec3(0.165, 0.555, 0.610), uPalette);
  vec3 shallowCol = mix(vec3(0.175, 0.830, 0.950), vec3(0.390, 0.825, 0.855), uPalette);
  vec3 causticCol = mix(vec3(0.460, 0.945, 1.000), vec3(0.700, 0.970, 0.965), uPalette);
  vec3 foamTint   = mix(vec3(0.640, 0.925, 1.000), vec3(0.790, 0.955, 0.965), uPalette);
  vec3 foamPeak   = vec3(0.985, 0.996, 1.000);

  // Isotropic world space (1.0 unit = 155 CSS px) with smooth surf advection along travel axis.
  vec2 world = px / 155.0;
  vec2 adv = world + flowDir * (level * 0.62 + uTime * 0.13);
  vec2 warp1 = vec2(
    fbm(adv * 1.9 + vec2(uTime * 0.34 + uSeed * 3.7, 1.3)),
    fbm(adv * 1.9 + vec2(4.9, -uTime * 0.28 + uSeed * 2.9))
  );
  vec2 warp2 = vec2(
    fbm(adv * 4.5 + warp1 * 1.2 - uTime * 0.24),
    fbm(adv * 4.5 + warp1 * 1.2 + vec2(2.8, uTime * 0.26))
  );
  vec2 q = adv + (warp1 - 0.5) * 0.30 + (warp2 - 0.5) * 0.10;

  // Translucent water depth gradient + shimmering underwater caustics.
  float swellTex = fbm(q * 2.8 + flowDir * uTime * 0.42);
  float caustEdge = voronoiEdge(q * 3.8 + vec2(uSeed * 4.2), uTime * 1.05);
  float caustics = pow(1.0 - smoothstep(0.0, 0.14, caustEdge), 2.1);
  float caustMask = smoothstep(0.24, 0.78, fbm(q * 1.9 + 3.1));

  vec3 waterCol = mix(shallowCol, midCol, smoothstep(0.0, 42.0, dPx));
  waterCol = mix(waterCol, deepCol, smoothstep(36.0, 175.0, dPx));
  waterCol *= 0.85 + 0.28 * swellTex;
  waterCol += causticCol * caustics * caustMask * 0.28;

  // ---- Rich 3-Scale Photographic Lacy Seafoam Lattice (matching full-screen wave transition!) ----
  vec2 foamUv = q * uFoamScale;
  float eMacro = voronoiEdge(foamUv * 2.7 + uSeed * 6.5, uTime * 0.70);
  float eMid   = voronoiEdge(foamUv * 6.0 + vec2(2.4, 4.3) + uSeed * 4.8, uTime * 0.96);
  float eFine  = voronoiEdge(foamUv * 13.0 + vec2(6.1, 1.7), uTime * 1.28);

  float webMacro = 1.0 - smoothstep(0.008, 0.105, eMacro);
  float webMid   = 1.0 - smoothstep(0.008, 0.135, eMid);
  float webFine  = 1.0 - smoothstep(0.012, 0.175, eFine);
  float frothGrain = 0.66 + 0.34 * smoothstep(0.22, 0.78, noise(foamUv * 30.0 + uTime * 0.55));

  // Organic foam cluster patches spanning the entire water sheet (never "plain water"!).
  float clusterA = fbm(foamUv * 1.95 + vec2(7.6, 2.1) + warp1 * 0.65);
  float clusterB = fbm(foamUv * 4.2 + vec2(1.5, 8.7) - warp2 * 0.55);
  float lacePatch = smoothstep(0.25, 0.70, clusterA * 0.65 + clusterB * 0.35);
  float frothIslands = smoothstep(0.58, 0.82, clusterA * 0.60 + clusterB * 0.40) * (0.55 + 0.45 * webFine);

  // Crisp frothy breaking shoreline lip in exact CSS pixels (~14-24px wide, bubbly & ragged!).
  float lipNoise = fbm(vec2(crossPx / 20.0 + phase, (uDirMode < 1.5 ? adv.y : adv.x) * 6.5));
  float lipWidthPx = 11.0 + 10.0 * lipNoise;
  float activeMotion = clamp(abs(uVelocity) * 0.52, 0.0, 1.0);
  // Crisp white breaking foam crest right along the leading edge, punctuated by fine bubbles.
  float lipBubbles = 0.72 + 0.28 * webFine + 0.22 * webMid;
  float crestLip = exp(-max(dPx, 0.0) / lipWidthPx) * (0.78 + 0.42 * lipNoise) * lipBubbles * mix(0.82, 1.18, activeMotion);

  // Lush lacy foam webs trailing right behind the crest AND swirling across the whole water body.
  float inWater = smoothstep(-2.0, 6.0, dPx);
  float nearEdgeBoost = 1.0 + 0.75 * exp(-max(dPx, 0.0) / 48.0);
  float lace = ((webMacro * 0.60 + webMid * 0.90 + webFine * 0.54) * lacePatch + frothIslands * 0.68) * frothGrain;

  float foam = clamp((crestLip + lace * inWater * nearEdgeBoost * 0.72) * uFoamDensity, 0.0, 1.0);
  // Bright pure white on frothy breaking crests and thick foam ridges, cool aqua in thin lace filaments.
  float foamLight = smoothstep(0.18, 0.76, foam + webFine * 0.20);
  vec3 foamCol = mix(foamTint, foamPeak, foamLight);

  // Water body opacity: crisp feathered shoreline (~5px edge) scaled by user-tunable uOpacity.
  float presence = smoothstep(0.0, 0.05, level);
  float edgeMask = smoothstep(-2.5, 4.5, dPx);
  float baseAlpha = mix(0.68, 0.94, smoothstep(4.0, 52.0, dPx)) * uOpacity;
  float waterAlpha = presence * edgeMask * clamp(baseAlpha + foam * 0.36, 0.0, 0.96);

  // Subtle physical contact shadow ~10px ahead of the breaking foam crest (3D wave volume cue).
  float shadowBand = smoothstep(-13.0, 0.0, dPx) * (1.0 - smoothstep(-1.5, 3.5, dPx));
  float shadowAlpha = presence * shadowBand * 0.28 * mix(0.65, 1.0, clamp(uVelocity * 0.5, 0.0, 1.0));
  vec3 shadowCol = mix(vec3(0.01, 0.03, 0.14), vec3(0.02, 0.10, 0.14), uPalette);

  vec3 waveRgb = mix(waterCol, foamCol, smoothstep(0.12, 0.66, foam));
  vec3 outRgb = mix(shadowCol, waveRgb, smoothstep(0.0, 0.18, waterAlpha));
  float outAlpha = max(waterAlpha, shadowAlpha);

  // ---- Glistening Receding Micro-Droplets (optional sparkle as tide ebbs!) ----
  float ebbWet = clamp(uWetness - level, 0.0, 1.0) * uSparkle;
  float exposed = 1.0 - smoothstep(-6.0, 4.0, dPx);
  if (ebbWet > 0.01 && exposed > 0.05) {
    vec2 g = (px / 28.0) + vec2(uSeed * 9.0, -ebbWet * 0.25);
    vec2 cell = floor(g);
    vec2 f = fract(g) - 0.5;
    vec2 jitter = (hash2(cell) - 0.5) * 0.62;
    float r = 0.08 + 0.10 * hash(cell + 3.1);
    float dist = length(f - jitter);
    float drop = smoothstep(r, r * 0.25, dist) * step(0.44, hash(cell + 7.7));
    float glint = smoothstep(r * 0.45, 0.0, length(f - jitter + vec2(r * 0.28, r * 0.28))) * drop;
    float beadAlpha = drop * ebbWet * exposed * 0.78;
    vec3 beadCol = mix(foamTint, vec3(1.0), glint);
    outRgb = mix(outRgb, beadCol, beadAlpha * (1.0 - waterAlpha * 0.8));
    outAlpha = clamp(max(outAlpha, beadAlpha), 0.0, 0.92);
  }

  gl_FragColor = vec4(clamp(outRgb, 0.0, 1.0) * outAlpha, outAlpha);
}
`;
