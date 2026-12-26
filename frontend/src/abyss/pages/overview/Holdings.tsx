import {partitionChoices} from '../../../partitionProjection';
import {lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type DragEvent} from 'react';
import {fmt, pct, quantity, signed, signedPct, tone} from '../../format';
import {useMotion} from '../../motion';
import {useFolio} from '../../data';
import {AssetTile} from '../../ui/AssetTile';
import {Icon} from '../../ui/Icon';
import {asOfLabel, asOfParts, canProfit, categories, costAction, holdingLocation, isCash, isStale, platform, profitOf, RISK, valuationLabel, type Dim} from '../../model';
import type {SmallFilter} from '../../../portfolioFilters';
import {useNav} from '../../shell/nav';
import type {Row, TagCatalog} from '../../types';
import {loadHighlightStyle, subscribeHighlightStyle, type HighlightStyle} from '../../wave/waveFlag';
import {useFlip, useReveal} from './reveal';

const LazyHoldingTideCanvas = lazy(() => import('../../wave/HoldingTideCanvas'));

export type Filters = {platform: string | null; partition:string|null; risk: string | null; currency: string | null; tag: string | null};
export type Tab = {key: string | null; label: string; en?: string; n: number};
export type HoldingActions = {cost: (h: Row) => void; tags: (h: Row) => void; edit: (h: Row) => void; valuation: (h: Row) => void; profit: (h: Row) => void};

type Props = {
  rows: Row[]; all: Row[]; base: string; names: Record<string, string>; catalog: TagCatalog;
  dim: Dim; tabs: Tab[]; selection: string | null; onSelect: (key: string | null) => void;
  filters: Filters; setFilter: (k: keyof Filters, v: string | null) => void;
  small: SmallFilter; setSmall: (s: SmallFilter) => void; hiddenCount: number; hiddenSum: number;
  query: string; setQuery: (q: string) => void; reset: () => void;
  view: 'list' | 'cards'; setView: (v: 'list' | 'cards') => void;
  picked: string | null; onPick: (id: string) => void; target: string | null;
  actions: HoldingActions; onTrash: (rows?: Row[]) => void; onExport: () => void;
};

const tagChips = (h: Row) => (h.excluded || h.row_kind==='adjustment' ? [] : h.custom_tags || []);

function HoldingHighlight({asset, tide}: {asset: Row; tide?: {id: string; hovered: boolean; view: 'list' | 'cards'}}) {
  return <span className="holding-highlight" aria-hidden="true">
    {tide && <Suspense fallback={null}><LazyHoldingTideCanvas id={tide.id} hovered={tide.hovered} view={tide.view}/></Suspense>}
    <span className="highlight-stamp"><AssetTile asset={asset} imprint/></span>
  </span>;
}

function HoldingTags({h, compact, filter, onFilter}: {h: Row; compact?: boolean; filter?: string | null; onFilter?: (id: string) => void}) {
  const {moving} = useMotion();
  const {showTagGroupNames} = useFolio();
  const strip = useRef<HTMLSpanElement>(null);
  const previous = useRef(h);
  const tags = tagChips(h);
  useLayoutEffect(() => {
    const before = previous.current;
    previous.current = h;
    if (!moving || before === h || before.id !== h.id || !strip.current) return;
    const existing = new Set(tagChips(before).map(t => t.id));
    const added = tagChips(h).filter(t => !existing.has(t.id));
    if (!added.length) return;
    for (const badge of strip.current.children) {
      const id = badge.getAttribute('data-tag');
      const affected = id ? added.some(t => t.id === id) : added.some(t => t.id !== h.custom_tags?.[0]?.id);
      if (affected) badge.animate([
        {opacity: .2, transform: 'translateX(-10px) scale(.92)', boxShadow: 'inset 4px 0 #21e6ef'},
        {opacity: 1, transform: 'translateX(1px) scale(1.025)', boxShadow: 'inset 3px 0 #21e6ef', offset: .55},
        {opacity: 1, transform: 'none', boxShadow: 'inset 0 0 transparent'},
      ], {duration: 600, easing: 'cubic-bezier(.2,.7,.25,1)'});
    }
  }, [h, moving]);
  if (!tags.length) return null;
  const visible = compact ? tags.slice(0, 1) : tags;
  const caption = (t: typeof tags[number]) => showTagGroupNames ? `${t.group_name}：${t.name}` : t.name;
  return <span className={compact ? 'row-bookmarks' : 'holding-bookmarks'} ref={strip}>
    {visible.map(t => {
      const title = caption(t);
      const content = <>{showTagGroupNames && <small>{t.group_name}</small>}<b>{t.name}</b></>;
      const cls = 'bm bm-' + t.color;
      return onFilter
        ? <button key={t.id} data-tag={t.id} className={cls} title={title + (filter === t.id ? ' · 再次点击取消筛选' : ' · 点击筛选')} aria-pressed={filter === t.id} aria-label={t.name} onClick={() => onFilter(t.id)}>{content}</button>
        : <span key={t.id} data-tag={t.id} className={cls} title={title}>{content}</span>;
    })}
    {compact && tags.length > 1 && <span className="row-tag-count" title={tags.slice(1).map(caption).join('、')} aria-label={`另有 ${tags.length - 1} 个标签`}>+{tags.length - 1}</span>}
  </span>;
}

function RiskChip({h}: {h: Row}) {
  const r = RISK[h.risk] || RISK.unclassified;
  return <span className="tg tg-risk" style={{'--tc': r.color} as CSSProperties} title={h.risk_reason}>{h.risk_provisional && '暂列'}{r.label}</span>;
}

function ProfitCell({h, base}: {h: Row; base: string}) {
  const p = profitOf(h, base);
  if (p.kind !== 'value') return <span className="pl none">—<small>{p.kind === 'cash' ? '现金' : p.kind === 'excluded' ? '重复记录' : '舍入'}</small></span>;
  if (p.amount == null) return <span className="pl none">—<small>{p.basis}</small></span>;
  return <span className={'pl ' + tone(p.amount)}>{signed(p.amount)}{p.currency !== base && <> {p.currency}</>}<small>{signedPct(p.rate)}</small></span>;
}

// ---------- filter popover ----------
function FilterPop({all, catalog, filters, setFilter, small, setSmall, reset, onClose}: Pick<Props, 'all' | 'catalog' | 'filters' | 'setFilter' | 'small' | 'setSmall' | 'reset'> & {onClose: () => void}) {
  const {showTagGroupNames} = useFolio();
  const platforms = [...new Set(all.map((h) => platform(h.source)))];
  const currencies = [...new Set(all.map((h) => h.currency))].sort();
  const used = new Set(all.flatMap((h) => (h.custom_tags || []).map((t) => t.id)));
  const tags = catalog.groups.flatMap((g) => g.tags.filter((t) => used.has(t.id)).map((t) => ({id: t.id, name: t.name, group: g.name})));
  const partitions = partitionChoices(all.filter(h=>!filters.platform || platform(h.source)===filters.platform));
  const chip = (k: keyof Filters, v: string | null, label: string, extra?: string) =>
    <button key={k + (v ?? '')} className="fp-chip" aria-pressed={filters[k] === v} onClick={() => setFilter(k, v)}>{label}{extra && <small>{extra}</small>}</button>;
  return <div className="fpop" role="dialog" aria-label="筛选持仓">
    <div className="fp-row"><span>平台</span><div className="fp-chips">{chip('platform', null, '全部')}{platforms.map((p) => chip('platform', p, p))}</div></div>
    {!!partitions.length && <div className="fp-row"><span title="账户分区">分区</span><div className="fp-chips">{chip('partition', null, '全部')}{partitions.map(p=>chip('partition',p.key,p.label))}</div></div>}
    <div className="fp-row"><span>风险</span><div className="fp-chips">{chip('risk', null, '全部')}{Object.entries(RISK).map(([k, r]) => chip('risk', k, r.label))}</div></div>
    <div className="fp-row"><span>币种</span><div className="fp-chips">{chip('currency', null, '全部')}{currencies.map((c) => chip('currency', c, c))}</div></div>
    <div className="fp-row"><span>标签</span><div className="fp-chips">{chip('tag', null, '全部')}{tags.map((t) => chip('tag', t.id, t.name, showTagGroupNames ? t.group : undefined))}{chip('tag', 'untagged', '尚未打标签')}</div></div>
    <div className="fp-row"><span>小额</span><div className="fp-small">
      <button className="tgl" role="switch" aria-checked={small.enabled} onClick={() => setSmall({...small, enabled: !small.enabled})}><i aria-hidden="true"/><span>隐藏合计市值低于</span></button>
      <span className="inp"><input aria-label="小额阈值" inputMode="decimal" value={small.amount} onChange={(e) => setSmall({...small, amount: e.target.value.replace(/[^\d.]/g, '')})}/></span>
      <select aria-label="小额阈值币种" value={small.currency} onChange={(e) => setSmall({...small, currency: e.target.value})}>{['CNY', 'USD', 'HKD', 'SGD'].map((c) => <option key={c}>{c}</option>)}</select>
    </div></div>
    <p className="fp-note">小额按同一标的在各平台的合计判断，只隐藏明细，不改变总资产和配置比例。</p>
    <div className="fp-foot"><button className="text-link" onClick={reset}>全部重置</button><button className="btn btn-primary btn-sm" onClick={onClose}>完成</button></div>
  </div>;
}

// ---------- detail panel (list view) ----------
function Detail({h, base, names, actions, swapKey}: {h: Row | undefined; base: string; names: Record<string, string>; actions: HoldingActions; swapKey: string}) {
  const ref = useRef<HTMLElement>(null);
  const first = useRef(true);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (first.current) { first.current = false; return; }
    el.classList.remove('swap');
    void el.offsetWidth;
    el.classList.add('swap');
  }, [swapKey]);
  if (!h) return <aside className="detail" ref={ref}><p className="dt-empty">选择一项持仓查看详情。</p></aside>;
  const p = profitOf(h, base);
  const r = RISK[h.risk] || RISK.unclassified;
  return <aside className="detail" ref={ref} aria-live="polite" aria-label={'持仓详情：' + h.name}>
    <div className="dt-top"><AssetTile asset={h} size={28}/><div><h3>{h.name}</h3><p>{holdingLocation(h, names)}</p></div></div>
    <div className="dt-tags">
      <span className="chip-risk" style={{'--rc': r.color} as CSSProperties} title={h.risk_reason}>{h.risk_provisional && '暂列'}{r.label}</span>
      <span className="chip-risk" style={{'--rc': '#8fb4ff'} as CSSProperties}>{categories[h.category] || '其他资产'}</span>
      <HoldingTags h={h}/>
    </div>
    <div className="dt-value"><span>当前市值 {base}{h.currency !== base && h.value != null ? ` · 原币 ${fmt(h.value)} ${h.currency}` : ''}</span>
      <strong>{h.excluded ? '—' : fmt(h.base_value)}</strong>
      <button onClick={() => actions.valuation(h)}><Icon name="info" size={13}/>{valuationLabel(h)}</button>
    </div>
    {h.partition_parts&&<div className="partition-amounts">{h.partition_parts.map(part=>
      <span key={part.id}>{part.partition_name} · {part.quantity}</span>)}</div>}
    <div className="dt-grid">
      <div><span>持有数量</span><b>{h.partition_name||h.partition_parts?h.quantity:quantity(h.quantity)}</b></div>
      <div><span>总仓位占比</span><b>{h.weight == null ? '—' : pct(h.weight)}</b></div>
      <div><span>剩余成本</span><b>{h.cost == null ? (canProfit(h) ? '成本未知' : '—') : `${fmt(h.cost)} ${h.cost_currency || h.currency}`}</b></div>
      <div><span>持仓盈亏</span>{p.kind === 'value'
        ? <b className={tone(p.amount)}>{p.amount == null ? '—' : `${signed(p.amount)}${p.currency !== base ? ' ' + p.currency : ''} · ${signedPct(p.rate)}`}<small>{p.rateLabel} · {p.basis}</small></b>
        : <b>不计算<small>{p.label}</small></b>}</div>
      <div><span>{asOfParts(h)[0]}</span><b className={isStale(h) ? 'loss' : ''}>{asOfParts(h)[1]}</b></div>
      <div><span>账户</span><b>{h.account || names[h.source] || platform(h.source)}<small>{h.partition_label || platform(h.source)}</small></b></div>
    </div>
    {p.kind === 'value' && p.review && <p className="dt-note">持有数量和上次设置成本时不同，请核对成本。</p>}
    {isStale(h) && <p className="dt-note">持仓记录已超过 3 天，请同步或导入最新记录。</p>}
    {h.excluded && <p className="dt-note">这条是重复的凭证记录，已由对应资产统计，不计入合计。</p>}
    {!h.excluded && <div className="dt-actions">
      <button className="btn btn-primary btn-sm" onClick={() => actions.cost(h)}><Icon name={isCash(h) ? 'wallet' : 'pencil'} size={14}/>{costAction(h)}</button>
      {h.row_kind!=='adjustment' && <button className="btn btn-ghost btn-sm" onClick={() => actions.tags(h)}><Icon name="bookmark" size={14}/>{h.custom_tags?.length ? '编辑标签' : '打标签'}</button>}
    </div>}
    {!h.excluded && <div className="dt-more">
      <button className="text-link" onClick={() => actions.edit(h)}><Icon name="gear" size={13}/>调整分类与风险</button>
      {canProfit(h) && <button className="text-link" onClick={() => actions.profit(h)}><Icon name="pencil" size={13}/>修改盈亏</button>}
    </div>}
  </aside>;
}

// ---------- the section ----------
export function Holdings(props: Props) {
  const {rows, base, names, tabs, selection, onSelect, filters, setFilter, small, query, setQuery, view, setView, picked, onPick, target, actions, onTrash, onExport} = props;
  const {moving} = useMotion();
  const {page} = useNav();
  const [highlight, setHighlight] = useState<HighlightStyle>(loadHighlightStyle);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [over, setOver] = useState(false);
  const pop = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLOListElement>(null);
  const grid = useRef<HTMLOListElement>(null);
  const reveal = useReveal(moving);
  const key = rows.map((h) => h.id).join('|');
  useFlip(list, view === 'list' ? key : '', moving);
  useFlip(grid, view === 'cards' ? key : '', moving);
  useEffect(() => subscribeHighlightStyle(setHighlight), []);
  useEffect(() => { setHoveredId(null); }, [view, highlight]);
  const tideWaveOn = Boolean(highlight === 'wave' && moving);
  const pageVisible = page === 'overview';
  // composedPath, not closest(): a chip click re-renders the chips, so the target may be detached by now.
  useEffect(() => {
    if (!open) return;
    const click = (e: MouseEvent) => { if (pop.current && !e.composedPath().includes(pop.current)) setOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('click', click);
    document.addEventListener('keydown', key);
    return () => { document.removeEventListener('click', click); document.removeEventListener('keydown', key); };
  }, [open]);

  const activeCount = Object.values(filters).filter(Boolean).length + (small.enabled ? 1 : 0);
  const current = rows.find((h) => h.id === picked) || rows[0];
  const maxWeight = Math.max(0.0001, ...rows.map((h) => Number(h.weight || 0)));
  const tagName = (id: string) => id === 'untagged' ? '尚未打标签' : props.catalog.groups.flatMap((g) => g.tags.map((t) => ({...t, g: g.name}))).find((t) => t.id === id)?.name || '已删除的标签';
  const chips: [keyof Filters | 'small', string][] = [
    ...(filters.platform ? [['platform', '平台：' + filters.platform] as [keyof Filters, string]] : []),
    ...(filters.partition ? [['partition', '分区 · ' + (partitionChoices(props.all).find(p=>p.key===filters.partition)?.label || '已选择')] as [keyof Filters, string]] : []),
    ...(filters.risk ? [['risk', '风险：' + (RISK[filters.risk]?.label || filters.risk)] as [keyof Filters, string]] : []),
    ...(filters.currency ? [['currency', '币种：' + filters.currency] as [keyof Filters, string]] : []),
    ...(filters.tag ? [['tag', '标签：' + tagName(filters.tag)] as [keyof Filters, string]] : []),
    ...(small.enabled ? [['small', `已隐藏小额 ${props.hiddenCount} 项 · ${fmt(props.hiddenSum)} ${small.currency}`] as ['small', string]] : []),
  ];

  const drag = (h: Row) => ({
    draggable: !h.excluded,
    onDragStart: (e: DragEvent) => { e.dataTransfer.setData('text/plain', h.id); e.dataTransfer.effectAllowed = 'move'; document.body.classList.add('is-dragging'); },
    onDragEnd: () => { document.body.classList.remove('is-dragging'); setOver(false); },
  });
  const drop = {
    onDragOver: (e: DragEvent) => { e.preventDefault(); setOver(true); },
    onDragLeave: () => setOver(false),
    onDrop: (e: DragEvent) => {
      e.preventDefault();
      setOver(false);
      document.body.classList.remove('is-dragging');
      const h = props.all.find((x) => x.id === e.dataTransfer.getData('text/plain'));
      if (h) onTrash([h]);
    },
  };

  return <section className={'items' + (view === 'cards' ? ' is-cards' : '') + (tideWaveOn ? ' is-wave-tide' : '')} id="holdings" aria-label="持仓明细" data-highlight={highlight} data-moving={moving}>
    <div className="items-head">
      <h2 className="title-band"><span className="tb-tag">HOLDINGS</span><span className="tb-text">持仓明细</span><b className="count">{rows.length}</b><span className="tb-end"/></h2>
      <div className="tools">
        <button className={'icon-danger trash' + (over ? ' is-over' : '')} title="删除或恢复资产，或删除同步。也可以把持仓拖到这里。" aria-label="删除或恢复资产" onClick={() => onTrash()} {...drop}><Icon name="trash"/></button>
        <div className="fwrap" ref={pop}>
          <button className="sel" aria-expanded={open} onClick={() => setOpen(!open)}><Icon name="sliders"/>筛选{activeCount > 0 && <b className="fcount">{activeCount}</b>}</button>
          {open && <FilterPop {...props} onClose={() => setOpen(false)}/>}
        </div>
        <label className="search"><Icon name="search"/><input placeholder="搜索标的名称或代码" aria-label="搜索标的" value={query} onChange={(e) => setQuery(e.target.value)}/></label>
        <button className="text-link" onClick={onExport} disabled={!rows.length}><Icon name="download"/>导出 CSV</button>
      </div>
    </div>
    <div className="tabs-row">
      <div className="tabs" role="tablist" aria-label={'按' + props.dim.label + '筛选'}>{tabs.map((t) => <button key={t.key ?? 'all'} className="tab" role="tab" aria-selected={selection === t.key} onClick={() => onSelect(t.key)}>
        {t.key === null ? <>ALL<small>全部</small></> : t.en ? <>{t.en}<small>{t.label}</small></> : <span className="tab-zh">{t.label}</span>}<em>{t.n}</em>
      </button>)}</div>
      <div className="view-sw" role="group" aria-label="显示方式">
        <button aria-pressed={view === 'list'} title="列表" aria-label="列表显示" onClick={() => setView('list')}><Icon name="list"/></button>
        <button aria-pressed={view === 'cards'} title="卡片" aria-label="卡片显示" onClick={() => setView('cards')}><Icon name="grid"/></button>
      </div>
    </div>
    {chips.length > 0 && <div className="fline"><span className="fl-label">已筛选</span>
      {chips.map(([k, text]) => <button key={k} className="fl-chip" aria-label={'取消 ' + text} onClick={() => (k === 'small' ? props.setSmall({...small, enabled: false}) : setFilter(k, null))}>{text}<Icon name="x" size={12}/></button>)}
      <button className="text-link" onClick={props.reset}>全部清除</button>
    </div>}
    {rows.length > 0 ? <div className="items-body">
      {view === 'list' ? <>
        <ol className="item-list" ref={list}>{rows.map((h, i) => {
          const isSelected = current?.id === h.id;
          const tideHot = tideWaveOn && pageVisible && isSelected;
          return <li key={h.id} data-flip={h.id} {...drag(h)}>
          <button ref={reveal.bind('l:' + h.id)} className={`row risk-${h.risk}${isSelected ? ' is-sel' : ''}${tideHot ? ' is-tide-hot' : ''}${h.excluded ? ' is-excluded' : ''}${target === h.id ? ' is-target' : ''}${reveal.cls('l:' + h.id)}`}
            style={{'--n': reveal.order('l:' + h.id)} as CSSProperties}
            onPointerMove={(e) => { if (e.movementX || e.movementY) onPick(h.id); }}
            onFocus={() => onPick(h.id)}
            onClick={() => onPick(h.id)} aria-pressed={isSelected}>
            <HoldingHighlight asset={h} tide={tideWaveOn ? {id: h.id, hovered: tideHot, view: 'list'} : undefined}/>
            <span className="no">{String(i + 1).padStart(2, '0')}</span><AssetTile asset={h}/>
            <span className="nm"><strong>{h.name}</strong><small title={holdingLocation(h, names)}>{(h.partition_name||h.partition_parts)&&h.quantity!=null?[h.accountTag,h.accountTag && platform(h.source),h.quantity,h.partition_name||'总览',h.account].filter(Boolean).join(' · '):holdingLocation(h, names)}</small></span>
            <span className="val">{h.excluded ? '—' : fmt(h.base_value)}{h.currency !== base && h.value != null && <small>{fmt(h.value)} {h.currency}</small>}</span>
            <ProfitCell h={h} base={base}/>
            <span className="tg-line"><RiskChip h={h}/><HoldingTags h={h} compact/>
              {profitOf(h, base).kind === 'value' && (profitOf(h, base) as {review: boolean}).review && <span className="tg tg-note">成本待核对</span>}
              {isStale(h) && <span className="tg tg-note">持仓较旧</span>}</span>
          </button>
        </li>;
        })}</ol>
        <Detail h={current} base={base} names={names} actions={actions} swapKey={current?.id || ''}/>
      </> : <ol className="card-grid" ref={grid} onPointerLeave={() => setHoveredId(null)}>{rows.map((h, i) => {
        const p = profitOf(h, base);
        const tideHot = tideWaveOn && pageVisible && hoveredId === h.id;
        return <li key={h.id} data-flip={h.id} {...drag(h)}
          onPointerEnter={() => setHoveredId(h.id)}
          onPointerLeave={() => setHoveredId((prev) => (prev === h.id ? null : prev))}>
          <article ref={reveal.bind('c:' + h.id)} className={`card risk-${h.risk}${tideHot ? ' is-tide-hot' : ''}${h.excluded ? ' is-excluded' : ''}${target === h.id ? ' is-target' : ''}${reveal.cls('c:' + h.id)}`} style={{'--n': reveal.order('c:' + h.id) % 3} as CSSProperties} aria-label={h.name + ' · ' + platform(h.source)}>
            <HoldingHighlight asset={h} tide={tideWaveOn ? {id: h.id, hovered: tideHot, view: 'cards'} : undefined}/>
            <header className="cd-head"><span className="no">{String(i + 1).padStart(2, '0')}</span><AssetTile asset={h} size={24}/><div className="cd-name"><strong>{h.name}</strong><small>{holdingLocation(h, names)}</small></div></header>
            <div className="cd-tags"><RiskChip h={h}/><HoldingTags h={h} filter={filters.tag} onFilter={id => setFilter('tag', filters.tag === id ? null : id)}/></div>
            <div className="cd-value"><span>当前市值 {base}</span><strong>{h.excluded ? '—' : fmt(h.base_value)}</strong>{h.currency !== base && h.value != null && <small>原币 {fmt(h.value)} {h.currency}</small>}</div>
            <dl className="cd-facts"><div><dt>持有数量</dt><dd>{h.partition_name||h.partition_parts?h.quantity:quantity(h.quantity)}</dd></div><div><dt>总仓位占比</dt><dd>{h.weight == null ? '—' : pct(h.weight)}</dd></div></dl>
            <i className="cd-weight" style={{'--w': Math.min(100, (Number(h.weight || 0) / maxWeight) * 100).toFixed(1) + '%'} as CSSProperties} aria-hidden="true"/>
            {p.kind === 'value'
              ? <div className={'cd-pnl ' + (p.amount == null ? 'none' : tone(p.amount))}><span>{p.amount == null ? p.basis : '持仓盈亏'}</span><b>{p.amount == null ? '—' : signed(p.amount)}{p.amount != null && p.currency !== base && <> {p.currency}</>}{p.amount != null && <small>{signedPct(p.rate)}</small>}</b></div>
              : <div className="cd-pnl is-cash"><span>{p.label}</span><b>不计算盈亏</b></div>}
            {p.kind === 'value' && p.review ? <p className="cd-note">数量有变化，成本待核对</p> : isStale(h) ? <p className="cd-note">持仓记录已超过 3 天</p> : null}
            <footer className="cd-foot"><span className={isStale(h) ? 'stale' : ''}>{asOfLabel(h)}</span>{!h.excluded && <span className="cd-acts">
              <button className={'cd-act' + (p.kind === 'value' && p.review ? ' is-hot' : '')} onClick={() => actions.cost(h)}><Icon name="pencil" size={13}/>{costAction(h)}</button>
              {h.row_kind!=='adjustment' && <button className="cd-act" onClick={() => actions.tags(h)}><Icon name="bookmark" size={13}/>标签</button>}
            </span>}</footer>
          </article>
        </li>;
      })}</ol>}
    </div> : <div className="items-empty"><p>{props.all.length ? '没有符合条件的持仓。' : '还没有持仓。导入持仓或在“账户与同步”里配置账户。'}</p>{props.all.length > 0 && <button className="btn btn-ghost btn-sm" onClick={props.reset}>清除筛选</button>}</div>}
    <p className="items-note">每项持仓只计一次盈亏。优先采用手动设置，其次采用已核对的来源盈亏，其余按市值减成本计算。参考收益率以市值减盈亏为基数；缺失数据保留未知。</p>
  </section>;
}

export function useTabs(rows: Row[], groupKeyOf: (h: Row) => {key: string; label: string}, order: {key: string; en?: string}[]): Tab[] {
  return useMemo(() => {
    const counts = new Map<string, {label: string; n: number}>();
    for (const h of rows) {
      const b = groupKeyOf(h);
      const c = counts.get(b.key) || {label: b.label, n: 0};
      c.n += 1;
      counts.set(b.key, c);
    }
    const known = order.filter((o) => counts.has(o.key));
    const extra = [...counts.keys()].filter((k) => !order.some((o) => o.key === k));
    return [{key: null, label: '全部', n: rows.length},
      ...known.map((o) => ({key: o.key, label: counts.get(o.key)!.label, en: o.en, n: counts.get(o.key)!.n})),
      ...extra.map((k) => ({key: k, label: counts.get(k)!.label, n: counts.get(k)!.n}))];
  }, [rows, groupKeyOf, order]);
}
