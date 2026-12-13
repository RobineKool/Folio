import type {CSSProperties, ReactNode} from 'react';
import {CountUp} from '../motion';
import {Icon} from './Icon';

export type HubStat = {code: string; label: string; value: number | string | null; unit?: string; foot: string; digits?: number; sign?: boolean; tone?: 'gain' | 'loss' | 'warn' | 'danger'; onClick?: () => void};

export function Hub({stats}: {stats: HubStat[]}) {
  return <section className="hub" aria-label="概况">{stats.map((s, i) => {
    const Tag = s.onClick ? 'button' : 'div';
    return <Tag key={s.code} className={`hub-slab hs-${i + 1}${typeof s.value === 'string' ? ' is-text' : ''}${s.tone ? ' tone-' + s.tone : ''}`}
      style={{'--f': i} as CSSProperties} onClick={s.onClick}>
      <i className="flash" aria-hidden="true"/><span className="s-code">{s.code}</span><span className="s-label">{s.label}</span>
      <span className="s-value"><strong>{typeof s.value === 'string' ? s.value : <CountUp value={s.value} digits={s.digits ?? 0} sign={s.sign} delay={200 + i * 100}/>}</strong><small>{s.unit}</small></span>
      <span className="s-foot" title={s.foot}>{s.foot}{s.onClick && <b className="s-go" aria-hidden="true">›</b>}</span>
    </Tag>;
  })}</section>;
}

export function SectionHead({tag, title, count, tools}: {tag: string; title: string; count?: number; tools?: ReactNode}) {
  return <div className="items-head sec-head"><h2 className="title-band"><span className="tb-tag">{tag}</span><span className="tb-text">{title}</span>{count !== undefined && <b className="count">{count}</b>}<span className="tb-end"/></h2>{tools && <div className="tools">{tools}</div>}</div>;
}

export function PageFooter() {
  return <footer><span>个人持仓统计 · 不含交易功能</span><span><Icon name="lock" size={12}/>资料保存在本机</span></footer>;
}

export function ErrorNotice({message, retry}: {message: string; retry?: () => void}) {
  if (!message) return null;
  return <div className="am-error page-error" role="alert"><Icon name="alert"/><span>{message}</span>{retry && <button className="text-link" onClick={retry}>重试</button>}</div>;
}

export function EmptyPanel({children}: {children: ReactNode}) {
  return <div className="pnl page-empty"><Icon name="layers" size={28}/><p>{children}</p></div>;
}
