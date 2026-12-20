import {usePartitionActions} from '../../../PartitionActions';
import {partitionParts, partitionRows} from '../../../partitionProjection';
// 01 资产总览, which also holds what used to be the separate 全部持仓 page: status, allocation ring,
// risk bars, attention strip and the holdings list. Filters work like the classic overview.
import {useCallback, useEffect, useMemo, useState} from 'react';
import {api} from '../../api';
import {useDashboard} from '../../data';
import {useMotion} from '../../motion';
import {KEYS, store} from '../../store';
import {attention, buckets, dimensions, downloadCsv, groupBucket, holdingTotal, isCash, platform, selectAllocation, sortedRows, type Attention as AttentionItem} from '../../model';
import {loadSmallFilter, mainHoldings, smallHoldingIds, type SmallFilter} from '../../../portfolioFilters';
import {EditModal} from '../../../EditModal';
import {ImportModal} from '../../../ImportModal';
import {ValuationModal} from '../../../PortfolioTools';
import {ProfitModal} from '../../../ProfitDisplay';
import {useNav} from '../../shell/nav';
import {useToast} from '../../ui/Toast';
import type {Row} from '../../types';
import {Attention} from './Attention';
import {CostDialog} from './CostDialog';
import {Holdings, useTabs, type Filters, type HoldingActions} from './Holdings';
import {Receipts} from './Receipts';
import {RemoveFlow, type Removal} from './RemoveFlow';
import {Ring, Stats} from './Ring';
import {Status} from './Status';
import {TagDialog} from './TagDialog';
import {CashDialog} from '../sync/CashDialog';

const NO_FILTERS: Filters = {platform: null, partition: null, risk: null, currency: null, tag: null};
type Open = {kind: 'cost' | 'tags' | 'edit' | 'valuation' | 'profit'; row: Row} | {kind: 'cash'; id: string} | {kind: 'import'} | {kind: 'remove'; preset?: Row[]} | null;

export function Overview() {
  const {state, base, names, refresh} = useDashboard();
  const {moving} = useMotion();
  const {go, intent, done} = useNav();
  const toast = useToast();
  const [dimIndex, setDimIndex] = useState(0);
  const [selection, setSelection] = useState<string | null>(null);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [small, setSmallState] = useState<SmallFilter>(loadSmallFilter);
  const [query, setQueryState] = useState('');
  const [view, setViewState] = useState<'list' | 'cards'>(() => (store.get(KEYS.view) === 'cards' ? 'cards' : 'list'));
  const [picked, setPicked] = useState<string | null>(null);
  const [target, setTarget] = useState<string | null>(null);
  const [open, setOpen] = useState<Open>(null);
  const [live, setLive] = useState(false);
  useEffect(() => { const t = window.setTimeout(() => setLive(true), 2000); return () => window.clearTimeout(t); }, []);

  const dims = useMemo(() => dimensions(state.tag_catalog), [state.tag_catalog]);
  const dim = dims[Math.min(dimIndex, dims.length - 1)] || dims[0];
  const raw = useMemo(() => mainHoldings(state.holdings), [state.holdings]);
  const partitions = usePartitionActions();
  const main = useMemo(() => partitionRows(raw, filters.partition), [raw, filters.partition]);
  useEffect(() => {
    if (filters.partition && !raw.some(h=>h.partition_key===filters.partition))
      setFilters(f=>({...f,partition:null}));
  }, [raw, filters.partition]);
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return main.filter((h) => (!filters.platform || platform(h.source) === filters.platform)
      && (!filters.risk || h.risk === filters.risk)
      && (!filters.currency || h.currency === filters.currency)
      && (!filters.tag || (filters.tag === 'untagged' ? !h.custom_tags?.length : h.custom_tags?.some((t) => t.id === filters.tag)))
      && (!q || (h.symbol + ' ' + h.name).toLowerCase().includes(q)));
  }, [main, filters, query]);
  const hidden = useMemo(() => smallHoldingIds(state.holdings, small), [state.holdings, small]);
  const listed = useMemo(() => filtered.filter((h) => !hidden.has(h.id)), [filtered, hidden]);
  const ring = useMemo(() => buckets(filtered, dim.mode), [filtered, dim.mode]);
  const total = useMemo(() => holdingTotal(filtered), [filtered]);
  const bucketOf = useCallback((h: Row) => groupBucket(h, dim.mode), [dim.mode]);
  const order = useMemo(() => ring.map((g) => ({key: g.key, en: g.en})), [ring]);
  const tabs = useTabs(listed, bucketOf, order);
  const shown = useMemo(() => sortedRows(selection ? selectAllocation(listed, dim.mode, selection) : listed), [listed, dim.mode, selection]);
  const hiddenRows = useMemo(() => (selection ? selectAllocation(filtered, dim.mode, selection) : filtered).filter((h) => hidden.has(h.id)), [filtered, dim.mode, selection, hidden]);
  const hiddenCount = new Set(hiddenRows.map((h) => h.instrument_id || h.id)).size;
  const hiddenSum = hiddenRows.reduce((n, h) => n + Number(h.threshold_values?.[small.currency] || 0), 0);
  const items = useMemo(() => attention(state, names), [state, names]);
  const isFiltered = Object.values(filters).some(Boolean) || !!query.trim();

  // Like the classic overview: a new filter or dimension clears the chart selection.
  const setFilter = useCallback((k: keyof Filters, v: string | null) => { setFilters((f) => ({...f, ...(k === 'platform' ? {partition:null} : {}), [k]: v})); setSelection(null); }, []);
  const setQuery = useCallback((q: string) => { setQueryState(q); setSelection(null); }, []);
  const setSmall = useCallback((s: SmallFilter) => { setSmallState(s); store.set('folio-small-filter', JSON.stringify(s)); }, []);
  const setView = (v: 'list' | 'cards') => { setViewState(v); store.set(KEYS.view, v === 'cards' ? 'cards' : 'table'); };
  const reset = useCallback(() => { setFilters(NO_FILTERS); setQueryState(''); setSelection(null); setSmall({...small, enabled: false}); }, [small, setSmall]);
  const cycleDim = (step: number) => { setDimIndex((i) => (Math.min(i, dims.length - 1) + step + dims.length) % dims.length); setSelection(null); };
  const pick = (key: string | null) => setSelection((s) => (key === null || s === key ? null : key));
  const pickRisk = (label: string) => {
    const riskIndex = dims.findIndex((d) => d.mode === 'risk');
    if (dim.mode !== 'risk') { setDimIndex(riskIndex); setSelection(label); }
    else setSelection((s) => (s === label ? null : label));
  };
  // Drop selections and tag filters that no longer exist after a sync or a catalog change.
  useEffect(() => { if (selection !== null && !tabs.some((t) => t.key === selection)) setSelection(null); }, [tabs, selection]);
  useEffect(() => {
    if (filters.tag && filters.tag !== 'untagged' && !state.tag_catalog.groups.some((g) => g.tags.some((t) => t.id === filters.tag))) setFilter('tag', null);
  }, [state.tag_catalog, filters.tag, setFilter]);

  // Jump to one holding: clear everything that could hide it, select it and pulse it.
  const jump = useCallback((id: string) => {
    const part=raw.find(h=>h.id===id);
    setFilters({...NO_FILTERS,partition:part?.partition_key||null}); setQueryState(''); setSelection(null);
    if (small.enabled && hidden.has(id)) setSmall({...small, enabled: false});
    setPicked(id); setTarget(id);
  }, [small, hidden, setSmall, raw]);
  useEffect(() => {
    if (!target) return;
    const frame = requestAnimationFrame(() => document.querySelector(`#holdings [data-flip="${CSS.escape(target)}"]`)?.scrollIntoView({behavior: moving ? 'smooth' : 'instant', block: 'center'}));
    const t = window.setTimeout(() => setTarget(null), 4000);
    return () => { cancelAnimationFrame(frame); window.clearTimeout(t); };
  }, [target, moving]);
  useEffect(() => {
    if (intent?.kind !== 'tag') return;
    setFilters({...NO_FILTERS, tag: intent.id}); setQueryState(''); setSelection(null);
    setSmall({...small, enabled: false});
    done();
    requestAnimationFrame(() => document.getElementById('holdings')?.scrollIntoView({behavior: moving ? 'smooth' : 'instant', block: 'start'}));
  }, [intent, done, small, setSmall, moving]);
  useEffect(() => {
    if (intent?.kind !== 'holding') return;
    const row = state.holdings.find((h) => h.id === intent.id);
    done();
    if (!row) return;
    jump(row.id);
    if (intent.cost) setOpen({kind: 'cost', row});
  }, [intent, done, jump, state.holdings]);

  function openAttention(a: AttentionItem) {
    if ('holding' in a.target) {
      const row = state.holdings.find((h) => h.id === (a.target as {holding: string}).holding);
      if (row) { jump(row.id); setOpen({kind: 'cost', row}); }
      return;
    }
    go('sync', a.target.records ? {kind: 'records', source: a.target.source} : {kind: 'task', source: a.target.source});
  }

  const sourceActions: HoldingActions = {
    cost: (h) => {
      if (!isCash(h)) return setOpen({kind: 'cost', row: h});
      if (h.cash_account_id) return setOpen({kind: 'cash', id: h.cash_account_id});
      toast({title: '这笔现金随同步更新', text: '券商账户里的现金余额以最近一次同步为准；场外现金可以在“场外现金”里修改余额和截至时间。'});
    },
    tags: (h) => setOpen({kind: 'tags', row: h}),
    edit: (h) => setOpen(h.cash_account_id ? {kind: 'cash', id: h.cash_account_id} : {kind: 'edit', row: h}),
    valuation: (h) => setOpen({kind: 'valuation', row: h}),
    profit: (h) => setOpen({kind: 'profit', row: h}),
  };
  const actions: HoldingActions = {...sourceActions,
    cost:partitions.choose(sourceActions.cost), edit:partitions.choose(sourceActions.edit),
    profit:partitions.choose(sourceActions.profit), valuation:partitions.choose(sourceActions.valuation)};
  const close = () => setOpen(null);
  const saved = (title: string, text?: string) => { setOpen(null); void refresh(); toast({title, text, kind: 'ok'}); };

  async function undo(r: Removal) {
    try {
      await api('/assets/visibility', {action: 'restore', ...(r.platforms ? {platforms: r.platforms} : {holdings: r.holdings})});
      await refresh();
      toast({title: '已撤销移除', text: `${r.label} 重新计入总资产和配置比例。`, kind: 'ok'});
    } catch (e) {
      toast({title: '撤销没有完成', text: (e as Error).message, kind: 'error'});
    }
  }
  function removed(r: Removal) {
    setOpen(null);
    void refresh();
    if (r.action === 'remove') toast({title: `已移除 ${r.label}`, text: '不再计入总资产和配置比例，持仓记录保留，可以在“已移除”里恢复。', kind: 'ok', action: {label: '撤销', run: () => void undo(r)}});
    else toast({title: `已重新纳入 ${r.label}`, text: '重新计入总资产和配置比例。', kind: 'ok'});
  }

  return <>
    <Status state={state} base={base} onImport={() => setOpen({kind: 'import'})} onCash={() => setOpen({kind: 'cash', id: ''})}/>
    <section className={'ring-zone' + (live ? ' is-live' : '')} aria-label="资产配置与风险">
      <Ring groups={ring} total={total} gross={Number(state.gross)} base={base} filtered={isFiltered} dimension={dim.mode} dimLabel={dim.label} moving={moving} selection={selection} onPick={pick} onDim={cycleDim}/>
      <Stats rows={filtered} selection={dim.mode === 'risk' ? selection : null} live={live} onPick={pickRisk}/>
    </section>
    <Attention items={items} onOpen={openAttention}/>
    {partitions.dialog}
    <Holdings rows={shown} all={raw} base={base} names={names} catalog={state.tag_catalog}
      dim={dim} tabs={tabs} selection={selection} onSelect={pick}
      filters={filters} setFilter={setFilter} small={small} setSmall={setSmall} hiddenCount={hiddenCount} hiddenSum={hiddenSum}
      query={query} setQuery={setQuery} reset={reset} view={view} setView={setView}
      picked={picked} onPick={setPicked} target={target} actions={actions}
      onTrash={(preset) => setOpen({kind: 'remove', preset:preset?.flatMap(partitionParts)})} onExport={() => downloadCsv(shown, base)}/>
    <Receipts rows={state.holdings}/>
    <footer><span>个人持仓统计 · 不含交易功能</span><span>汇率参考：{state.fx_as_of ? `ECB · ${state.fx_as_of}` : '尚未同步，原币种仍可查看'} · 数据时间以各来源为准</span></footer>

    {open?.kind === 'cost' && <CostDialog h={open.row} onClose={close} onSaved={(text) => saved(open.row.pnl_needs_review ? '成本已核对' : '成本已更新', text)}/>}
    {open?.kind === 'tags' && <TagDialog h={open.row} catalog={state.tag_catalog} onClose={close} onSaved={() => saved('标签已更新', `${open.row.symbol} 的标签已保存，在各平台共用。`)} onManage={() => { close(); go('collection'); }}/>}
    {open?.kind === 'remove' && <RemoveFlow rows={raw} preset={open.preset} onClose={close} onDone={removed} onSync={() => { close(); go('sync', {kind: 'section', id: 'sync-imports'}); }}/>}
    {open?.kind === 'edit' && <EditModal row={open.row} api={api} names={names} onClose={close} onDone={() => saved('分类与成本已保存')}/>}
    {open?.kind === 'valuation' && <ValuationModal row={open.row} onClose={close}/>}
    {open?.kind === 'profit' && <ProfitModal row={open.row} base={base} api={api} onClose={close} onDone={() => saved('盈亏设置已保存')}/>}
    {open?.kind === 'cash' && <CashDialog accountId={open.id || undefined} onClose={close} onSaved={() => saved('现金余额已保存')}/>}
    {open?.kind === 'import' && <ImportModal api={api} names={names} onAdapters={() => { close(); go('adapters'); }} onClose={close} onDone={saved}/>}
  </>;
}
