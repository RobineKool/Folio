// Glass crystal: an octahedron projected to 2D. It turns while motion is on and holds one pose otherwise.
import {useEffect, useId, useRef} from 'react';
import {useMotion} from '../motion';

const V = [[0, 1.55, 0], [0, -1.55, 0], [1, 0, 0], [-1, 0, 0], [0, 0, 1], [0, 0, -1]];
const F = [[0, 2, 4], [0, 4, 3], [0, 3, 5], [0, 5, 2], [1, 4, 2], [1, 3, 4], [1, 5, 3], [1, 2, 5]];
const E = [[0, 2], [0, 3], [0, 4], [0, 5], [1, 2], [1, 3], [1, 4], [1, 5], [2, 4], [4, 3], [3, 5], [5, 2]];
const STILL_POSE = 2.4;

export function Crystal({size = 62, cx = 120, cy = 120, speed = 0.36, tilt = 0.32}: {size?: number; cx?: number; cy?: number; speed?: number; tilt?: number}) {
  const {moving, light} = useMotion();
  const id = useId().replace(/:/g, '');
  const faces = useRef<(SVGPathElement | null)[]>([]);
  const edges = useRef<(SVGLineElement | null)[]>([]);
  const time = useRef(STILL_POSE);

  useEffect(() => {
    const draw = (t: number) => {
      const a = t * speed, bob = Math.sin(t * 1.1) * 4;
      const ca = Math.cos(a), sa = Math.sin(a), cb = Math.cos(tilt), sb = Math.sin(tilt);
      const P = V.map(([x, y, z]) => {
        const x1 = x * ca + z * sa, z1 = -x * sa + z * ca;
        const y2 = y * cb - z1 * sb, z2 = y * sb + z1 * cb;
        return [cx + x1 * size, cy + bob - y2 * size, z2];
      });
      F.forEach((f, i) => {
        const [A, B, C] = f.map((k) => P[k]);
        const nz = (B[0] - A[0]) * (C[1] - A[1]) - (B[1] - A[1]) * (C[0] - A[0]);
        const lit = Math.max(0, Math.min(1, 0.35 + ((A[0] + B[0] + C[0]) / 3 - cx) / (size * 2.4) + (cy - (A[1] + B[1] + C[1]) / 3) / (size * 3)));
        const p = faces.current[i];
        if (!p) return;
        p.setAttribute('d', `M${A[0].toFixed(1)} ${A[1].toFixed(1)}L${B[0].toFixed(1)} ${B[1].toFixed(1)}L${C[0].toFixed(1)} ${C[1].toFixed(1)}Z`);
        p.setAttribute('opacity', nz < 0 ? (0.16 + lit * 0.42).toFixed(3) : '0.05');
      });
      E.forEach(([i, j], k) => {
        const l = edges.current[k];
        if (!l) return;
        l.setAttribute('x1', P[i][0].toFixed(1)); l.setAttribute('y1', P[i][1].toFixed(1));
        l.setAttribute('x2', P[j][0].toFixed(1)); l.setAttribute('y2', P[j][1].toFixed(1));
        l.setAttribute('opacity', ((P[i][2] + P[j][2]) / 2 > 0 ? 0.95 : 0.32).toFixed(2));
      });
    };
    draw(time.current);
    if (!moving || light) return;
    // Resume from the pose it stopped at, so switching motion back on does not jump.
    let frame = 0, last = performance.now();
    const tick = (now: number) => {
      time.current += Math.min(0.1, (now - last) / 1000);
      last = now;
      if (!document.hidden) draw(time.current);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [moving, light, size, cx, cy, speed, tilt]);

  return <svg className="crystal" viewBox="0 0 240 300" aria-hidden="true">
    <defs>
      <linearGradient id={id} x1="0" y1="0" x2="0.3" y2="1"><stop offset="0" stopColor="#f2fdff"/><stop offset=".55" stopColor="#7cc8ff"/><stop offset="1" stopColor="#2b5cff"/></linearGradient>
      <filter id={id + 'f'} x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
    </defs>
    <ellipse className="cr-halo" cx={cx} cy={cy + size * 1.9} rx={size * 1.25} ry={size * 0.22}/>
    <g>{F.map((_, i) => <path key={i} ref={(el) => { faces.current[i] = el; }} fill={`url(#${id})`}/>)}</g>
    <g filter={`url(#${id}f)`}>{E.map((_, i) => <line key={i} ref={(el) => { edges.current[i] = el; }}/>)}</g>
  </svg>;
}
