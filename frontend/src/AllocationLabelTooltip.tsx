import {useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type FocusEvent, type PointerEvent} from 'react';
import {createPortal} from 'react-dom';
import {placeAllocationTooltip} from './portfolioGrouping';
import './allocationLabelTooltip.css';

type Side = 1 | -1;
type Target = {key: string | null; anchor: HTMLElement; side: Side; leaving: boolean};

export function useAllocationLabelTooltip(dimension: string, moving: boolean) {
  const id = useId();
  const [target, setTarget] = useState<Target | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const dismissed = useRef<HTMLElement | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const keep = useCallback(() => window.clearTimeout(timer.current), []);
  const close = useCallback(() => {
    keep();
    setTarget(current => {
      if (!moving || !current) return null;
      return current.leaving ? current : {...current, leaving: true};
    });
  }, [keep, moving]);
  const leave = () => {
    keep();
    timer.current = window.setTimeout(close, 150);
  };
  useLayoutEffect(() => { keep(); dismissed.current = null; setTarget(null); return keep; }, [dimension, keep]);
  useLayoutEffect(() => {
    if (target && !target.anchor.isConnected) setTarget(null);
  });

  const anchor = target?.anchor;
  useEffect(() => {
    if (!anchor) return;
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { dismissed.current = anchor; close(); }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [anchor, close]);

  useLayoutEffect(() => {
    if (!target?.leaving) return;
    let active = true;
    const transitions = moving ? (panel.current?.getAnimations() ?? []) : [];
    Promise.allSettled(transitions.map(t => t.finished)).then(() => {
      if (active) setTarget(current => current === target ? null : current);
    });
    return () => { active = false; };
  }, [target, moving]);

  function trigger(key: string | null, side: Side = 1) {
    const show = (anchor: HTMLElement) => {
      keep();
      if (target?.anchor !== anchor || target.leaving) setTarget({key, anchor, side, leaving: false});
    };
    const hover = (event: PointerEvent<HTMLElement>) => {
      if (event.pointerType !== 'touch' && dismissed.current !== event.currentTarget) show(event.currentTarget);
    };
    return {
      'aria-describedby': target && !target.leaving && target.key === key ? id : undefined,
      onPointerEnter(event: PointerEvent<HTMLElement>) {
        dismissed.current = null;
        hover(event);
      },
      // A filter or scroll can move this same label under a stationary pointer.
      onPointerMove: hover,
      onFocus(event: FocusEvent<HTMLElement>) {
        if (event.currentTarget.matches(':focus-visible')) show(event.currentTarget);
      },
      onPointerLeave: leave,
      onBlur(event: FocusEvent<HTMLElement>) {
        if (dismissed.current === event.currentTarget) dismissed.current = null;
        if (!(event.relatedTarget instanceof Node && panel.current?.contains(event.relatedTarget))) leave();
      },
    };
  }
  const render = (html: string) => target && html ? createPortal(
    <LabelTooltip id={id} panel={panel} anchor={target.anchor} side={target.side} html={html} moving={moving}
      leaving={target.leaving} keep={keep} leave={leave} close={close}/>, document.body, JSON.stringify(target.key)) : null;
  return {target, trigger, render};
}

function LabelTooltip({id, panel, anchor, side, html, moving, leaving, keep, leave, close}: {
  id: string; panel: React.RefObject<HTMLDivElement | null>; anchor: HTMLElement; side: Side; html: string;
  moving: boolean; leaving: boolean; keep: () => void; leave: () => void; close: () => void;
}) {
  useLayoutEffect(() => {
    const el = panel.current!;
    const position = () => {
      const rect = anchor.getBoundingClientRect();
      const width = document.documentElement.clientWidth, height = window.innerHeight;
      if (rect.bottom <= 0 || rect.top >= height || rect.right <= 0 || rect.left >= width) { close(); return; }
      const gap = 12, margin = 12, panelWidth = el.offsetWidth;
      const right = width - rect.right - gap - margin, left = rect.left - gap - margin;
      let x, y, edge;
      if (Math.max(left, right) >= panelWidth) {
        const placeRight = right >= panelWidth && (side === 1 || left < panelWidth);
        el.style.maxHeight = '';
        x = placeRight ? rect.right + gap : rect.left - gap - panelWidth;
        y = rect.top + (rect.height - el.offsetHeight) / 2;
        edge = placeRight ? 'right' : 'left';
      } else {
        const below = height - rect.bottom - gap - margin, above = rect.top - gap - margin;
        const placeBelow = below >= above;
        el.style.maxHeight = Math.max(1, Math.floor(Math.max(above, below))) + 'px';
        x = rect.left + (rect.width - panelWidth) / 2;
        y = placeBelow ? rect.bottom + gap : rect.top - gap - el.offsetHeight;
        edge = placeBelow ? 'below' : 'above';
      }
      el.dataset.edge = edge;
      placeAllocationTooltip([x, y], [panelWidth, el.offsetHeight], [width, height], el, window.devicePixelRatio);
    };
    position();
    const observer = new ResizeObserver(position);
    observer.observe(el);
    observer.observe(anchor);
    const scroll = (event: Event) => {
      if (!(event.target instanceof Node && el.contains(event.target))) position();
    };
    window.addEventListener('scroll', scroll, true);
    window.addEventListener('resize', position);
    return () => {
      observer.disconnect();
      window.removeEventListener('scroll', scroll, true);
      window.removeEventListener('resize', position);
    };
  }, [anchor, side, html, panel, close]);
  // allocationTooltip escapes imported instrument names, platform labels and currency.
  return <div ref={panel} id={id} className="allocation-label-tooltip" role="tooltip" aria-hidden={leaving || undefined}
    data-moving={moving} data-leaving={leaving} onPointerEnter={keep} onPointerLeave={leave}
    dangerouslySetInnerHTML={{__html: html}}/>;
}
