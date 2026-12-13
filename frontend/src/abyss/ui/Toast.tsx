import {createContext, useCallback, useContext, useEffect, useRef, useState, type CSSProperties, type ReactNode} from 'react';
import {Icon} from './Icon';

export type ToastKind = 'info' | 'ok' | 'error';
export type ToastInput = {title: string; text?: string; kind?: ToastKind; action?: {label: string; run: () => void}};
type Item = ToastInput & {id: number; out: boolean; life: number};

const ToastContext = createContext<(t: ToastInput) => void>(() => {});
export const useToast = () => useContext(ToastContext);

/** One toast at a time: a new one replaces the old. Errors stay longer and are announced at once. */
export function ToastProvider({children}: {children: ReactNode}) {
  const [items, setItems] = useState<Item[]>([]);
  const seq = useRef(0);
  const timers = useRef(new Map<number, number[]>());
  const drop = useCallback((id: number) => {
    setItems((list) => list.map((t) => (t.id === id ? {...t, out: true} : t)));
    timers.current.get(id)?.forEach(clearTimeout);
    const remove = window.setTimeout(() => { setItems((list) => list.filter((t) => t.id !== id)); timers.current.delete(id); }, 300);
    timers.current.set(id, [remove]);
  }, []);
  const show = useCallback((input: ToastInput) => {
    const id = ++seq.current;
    const life = input.kind === 'error' ? 9000 : input.action ? 7000 : 5200;
    setItems((list) => [...list.filter((t) => !t.out).map((t) => ({...t, out: true})), {...input, id, out: false, life}]);
    for (const [old, ts] of timers.current) {
      if (old === id) continue;
      ts.forEach(clearTimeout);
      timers.current.set(old, [window.setTimeout(() => setItems((list) => list.filter((t) => t.id !== old)), 300)]);
    }
    timers.current.set(id, [window.setTimeout(() => drop(id), life)]);
  }, [drop]);
  useEffect(() => () => timers.current.forEach((ts) => ts.forEach(clearTimeout)), []);
  return <ToastContext.Provider value={show}>
    {children}
    <div className="toasts" aria-live="polite">
      {items.map((t) => <div key={t.id} className={'toast toast-' + (t.kind || 'info') + (t.out ? ' is-out' : '')} role={t.kind === 'error' ? 'alert' : 'status'} style={{'--life': t.life + 'ms'} as CSSProperties}>
        <span className="toast-ico"><Icon name={t.kind === 'error' ? 'alert' : t.kind === 'ok' ? 'check' : 'arrow'} size={18}/></span>
        <div><strong>{t.title}</strong>{t.text && <p>{t.text}</p>}</div>
        {t.action && <button className="toast-act" onClick={() => { t.action!.run(); drop(t.id); }}>{t.action.label}</button>}
        <button className="toast-x" onClick={() => drop(t.id)} aria-label="关闭提示"><Icon name="x" size={14}/></button>
        <i className="toast-timer"/>
      </div>)}
    </div>
  </ToastContext.Provider>;
}
