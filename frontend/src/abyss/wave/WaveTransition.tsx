// Lazy-loaded ocean wave transition overlay + synchronized live-DOM droplet refraction lens.
// Controlled directly from 备份与设置 -> INTERFACE 界面 (no floating debug overlay).
import {useCallback, useEffect, useRef, useState, type RefObject} from 'react';
import {useMotion} from '../motion';
import type {RenderPath} from '../sceneGl';
import {useNav} from '../shell/nav';
import {PAGES, type Page} from '../types';
import {WaveRenderer, type WaveDirMode, type WaveFrameState} from './waveEngine';
import {loadDroplets, loadNormalUrl} from './loadDroplets';
import {loadWaveConfig, setWaveReadiness, subscribeWaveConfig, subscribeWaveReplay, type WaveConfig} from './waveFlag';
import './wave.css';

type Props = {
  stageRef: RefObject<HTMLElement | null>;
  pagesRef: RefObject<HTMLDivElement | null>;
};

function resolveDirMode(direction: WaveConfig['direction'], from: Page, to: Page): WaveDirMode {
  if (direction === 'bottom-up') return 0;
  if (direction === 'top-down') return 1;
  if (direction === 'left-right') return 2;
  if (direction === 'right-left') return 3;
  // 'auto': moving down the menu surges up from bottom; moving up cascades from top.
  const fromIdx = PAGES.indexOf(from);
  const toIdx = PAGES.indexOf(to);
  return toIdx >= fromIdx ? 0 : 1;
}

export default function WaveTransition({stageRef, pagesRef}: Props) {
  const {moving} = useMotion();
  const {page, registerTransition} = useNav();
  const [config, setConfig] = useState<WaveConfig>(() => loadWaveConfig());
  const [renderPath, setRenderPath] = useState<RenderPath | 'unavailable' | null>(null);
  const [svgNormalUrl, setSvgNormalUrl] = useState<string | null>(null);
  const [lensReady, setLensReady] = useState(false);

  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rendererRef = useRef<WaveRenderer | null>(null);
  const dispRef = useRef<SVGFEDisplacementMapElement>(null);
  const offsetRef = useRef<SVGFEOffsetElement>(null);
  const configRef = useRef(config);
  configRef.current = config;
  const pageRef = useRef(page);
  pageRef.current = page;
  const filterAppliedRef = useRef(false);
  const lensHeight = useRef(0);

  const clearDomFilter = useCallback(() => {
    if (!filterAppliedRef.current) return;
    const pagesEl = pagesRef.current;
    if (pagesEl) pagesEl.style.filter = '';
    filterAppliedRef.current = false;
    dispRef.current?.setAttribute('scale', '0');
    offsetRef.current?.setAttribute('dy', '0');
  }, [pagesRef]);

  const applyCanvasBounds = useCallback((scope: WaveConfig['scope']) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    if (scope === 'stage' && stageRef.current) {
      const rect = stageRef.current.getBoundingClientRect();
      canvas.style.left = `${Math.max(0, Math.floor(rect.left))}px`;
      canvas.style.top = '0px';
      canvas.style.width = `${Math.max(1, Math.ceil(window.innerWidth - Math.max(0, rect.left)))}px`;
      canvas.style.height = '100vh';
    } else {
      canvas.style.left = '0px';
      canvas.style.top = '0px';
      canvas.style.width = '100vw';
      canvas.style.height = '100vh';
    }
    rendererRef.current?.resize();
  }, [stageRef]);

  const handleFrame = useCallback((state: WaveFrameState) => {
    const cfg = configRef.current;
    const pagesEl = pagesRef.current;
    // Full-DOM SVG feDisplacementMap stalls CPU software rasterizers; keep the WebGL 3D droplets.
    const allowLens = cfg.domRefraction && dispRef.current;
    if (!pagesEl || !allowLens || !state.running || state.refractionScale <= 0.25) {
      clearDomFilter();
      return;
    }
    if (!filterAppliedRef.current) {
      lensHeight.current = pagesEl.clientHeight || window.innerHeight;
      pagesEl.style.filter = 'url(#folio-wave-refract)';
      filterAppliedRef.current = true;
    }
    dispRef.current?.setAttribute('scale', state.refractionScale.toFixed(2));
    const slidePx = state.dropletSlideY * lensHeight.current;
    offsetRef.current?.setAttribute('dy', slidePx.toFixed(2));
  }, [clearDomFilter, pagesRef]);

  useEffect(() => subscribeWaveConfig(setConfig), []);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const renderer = new WaveRenderer(canvas, configRef.current, setRenderPath, handleFrame);
    rendererRef.current = renderer;
    return () => {
      renderer.destroy();
      rendererRef.current = null;
      clearDomFilter();
    };
  }, [handleFrame, clearDomFilter]);

  const rendererReady = renderPath !== null && renderPath !== 'unavailable';
  const useLens = config.domRefraction && rendererReady && renderPath !== 'software';
  useEffect(() => {
    if (!useLens || svgNormalUrl !== null) return;
    let cancelled = false;
    void loadDroplets().then(loadNormalUrl).then(async url => {
      if (!url) return '';
      const image = new Image();
      image.src = url;
      await image.decode();
      return url;
    }).catch(() => '').then(url => { if (!cancelled) setSvgNormalUrl(url); });
    return () => { cancelled = true; };
  }, [useLens, svgNormalUrl]);

  // The compositor compiles the live-page displacement pass separately from
  // WebGL. Paint it at subpixel strength on its actual layer before navigation.
  useEffect(() => {
    const pages = pagesRef.current;
    if (!useLens || !svgNormalUrl || lensReady || !pages) return;
    let frame = 0;
    const warm = () => {
      if (frame === 10) {
        clearDomFilter();
        setLensReady(true);
        return;
      }
      filterAppliedRef.current = true;
      pages.style.filter = 'url(#folio-wave-refract)';
      dispRef.current?.setAttribute('scale', (0.1 + frame * 0.01).toFixed(2));
      offsetRef.current?.setAttribute('dy', (frame * 0.002).toFixed(3));
      frame++;
      raf = requestAnimationFrame(warm);
    };
    let raf = requestAnimationFrame(warm);
    return () => { cancelAnimationFrame(raf); clearDomFilter(); };
  }, [useLens, svgNormalUrl, lensReady, pagesRef, clearDomFilter]);

  useEffect(() => {
    rendererRef.current?.setConfig(config);
    applyCanvasBounds(config.scope);
    if (!config.active || !config.domRefraction) clearDomFilter();
  }, [config, applyCanvasBounds, clearDomFilter]);

  useEffect(() => {
    const onResize = () => applyCanvasBounds(configRef.current.scope);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [applyCanvasBounds]);

  // The regular wipe remains functional while the renderer is starting.
  const waveEngaged = config.active && moving && rendererReady && (!useLens || svgNormalUrl === '' || lensReady);
  useEffect(() => {
    document.documentElement.classList.toggle('wave-mode-active', waveEngaged);
    setWaveReadiness(waveEngaged ? 'ready' : renderPath === 'unavailable' ? 'unavailable' : 'loading');
    if (!waveEngaged) {
      rendererRef.current?.abort(true);
      clearDomFilter();
    }
    return () => {
      document.documentElement.classList.remove('wave-mode-active');
      setWaveReadiness('loading');
    };
  }, [waveEngaged, renderPath, clearDomFilter]);

  // Register transition interceptor into NavProvider ONLY when wave mode is engaged.
  useEffect(() => {
    if (!waveEngaged) {
      registerTransition(null);
      return;
    }
    registerTransition((from, to, commit) => {
      applyCanvasBounds(configRef.current.scope);
      const dirMode = resolveDirMode(configRef.current.direction, from, to);
      rendererRef.current?.trigger(dirMode, commit);
    });
    return () => registerTransition(null);
  }, [waveEngaged, registerTransition, applyCanvasBounds]);

  // Allow 备份与设置 -> 界面 to trigger an in-place transition preview on demand.
  useEffect(() => {
    if (!waveEngaged) return;
    return subscribeWaveReplay(() => {
      applyCanvasBounds(configRef.current.scope);
      const dirMode = resolveDirMode(configRef.current.direction, pageRef.current, pageRef.current);
      rendererRef.current?.trigger(dirMode);
    });
  }, [waveEngaged, applyCanvasBounds]);

  return (
    <>
      <canvas ref={canvasRef} className="wave-canvas" aria-hidden="true"/>
      {svgNormalUrl && (
        <svg className="wave-svg-defs" aria-hidden="true" width="0" height="0">
          <defs>
            <filter id="folio-wave-refract" x="-4%" y="-4%" width="108%" height="108%" colorInterpolationFilters="sRGB">
              <feImage href={svgNormalUrl} result="dropMap" preserveAspectRatio="none" x="0%" y="0%" width="100%" height="100%"/>
              <feOffset ref={offsetRef} in="dropMap" dx="0" dy="0" result="shiftedMap"/>
              <feDisplacementMap ref={dispRef} in="SourceGraphic" in2="shiftedMap" scale="0" xChannelSelector="R" yChannelSelector="G"/>
            </filter>
          </defs>
        </svg>
      )}
    </>
  );
}
