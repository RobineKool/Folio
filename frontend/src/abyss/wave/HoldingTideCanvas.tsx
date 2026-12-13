// Lightweight per-holding 2D canvas fed by the single shared offscreen WebGL HoldingTidePool.
// Lazy-loaded ONLY when `?wave=1` lab mode is active and highlight style is "潮汐套印".
import {useEffect, useMemo, useRef} from 'react';
import {holdingTidePool} from './tideEngine';
import {holdingWaveSeed} from './tideSpring';
import {subscribeTidePulse} from './waveFlag';
import './wave.css';

type Props = {
  id: string;
  hovered: boolean;
  view: 'list' | 'cards';
  isFirst?: boolean;
};

export default function HoldingTideCanvas({id, hovered, view, isFirst = false}: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const seed = useMemo(() => holdingWaveSeed(id), [id]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const host = canvas.parentElement;
    const ok = holdingTidePool.register(id, canvas, view, seed, (level) => {
      if (host) host.style.setProperty('--tide-level', level.toFixed(3));
    });
    if (!ok) return;
    holdingTidePool.update(id, hovered, view);
    return () => {
      if (host) host.style.removeProperty('--tide-level');
      holdingTidePool.unregister(id);
    };
    // `hovered` and `view` updates are applied in the effect below to avoid re-registering mid-wave.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, seed]);

  useEffect(() => {
    holdingTidePool.update(id, hovered, view);
  }, [id, hovered, view]);

  useEffect(() => {
    if (!isFirst) return;
    return subscribeTidePulse(() => holdingTidePool.pulse(id));
  }, [id, isFirst]);

  return <canvas ref={canvasRef} className="tide-canvas" aria-hidden="true"/>;
}
