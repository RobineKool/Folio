// The OS and the shared pause switch take precedence over the new UI's effects preference.
import {createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode} from 'react';
import {KEYS, store} from './store';
import {readMotionPreference, shouldUseLightEffects, type MotionPreference} from './motionPreference';
import {useToast} from './ui/Toast';
import {fmt, signed} from './format';

type Motion = {
  moving: boolean; reduced: boolean; paused: boolean; toggle: () => void;
  light: boolean; preference: MotionPreference; choose: (value: MotionPreference) => void;
};
const MotionContext = createContext<Motion>({
  moving: false, reduced: false, paused: true, toggle: () => {},
  light: false, preference: 'auto', choose: () => {},
});
export const useMotion = () => useContext(MotionContext);

const query = () => matchMedia('(prefers-reduced-motion: reduce)');

export function MotionProvider({children}: {children: ReactNode}) {
  const toast = useToast();
  const [preference, setPreference] = useState(() => readMotionPreference(store.get(KEYS.motionPreference)));
  const light = shouldUseLightEffects(preference, navigator);
  const choose = useCallback((value: MotionPreference) => {
    store.set(KEYS.motionPreference, value);
    setPreference(value);
  }, []);
  const [reduced, setReduced] = useState(() => query().matches);
  const [paused, setPaused] = useState(() => store.get(KEYS.motion) === 'off');
  useEffect(() => {
    const q = query();
    const change = (e: MediaQueryListEvent) => setReduced(e.matches);
    q.addEventListener('change', change);
    return () => q.removeEventListener('change', change);
  }, []);
  useLayoutEffect(() => {
    document.documentElement.classList.toggle('motion-paused', paused);
    if (!paused && !reduced) return;
    // Changing transition-duration only affects future transitions. Finish any transition
    // already running (for example a selected holding gliding after a filter change).
    for (const animation of document.getAnimations()) {
      if (animation.playState !== 'running' && !animation.pending) continue;
      try { animation.finish(); } catch { animation.cancel(); }
    }
  }, [paused, reduced]);
  const toggle = useCallback(() => {
    if (reduced) {
      toast({title: '动态视觉跟随系统设置', text: 'Windows 开启了“减少动画”，所以这里保持静止。可在 设置 › 辅助功能 › 视觉效果 › 动画效果 中修改。'});
      return;
    }
    setPaused((p) => { store.set(KEYS.motion, p ? 'on' : 'off'); return !p; });
  }, [reduced, toast]);
  return <MotionContext.Provider value={{moving: !reduced && !paused, reduced, paused, toggle, light, preference, choose}}>{children}</MotionContext.Provider>;
}

/** Counts up once on first show; later changes (a sync, a removal) appear at once. */
export function CountUp({value, digits = 2, sign = false, delay = 0, duration = 900}: {value: number | null; digits?: number; sign?: boolean; delay?: number; duration?: number}) {
  const {moving, light} = useMotion();
  const ref = useRef<HTMLSpanElement>(null);
  const played = useRef(false);
  useLayoutEffect(() => {
    const text = (v: number) => (sign ? signed(v, digits) : fmt(v, digits));
    const el = ref.current;
    if (!el) return;
    if (value === null) { el.textContent = '—'; return; }
    if (played.current || !moving || light || value === 0) { played.current = true; el.textContent = text(value); return; }
    played.current = true;
    let frame = 0;
    const start = performance.now() + delay;
    const tick = (now: number) => {
      const k = Math.min(1, Math.max(0, (now - start) / duration));
      const next = text(value * (1 - Math.pow(1 - k, 4)));
      if (el.textContent !== next) el.textContent = next;
      if (k < 1) frame = requestAnimationFrame(tick);
    };
    el.textContent = text(0);
    const timer = window.setTimeout(() => { frame = requestAnimationFrame(tick); }, delay);
    return () => { window.clearTimeout(timer); cancelAnimationFrame(frame); };
  }, [value, moving, light, digits, sign, delay, duration]);
  // The layout effect owns the text (it runs before paint), so React never fights the animation.
  return <span ref={ref}/>;
}
