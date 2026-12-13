// Step dialog: a native <dialog> (top layer, Esc closes it, focus stays inside). Steps swap the body
// with a short rise. Short windows make the body and lists scroll; the edge that still hides content
// fades, and the fade grows with the hidden amount so a few pixels off are barely dimmed.
import {useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode} from 'react';
import {createPortal} from 'react-dom';
import {useMotion} from '../motion';
import {Icon, type IconName} from './Icon';

export type DialogAction = {label: string; kind?: 'primary' | 'ghost' | 'danger' | 'ink'; icon?: IconName; onClick: (close: () => void) => void; disabled?: boolean; note?: string; sm?: boolean};

function edges(el: HTMLElement) {
  const up = Math.max(0, Math.min(22, el.scrollTop));
  const down = Math.max(0, Math.min(28, el.scrollHeight - el.clientHeight - el.scrollTop));
  el.style.setProperty('--fu', up + 'px');
  el.style.setProperty('--fd', down + 'px');
  el.classList.toggle('is-clipped', up > 1 || down > 1);
}

type Props = {tag: string; title: string; wide?: boolean; busy?: boolean; stepKey?: string | number; onClose: () => void; actions?: DialogAction[]; children: ReactNode; error?: string};

export function Dialog({tag, title, wide = false, busy = false, stepKey, onClose, actions = [], children, error}: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const {moving} = useMotion();
  const [out, setOut] = useState(false);
  const closing = useRef(false);
  const closeTimer = useRef<number | undefined>(undefined);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const close = useCallback(() => {
    if (closing.current) return;
    closing.current = true;
    setOut(true);
    closeTimer.current = window.setTimeout(() => onCloseRef.current(), moving ? 190 : 0);
  }, [moving]);

  useEffect(() => {
    const dialog = ref.current!;
    const trigger = document.activeElement as HTMLElement | null;
    dialog.showModal();
    return () => {
      window.clearTimeout(closeTimer.current);
      if (dialog.open) dialog.close();
      if (trigger?.isConnected) trigger.focus({preventScroll: true});
    };
  }, []);

  // Fades: measure on resize, on content changes, on scroll and once each step's slide-in ends.
  useEffect(() => {
    const dialog = ref.current!;
    let frame = 0;
    const refit = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => dialog.querySelectorAll<HTMLElement>('.am-body, .am-checks, .am-sum').forEach(edges)); };
    const onScroll = (e: Event) => { if (e.target instanceof HTMLElement && e.target.matches('.am-body, .am-checks, .am-sum')) edges(e.target); };
    const watch = new MutationObserver(refit);
    if (bodyRef.current) watch.observe(bodyRef.current, {childList: true, subtree: true, characterData: true});
    dialog.addEventListener('scroll', onScroll, true);
    dialog.addEventListener('animationend', refit);
    dialog.addEventListener('animationcancel', refit);
    addEventListener('resize', refit);
    refit();
    return () => {
      cancelAnimationFrame(frame);
      watch.disconnect();
      dialog.removeEventListener('scroll', onScroll, true);
      dialog.removeEventListener('animationend', refit);
      dialog.removeEventListener('animationcancel', refit);
      removeEventListener('resize', refit);
    };
  }, []);

  // A new step replays the body's rise.
  const first = useRef(true);
  useLayoutEffect(() => {
    const body = bodyRef.current;
    if (!body) return;
    if (first.current) { first.current = false; body.classList.add('is-swap'); return; }
    body.classList.remove('is-swap');
    void body.offsetWidth;
    body.classList.add('is-swap');
    body.scrollTop = 0;
  }, [stepKey]);

  return createPortal(<dialog ref={ref} className={'amodal' + (wide ? ' is-wide' : '') + (out ? ' is-out' : '')} aria-label={title} aria-busy={busy}
    onCancel={(e) => { e.preventDefault(); if (!busy) close(); }}>
    <div className="am-box">
      <h2 className="title-band am-head"><span className="tb-tag">{tag}</span><span className="am-title">{title}</span><span className="tb-end"/></h2>
      <button className="am-x" aria-label="关闭" disabled={busy} onClick={close}><Icon name="x" size={18}/></button>
      <div className="am-body" ref={bodyRef}>
        {children}
        {error && <div className="am-error" role="alert"><Icon name="alert" size={18}/><span>{error}</span></div>}
      </div>
      {actions.length > 0 && <div className="am-actions">
        {actions.map((a, i) => <ActionButton key={i} action={a} busy={busy} close={close}/>)}
      </div>}
    </div>
  </dialog>, document.body);
}

function ActionButton({action: a, busy, close}: {action: DialogAction; busy: boolean; close: () => void}) {
  const disabled = !!a.disabled || busy;
  return <>
    {a.note && a.disabled && <span className="am-why">{a.note}</span>}
    <button className={`btn btn-${a.kind || 'ghost'}${a.sm ? ' btn-sm' : ''}`} disabled={disabled} onClick={() => a.onClick(close)}>
      {a.icon && <Icon name={busy && a.kind !== 'ghost' ? 'loader' : a.icon} size={15} className={busy && a.kind !== 'ghost' ? 'spinning' : ''}/>}{a.label}
    </button>
  </>;
}

/** A cancel button that closes with the dialog's own exit animation. */
export const cancelAction = (label = '取消'): DialogAction => ({label, kind: 'ghost', onClick: (close) => close()});
