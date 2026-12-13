import type {CSSProperties} from 'react';
import {fmt, pct} from '../../format';
import {Icon} from '../../ui/Icon';
import {RISK, valued, type Bucket} from '../../model';
import type {Row} from '../../types';
import {leaderPoints, ringLabels, ringSegments, RING, RING_VIEW} from './ringLayout';
import {allocationTooltip} from '../../../portfolioGrouping';
import {useAllocationLabelTooltip} from '../../../AllocationLabelTooltip';

const {radius: R, stroke: W, center: C} = RING;
const VB = RING_VIEW;

type RingProps = {groups: Bucket[]; total: number; gross: number; base: string; filtered: boolean; dimension: string; dimLabel: string; moving: boolean; selection: string | null; onPick: (key: string) => void; onDim: (step: number) => void};

export function Ring({groups, total, gross, base, filtered, dimension, dimLabel, moving, selection, onPick, onDim}: RingProps) {
  const segs = ringSegments(groups, total);
  const marks = total > 0 ? ringLabels(segs, total) : [];
  const {target, trigger, render} = useAllocationLabelTooltip(dimension, moving);
  const named = new Set(marks.map(l => l.key));
  let detail = '';
  if (target) {
    const group = groups.find(g => g.key === target.key);
    const remainder = marks.find(l => l.key === null);
    if (group && group.value > 0) detail = allocationTooltip(group.label, group.rows, base, gross, total);
    else if (target.key === null && remainder) {
      const rows = segs.filter(s => !named.has(s.g.key)).flatMap(s => s.g.rows);
      detail = allocationTooltip(remainder.text, rows, base, gross, total);
    }
  }
  return <div className={'ring' + (!segs.length ? ' is-empty' : '')}>
    <svg className={'donut' + (selection ? ' has-sel' : '')} viewBox="0 0 240 240" role="group" aria-label="资产配置扇区">
      <g className="spin"><circle className="ring-tick" cx={C} cy={C} r="117"/></g>
      <circle className="ring-in" cx={C} cy={C} r="76"/>
      {segs.map((s) => <g key={s.g.key} className={'ring-seg' + (selection === s.g.key ? ' is-sel' : '')}
        role="button" tabIndex={named.has(s.g.key) ? -1 : 0} aria-label={s.g.label} aria-pressed={selection === s.g.key}
        onClick={() => onPick(s.g.key)} onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') {e.preventDefault(); onPick(s.g.key);} }}
        style={{'--dx': (Math.cos(s.mid) * 9).toFixed(2) + 'px', '--dy': (Math.sin(s.mid) * 9).toFixed(2) + 'px', '--i': s.i} as CSSProperties}>
        <circle cx={C} cy={C} r={R} pathLength={1000} fill="none" stroke={s.g.color} strokeWidth={W} strokeDasharray={`${s.len.toFixed(2)} 1000`} transform={`rotate(${s.start.toFixed(3)} ${C} ${C})`} style={{'--len': s.len.toFixed(2)} as CSSProperties}/>
      </g>)}
      <g className="ring-leaders">{marks.map((l) => <polyline key={l.key ?? 'rest'} className={'lead' + (selection !== null && selection === l.key ? ' is-sel' : '')}
        points={leaderPoints(l, selection !== null && selection === l.key).map((p) => p.map((v) => v.toFixed(1)).join(',')).join(' ')}/>)}</g>
    </svg>
    <div className="ring-center">
      <small>{filtered ? '当前筛选' : '已估值资产'}</small>
      <strong>{fmt(total)}</strong>
      <span>ASSET ALLOCATION</span>
      <span className="dim-sw" role="group" aria-label="分布维度">
        <button onClick={() => onDim(-1)} aria-label="上一个分布维度"><Icon name="left"/></button>
        <b aria-live="polite">{dimLabel}</b>
        <button onClick={() => onDim(1)} aria-label="下一个分布维度"><Icon name="right"/></button>
      </span>
    </div>
    {!segs.length && <p className="ring-empty">{filtered ? '当前筛选没有可估值的资产' : '导入持仓或配置账户后，这里显示资产配置'}</p>}
    <div className="ring-labels">{marks.map((l, r) => {
      const ex = C + l.side * 146;
      const pos: CSSProperties = l.side > 0 ? {left: Math.round(VB.left + (ex + 4) * VB.scale)} : {right: Math.round(VB.width - VB.left - (ex - 4) * VB.scale), alignItems: 'flex-end'};
      const style = {'--c': l.color, '--r': r, top: Math.round(VB.top + l.y * VB.scale - (l.small ? 16 : 27)), ...pos} as CSSProperties;
      const body = <><b>{l.text}</b><strong>{pct(l.share * 100)}</strong></>;
      return l.key === null
        ? <span key="rest" className={'rl is-more' + (l.small ? ' is-sm' : '')} style={style} tabIndex={0} {...trigger(null, l.side)}>{body}</span>
        : <button key={l.key} className={'rl' + (selection === l.key ? ' is-sel' : '') + (l.small ? ' is-sm' : '')} style={style} {...trigger(l.key, l.side)} aria-pressed={selection === l.key} aria-label={`筛选 ${l.text}，占 ${pct(l.share * 100)}`} onClick={() => onPick(l.key!)}>{body}</button>;
    })}</div>
    {render(detail)}
  </div>;
}

export function Stats({rows, selection, live, onPick}: {rows: Row[]; selection: string | null; live: boolean; onPick: (riskLabel: string) => void}) {
  const sum = rows.reduce((n, h) => n + (valued(h) ? Number(h.base_value) : 0), 0);
  return <div className={'stats' + (live ? ' is-live' : '')}>
    <div className="stats-head"><span>RISK STATUS</span><strong>风险分布</strong></div>
    {Object.entries(RISK).map(([key, r], i) => {
      const value = rows.filter((h) => h.risk === key && valued(h)).reduce((n, h) => n + Number(h.base_value), 0);
      const share = sum ? value / sum : 0;
      return <button key={key} className={'stat' + (selection && selection !== r.label ? ' is-dim' : '')} style={{'--c': r.color, '--r': i} as CSSProperties} aria-pressed={selection === r.label} aria-label={`按风险筛选：${r.label}，占 ${pct(share * 100)}`} onClick={() => onPick(r.label)}>
        <span className="k">{r.en}</span><span className="bar"><b style={{'--w': (share * 100).toFixed(1) + '%'} as CSSProperties}/></span><strong>{pct(share * 100)}<small>{r.label} · {fmt(value)}</small></strong>
      </button>;
    })}
    <p>悬停图外标签可查看标的和占比。点击扇区、标签或风险条可筛选持仓。待分类资产保留在分母内。风险标签是个人管理分类，不代表保本或投资建议。</p>
  </div>;
}
