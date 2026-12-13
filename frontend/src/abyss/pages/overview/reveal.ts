// Entrance and reorder motion for long lists, without re-running on every 5-second poll.
import {useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject} from 'react';

/** Rows and cards slide in the first time they scroll into view. */
export function useReveal(moving: boolean) {
  const [seen, setSeen] = useState<Map<string, number>>(() => new Map());
  const seenRef = useRef(seen);
  seenRef.current = seen;
  const ids = useRef(new WeakMap<Element, string>());
  const elements = useRef(new Map<string, HTMLElement>());
  const io = useRef<IntersectionObserver | null>(null);
  useEffect(() => {
    io.current = new IntersectionObserver((entries) => {
      const fresh = entries.filter((e) => e.isIntersecting).map((e) => e.target).sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
      if (!fresh.length) return;
      fresh.forEach((el) => io.current?.unobserve(el));
      setSeen((prev) => {
        const next = new Map(prev);
        fresh.forEach((el, i) => { const id = ids.current.get(el); if (id && !next.has(id)) next.set(id, Math.min(i, 8)); });
        return next;
      });
    }, {rootMargin: '0px 0px -5% 0px'});
    elements.current.forEach((el, id) => { if (!seenRef.current.has(id)) io.current?.observe(el); });
    return () => io.current?.disconnect();
  }, []);
  const bind = useCallback((id: string) => (el: HTMLElement | null) => {
    const previous = elements.current.get(id);
    if (previous) io.current?.unobserve(previous);
    if (!el) { elements.current.delete(id); return; }
    elements.current.set(id, el);
    ids.current.set(el, id);
    if (!seenRef.current.has(id)) io.current?.observe(el);
  }, []);
  const cls = (id: string) => (!moving ? '' : seen.has(id) ? ' is-in' : ' is-wait');
  const order = (id: string) => seen.get(id) ?? 0;
  return {bind, cls, order};
}

/** After a filter change, items that stay glide from their old place (FLIP). */
export function useFlip(container: RefObject<HTMLElement | null>, key: string, moving: boolean) {
  const last = useRef(new Map<string, {x: number; y: number}>());
  useLayoutEffect(() => {
    const root = container.current;
    if (!root) return;
    const animations: Animation[] = [];
    const next = new Map<string, {x: number; y: number}>();
    root.querySelectorAll<HTMLElement>('[data-flip]').forEach((el) => {
      const id = el.dataset.flip!;
      const now = {x: el.offsetLeft, y: el.offsetTop};
      next.set(id, now);
      const before = last.current.get(id);
      if (!moving || !before) return;
      const dx = before.x - now.x, dy = before.y - now.y;
      if (Math.abs(dx) > 1 || Math.abs(dy) > 1) animations.push(el.animate([{transform: `translate(${dx}px, ${dy}px)`}, {transform: 'none'}], {duration: 460, easing: 'cubic-bezier(.2,1.15,.35,1)'}));
    });
    last.current = next;
    return () => animations.forEach((animation) => animation.cancel());
  }, [container, key, moving]);
}
