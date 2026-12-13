import {memo, useEffect, useMemo, useRef} from 'react';
import {Ocean} from '../ocean';
import {useMotion} from '../motion';

/** Seeded so the bubbles keep their places between renders and reloads. */
function bubbles(n: number, seed: number) {
  let s = seed;
  const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647);
  return Array.from({length: n}, () => {
    const size = 4 + rnd() * 16;
    return {left: (rnd() * 100).toFixed(1) + '%', size: size.toFixed(1) + 'px', duration: (14 + rnd() * 16).toFixed(1) + 's', delay: '-' + (rnd() * 30).toFixed(1) + 's', opacity: (0.25 + rnd() * 0.45).toFixed(2)};
  });
}

export const Sea = memo(function Sea() {
  const canvas = useRef<HTMLCanvasElement>(null);
  const ocean = useRef<Ocean | null>(null);
  const {moving} = useMotion();
  const dots = useMemo(() => bubbles(22, 11), []);
  useEffect(() => {
    ocean.current = new Ocean(canvas.current!);
    const scroll = () => ocean.current?.setDive(Math.min(0.5, scrollY / 2200));
    addEventListener('scroll', scroll, {passive: true});
    return () => { removeEventListener('scroll', scroll); ocean.current?.destroy(); ocean.current = null; };
  }, []);
  useEffect(() => { moving ? ocean.current?.start() : ocean.current?.still(); }, [moving]);
  return <>
    <canvas id="ocean" ref={canvas} aria-hidden="true"/>
    <div className="sea-shade" aria-hidden="true"/>
    <div className="giant" aria-hidden="true"><span>PORTFOLIO RELOAD · PORTFOLIO RELOAD · PORTFOLIO RELOAD · PORTFOLIO RELOAD · </span><span>COLOR YOUR POSITION · COLOR YOUR POSITION · COLOR YOUR POSITION · COLOR YOUR POSITION · </span></div>
    <div className="bubbles" aria-hidden="true">{dots.map((b, i) => <i key={i} className="bubble" style={{left: b.left, width: b.size, height: b.size, animationDuration: b.duration, animationDelay: b.delay, opacity: b.opacity}}/>)}</div>
  </>;
});
