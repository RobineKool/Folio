import {useState} from 'react';
import {Icon, type IconName} from '../../ui/Icon';
import type {Attention as Item} from '../../model';

const ICON: Record<Item['kind'], IconName> = {error: 'alert', stale: 'clock', review: 'pencil', value: 'info'};
const SHOWN = 3;

/** Every warning says what is wrong and opens the place where it is fixed. */
export function Attention({items, onOpen}: {items: Item[]; onOpen: (item: Item) => void}) {
  const [open, setOpen] = useState(false);
  if (!items.length) return <section className="alert is-clear" aria-label="待处理">
    <div className="alert-head"><b>OK</b><span>ALL CLEAR</span><strong>没有待处理</strong></div>
    <p className="alert-ok">同步、行情和成本都没有需要处理的问题。</p>
  </section>;
  const shown = open ? items : items.slice(0, SHOWN);
  return <section className={'alert' + (open ? ' is-open' : '')} aria-label="待处理">
    <div className="alert-head"><b>!!</b><span>ATTENTION</span><strong>待处理 {items.length}</strong></div>
    <ul>{shown.map((a) => <li key={a.key}>
      <button className="al-item" data-kind={a.kind} title={`${a.title}：${a.text}`} onClick={() => onOpen(a)}>
        <Icon name={ICON[a.kind]} size={18}/><b>{a.title}</b><em>{a.action} ›</em><span>{a.text}</span>
      </button>
    </li>)}</ul>
    {items.length > SHOWN && <button className="al-more" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? '收起' : `还有 ${items.length - SHOWN} 项 ›`}</button>}
  </section>;
}
