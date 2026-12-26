import {useEffect, useRef, useState, type CSSProperties} from 'react';
import {costFeatures} from '../../../costFormat';
import {ConnectorCosts} from '../../../ConnectorCosts';
import {RealizedBook, useJournal} from '../../../RealizedBook';
import {api} from '../../api';
import {useDashboard} from '../../data';
import {day, fmt, num, signed, signedPct, tone} from '../../format';
import {canProfit, holdingLocation, profitOf} from '../../model';
import {useMotion} from '../../motion';
import {useNav} from '../../shell/nav';
import type {Row} from '../../types';
import {AssetTile} from '../../ui/AssetTile';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';
import {EmptyPanel, ErrorNotice, Hub, PageFooter, SectionHead} from '../../ui/PageParts';
import {useToast} from '../../ui/Toast';
import {CostDialog} from '../overview/CostDialog';
import {HistoryChart} from './HistoryChart';

type Carry = {holding_id: string; snapshot_id: string; previous_snapshot_id: string; symbol: string; name: string; quantity: string; cost: string; currency: string; previous_as_of: string; provider?: string; account?: string; confirmation_note?: string};
type Costs = {statement_known: number; carry: Carry[]; archive?: any; history?: {statement: boolean; carry: boolean}; providers?: {statement: string[]; carry: string[]}};

export function Analysis() {
  const {state, base, names, refresh} = useDashboard();
  const book = useJournal();
  const {page} = useNav(), {moving} = useMotion(), toast = useToast();
  const [costs, setCosts] = useState<Costs | null>(null), [poolCount, setPoolCount] = useState<number | null>(null);
  const features = costFeatures(costs);
  const [error, setError] = useState(''), [reload, setReload] = useState(0);
  const [editing, setEditing] = useState<Row | null>(null), [carry, setCarry] = useState<Carry | null>(null);
  const [hasCostSource, setHasCostSource] = useState(false);
  const pools = useRef<HTMLDetailsElement>(null), carryList = useRef<HTMLDivElement>(null);
  const rows = state.holdings.filter((h) => !h.hidden_by_default && canProfit(h));
  const revision = JSON.stringify(rows.map((h) => [h.snapshot_id, h.cost, h.cost_source, h.quantity]));
  useEffect(() => {
    if (page !== 'analysis') return;
    let live = true;
    Promise.all([api<Costs>('/costs'), api<any[]>('/connectors/costs')]).then(([data, reports]) => {
      if (live) { setCosts(data); setPoolCount(reports.length); setError(''); }
    }).catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [revision, reload, page]);
  const review = new Set([...rows.filter((h) => h.pnl_needs_review).map((h) => h.id), ...(costs?.carry || []).map((h) => h.holding_id)]);
  const scroll = (el: Element | null) => el?.scrollIntoView({behavior: moving ? 'smooth' : 'instant', block: 'center'});
  const changed = () => { void refresh(); setReload((n) => n + 1); };
  return <>
    <Hub stats={[
      {code: '01 / UNREALIZED P&L', label: '持仓盈亏', value: num(state.pnl.unrealized), digits: 2, sign: true, unit: base, foot: `${state.pnl.rate_estimated ? '参考收益率' : '收益率'} ${signedPct(state.pnl.percent)} · 每项持仓只计一次`, tone: num(state.pnl.unrealized) === null ? undefined : Number(state.pnl.unrealized) < 0 ? 'loss' : 'gain'},
      {code: '02 / COVERAGE', label: '盈亏覆盖', value: num(state.pnl.coverage), digits: 1, unit: '%', foot: `${rows.length} 项非现金资产 · 按已知盈亏市值计算`},
      {code: '03 / REVIEW', label: '待核对', value: review.size, unit: '项', foot: review.size ? '数量变化或等待核对成本沿用' : '没有待核对的成本', onClick: () => {
        book.setVisible(false);
        requestAnimationFrame(() => scroll(document.querySelector('#analysis-holdings .is-warn') || document.getElementById('analysis-costs')));
      }},
    ]}/>
    <section className="psec" aria-label="净资产记录"><SectionHead tag="HISTORY" title="净资产记录" tools={<span className="pill">{state.history.length} 个记录日 · {base}</span>}/><HistoryChart history={state.history} base={base}/></section>
    <section className="psec" id="analysis-holdings" aria-label="盈亏明细"><SectionHead tag="P&L" title="盈亏明细"/>
      <RealizedBook book={book} modal={Dialog} active={page === 'analysis'} api={api} base={base} rows={rows} names={names} notify={title => toast({title, kind: 'ok'})}>
      {rows.length ? <><div className="pl-cols" aria-hidden="true"><span/><span>标的</span><span>剩余成本 · 原币</span><span>持仓盈亏</span><span>盈亏依据</span><span/></div>
        <ol className="pl-list">{rows.map((h, i) => {
          const p = profitOf(h, base), candidate = costs?.carry.find((c) => c.holding_id === h.id);
          if (p.kind !== 'value') return null;
          return <li key={h.id}><div className={'pl-row is-in' + (review.has(h.id) ? ' is-warn' : '')} style={{'--n': i} as CSSProperties}>
            <AssetTile asset={h} size={22}/><span className="nm"><strong>{h.name}</strong><small>{holdingLocation(h, names)}</small></span>
            <span className="pl-cost">{fmt(h.cost)}<small>{h.cost_currency || h.currency}</small></span>
            <span className={'pl ' + tone(p.amount)}>{signed(p.amount)}<small>{p.currency} · {signedPct(p.rate)}</small></span>
            <span className="pl-basis"><span className={'tg ' + (review.has(h.id) ? 'tg-amber' : 'tg-blue')}>{h.pnl_needs_review ? '数量变化 · 待核对' : candidate ? '等待核对沿用' : p.basis}</span><small>{h.cost_note}</small></span>
            <div className="rp-row-actions">
              <button className={'cd-act' + (review.has(h.id) ? ' is-hot' : '')} onClick={() => candidate ? setCarry(candidate) : setEditing(h)}>{candidate ? '核对并沿用' : h.cost == null ? '补录首次成本' : '核对成本'} ›</button>
              <button className="text-link" onClick={() => book.setDraft({holding: h})}>记一笔 ›</button>
            </div>
          </div></li>;
        })}</ol></> : <EmptyPanel>导入持仓后，可在这里补充剩余成本和核对盈亏。</EmptyPanel>}
      </RealizedBook>
    </section>
    <section className="psec" id="analysis-costs" aria-label="成本自动化"><SectionHead tag="COST" title="成本自动化" tools={<span className="pill">移动平均成本</span>}/>
      <ErrorNotice message={error} retry={() => setReload((n) => n + 1)}/>
      <div className="cost-grid">
      {costs && !features.statement && !features.carry && !poolCount && <p className="am-sub">可在持仓明细中手动填写成本。启用提供成本依据的同步任务后，这里会显示核对结果。</p>}
        {features.statement && <article className="pnl cost-card"><span className="cc-plat">{costs?.providers?.statement.join(' · ') || '交易结单'}</span><h3>结单自动计算</h3><span className="cc-value"><strong>{costs?.statement_known ?? '—'}</strong><small>项</small></span><p>成交、逐项费用与汇总对平后自动计入；连续结单继续维护。缺少期初或交易日期中断时暂停。</p><footer><span className="st ok">保留来源依据</span></footer></article>}
        {features.carry && <article className={'pnl cost-card' + (costs?.carry.length ? ' st-warn' : '')}><span className="cc-plat">{costs?.providers?.carry.join(' · ') || '持仓凭据'}</span><h3>沿用上期成本</h3><span className="cc-value"><strong>{costs?.carry.length ?? '—'}</strong><small>项待核对</small></span><p>完整来源记录的份额相同，且已核对期间没有影响持仓成本的业务变化后，才可沿用。缺少依据时继续保持未知。</p><footer><span className={'st ' + (costs?.carry.length ? 'warn' : 'idle')}>{costs?.carry.length ? '等待核对' : '暂无可沿用'}</span>{!!costs?.carry.length && <button className="cd-act is-hot" onClick={() => scroll(carryList.current)}>核对并沿用 ›</button>}</footer></article>}
        {!!poolCount && <article className="pnl cost-card"><span className="cc-plat">已保存的报告</span><h3>合并成本记录</h3><span className="cc-value"><strong>{poolCount}</strong><small>份报告</small></span><p>查看当时核对的钱包数量、历史流水和剩余成本。</p><footer><button className="cd-act" onClick={() => { if (pools.current) { pools.current.open = true; scroll(pools.current); } }}>查看记录 ›</button></footer></article>}
      </div>
      {!!costs?.carry.length && <div className="pnl carry-list" ref={carryList}><h3>份额未变 · 等待核对</h3>{costs.carry.map((c) => <div className="carry-row" key={c.holding_id}><span><b>{c.name}</b><small>{c.symbol} · {c.provider || c.account} · 上期 {day(c.previous_as_of)}</small></span><strong>{fmt(c.cost)} {c.currency}</strong><button className="btn btn-ghost btn-sm" onClick={() => setCarry(c)}>核对并沿用</button></div>)}</div>}
      <details className="pnl cost-details legacy-module" hidden={!poolCount && !hasCostSource} ref={pools}><summary>合并成本与流水记录</summary><ConnectorCosts api={api} revision={revision + reload} onChange={changed} onSourceAvailability={setHasCostSource}/></details>
    </section>
    <div className="pnl note-pnl"><Icon name="shield" size={20}/><div><b>关于盈亏口径</b><p>每项持仓只计一次盈亏。手动设置优先于同步数据，手动成本和盈亏会跨同步保留，数量变化时会提示核对。参考收益率按 盈亏 ÷（市值 − 盈亏）计算，不代表完整的历史回报率。未知值保留空缺；净资产变化不等于投资收益。</p></div></div>
    <PageFooter/>
    {editing && <CostDialog h={editing} onClose={() => setEditing(null)} onSaved={(text, entry) => {
      setEditing(null); changed();
      if (entry) book.saved(entry);
      toast({title: entry ? '已保存成本和已实现盈亏' : '成本已保存', text, kind: 'ok'});
    }}/>}
    {carry && <CarryDialog value={carry} onClose={() => setCarry(null)} onSaved={() => { setCarry(null); changed(); toast({title: '已沿用上期成本', text: '按本期市值重新计算盈亏。', kind: 'ok'}); }}/ >}
  </>;
}

export function CarryDialogBody({value: c, checked, busy, onToggle}: {value: Carry; checked: boolean; busy: boolean; onToggle: (next: boolean) => void}) {
  return <>
    <p className="am-sub">{c.symbol} · {c.provider || c.account}</p><dl className="am-facts"><div><dt>上期来源记录</dt><dd>{day(c.previous_as_of)}</dd></div><div><dt>两期份额相同</dt><dd>{c.quantity}</dd></div><div><dt>上期剩余成本</dt><dd>{fmt(c.cost)}<small>{c.currency}</small></dd></div></dl>
    <div className="am-note"><Icon name="info" size={18}/><span>份额一致不能证明期间没有影响持仓成本的业务变化，请核对账户活动后再确认。</span></div>
    {c.confirmation_note && <p className="am-sub">来源补充说明：{c.confirmation_note}</p>}
    <label className="am-confirm"><input type="checkbox" checked={checked} disabled={busy} onChange={(e) => onToggle(e.target.checked)}/><i aria-hidden="true"/><span>我确认两份来源记录之间没有影响持仓成本的业务变化。</span></label>
  </>;
}

export function CarryDialog({value: c, onClose, onSaved}: {value: Carry; onClose: () => void; onSaved: () => void}) {
  const [checked, setChecked] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function save() {
    if (!checked || busy) return;
    setBusy(true); setError('');
    try { await api('/costs/carry', {holding_id: c.holding_id, snapshot_id: c.snapshot_id, previous_snapshot_id: c.previous_snapshot_id, cost: c.cost, confirmed_no_activity: true}); onSaved(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <Dialog tag="CARRY" title={'沿用上期成本 · ' + c.name} busy={busy} error={error} onClose={onClose} actions={[cancelAction(), {label: '确认沿用', kind: 'primary', icon: 'check', disabled: !checked, note: '先勾选期间活动确认', onClick: () => void save()}]}>
    <CarryDialogBody value={c} checked={checked} busy={busy} onToggle={setChecked}/>
  </Dialog>;
}
