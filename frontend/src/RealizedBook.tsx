import {useEffect, useMemo, useState, type ComponentProps, type ComponentType, type ReactNode} from 'react';
import type {Row} from './main';
import type {Dialog} from './abyss/ui/Dialog';
import {AssetTile} from './abyss/ui/AssetTile';
import {fmtUnitPrice, parseDecimal, decToString} from './abyss/pages/overview/costReconcile';
import {ALL_CURRENCIES, entryId, journalOrigins, localDay, magnitude, realizedView, signedAmount, type RealizedEntry, type SaveResult} from './realizedPnl';
import './realized.css';

type Api = (path: string, body?: unknown) => Promise<any>;
type Draft = {holding?: Row; entry?: RealizedEntry};
type JournalModal = ComponentType<ComponentProps<typeof Dialog>>;
const path = '/realized-pnl';

export function useJournal() {
  const [visible, setVisible] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [recent, setRecent] = useState<RealizedEntry | null>(null);
  const [currency, setCurrency] = useState('');
  const [reload, setReload] = useState(0);
  const refresh = () => setReload(n => n + 1);
  const saved = (entry: RealizedEntry | null) => {
    setRecent(entry);
    if (entry) setCurrency(current => current === ALL_CURRENCIES ? current : entry.currency);
    setVisible(true);
    refresh();
  };
  return {visible, setVisible, draft, setDraft, recent, currency, setCurrency, reload, refresh, saved};
}

type Journal = ReturnType<typeof useJournal>;
type Props = {api: Api; book: Journal; active: boolean; base: string; rows: Row[]; names: Record<string, string>;
  modal: JournalModal; children: ReactNode; notify: (text: string) => void};

function Amount({value, currency}: {value: string; currency?: string}) {
  const number = parseDecimal(value);
  const tone = !number?.value ? '' : number.value < 0n ? 'loss' : 'gain';
  return <strong className={'rp-amount ' + tone}>{signedAmount(value)}{currency && <small>{currency}</small>}</strong>;
}

export function RealizedBook({book, active, children, ...props}: Props) {
  const {api, names, base} = props;
  const {visible, setVisible, reload, recent, currency, setCurrency, draft, setDraft} = book;
  const [entries, setEntries] = useState<RealizedEntry[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!active) return;
    let live = true, serial = 0;
    function load() {
      const request = ++serial;
      api(path).then((data: RealizedEntry[]) => {
        if (live && request === serial) { setEntries(data); setError(''); }
      }).catch((e: Error) => { if (live && request === serial) setError(e.message); });
    }
    load();
    window.addEventListener('focus', load);
    return () => { live = false; window.removeEventListener('focus', load); };
  }, [active, reload, api]);
  useEffect(() => setCurrency(''), [base, setCurrency]);
  const origin = useMemo(() => journalOrigins(props.rows, entries || [], names), [props.rows, entries, names]);
  const {units, all, selectedUnit, selected, totals} = useMemo(
    () => realizedView(entries || [], base, currency), [entries, base, currency]);
  return <>
    <div className="rp-tools">
      <div className="rp-switch" role="group" aria-label="盈亏明细">
        <button aria-pressed={!visible} onClick={() => setVisible(false)}>持仓盈亏</button>
        <button aria-pressed={visible} onClick={() => setVisible(true)}>已实现盈亏<em>实验</em></button>
      </div>
      <button className="rp-add btn btn-primary primary" onClick={() => setDraft({})}><span aria-hidden="true">＋</span>记一笔</button>
    </div>
    {!visible ? <div key="holdings" className="rp-pane">{children}</div> :
      <div key="realized" className="rp-pane rp-ledger">
        {error ? <p role="alert">{error} <button className="text-link text-button" onClick={book.refresh}>重试</button></p>
        : !entries ? <p role="status">正在读取记录…</p>
        : !entries.length ? <div className="rp-empty"><b>还没有已实现盈亏记录</b><p>已清仓的标的也可以直接补记。只需填写日期和扣费后的盈亏金额。</p>
          <button className="text-link text-button" onClick={() => setDraft({})}>记下第一笔 ›</button></div>
        : <>
          <div className={'rp-summary' + (totals.length > 1 ? ' rp-multi' : '')} aria-live="polite">
            {totals.map(t => <div className="rp-totals" key={t.currency} role="group" aria-label={t.currency}>
              <div><span>已实现净额</span><Amount value={t.net} currency={t.currency}/></div>
              <div><span>盈利</span><Amount value={t.gain}/></div>
              <div><span>亏损</span><Amount value={t.loss}/></div>
            </div>)}
          </div>
          <div className="rp-caption"><span>{selected.length} 笔记录 · 按发生日期倒序</span>
            <label>原币 <select value={selectedUnit} aria-label="已实现盈亏币种" onChange={e => setCurrency(e.target.value)}>
              <option value={ALL_CURRENCIES}>全部</option>
              {units.map(unit => <option key={unit}>{unit}</option>)}
            </select></label>
          </div>
          {!selected.length && <div className="rp-empty">暂无 {selectedUnit} 记录。
            <button className="text-link text-button" onClick={() => setCurrency(ALL_CURRENCIES)}>查看全部 {entries.length} 笔 ›</button>
          </div>}
          <ol className="rp-rows" key={selectedUnit}>{selected.map(row => {
            const source = row.sale ? '减仓核对' : '手动记录';
            return <li key={row.id}>
              <button className={'rp-record' + (row.version === recent?.version ? ' rp-new' : '')} onClick={() => setDraft({entry: row})}>
                <AssetTile asset={{name: row.name, symbol: row.location?.symbol || row.name, category: row.location?.category || 'other'}}/>
                <span className="rp-name"><b>{row.name}</b><small>{row.location && origin(row.location) + ' · '}{source}{row.edited && ' · 已修改'}</small></span>
                <time dateTime={row.day}>{row.day.replaceAll('-', '.')}</time>
                <Amount value={row.amount} currency={all ? row.currency : undefined}/><span aria-hidden="true" className="rp-go">›</span>
              </button>
            </li>;
          })}</ol>
        </>}
        <p className="rp-hint">按原币统计已记录的净额。摊薄成本可能已包含卖出盈亏，请勿与持仓盈亏直接相加。</p>
      </div>}
    {draft && <EntryEditor {...props} origin={origin} book={book} draft={draft} unit={visible && !all ? selectedUnit : base}/>}
  </>;
}

function EntryEditor({api, book, draft, origin, rows, unit, modal: Modal, notify}:
  Omit<Props, 'children' | 'active' | 'base' | 'names'> & {draft: Draft; unit: string; origin: ReturnType<typeof journalOrigins>}) {
  const {entry} = draft;
  const [id] = useState(entryId);
  const [holding, setHolding] = useState(draft.holding);
  const [name, setName] = useState(entry?.name || ''), [currency, setCurrency] = useState(entry?.currency || unit);
  const [day, setDay] = useState(entry?.day || localDay()), [note, setNote] = useState(entry?.note || '');
  const [loss, setLoss] = useState(!!entry?.amount.startsWith('-'));
  const [raw, setRaw] = useState(() => entry ? decToString(parseDecimal(entry.amount)!).replace('-', '') : '');
  const [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<'void' | 'duplicate' | null>(null);
  const linked = entry?.location || holding;
  const asset = holding ? holding.name.trim() || holding.symbol : name.trim();
  const coin = holding?.currency || currency.trim();
  const parsed = magnitude(raw);
  const amount = parsed && loss && parsed !== '0' ? '-' + parsed : parsed;
  const valid = !!asset && /^[A-Z]{3,8}$/.test(coin) && !!day && day <= localDay() && amount !== null;
  const stale = holding && !rows.some(h => h.id === holding.id && h.snapshot_id === holding.snapshot_id);
  const voiding = confirm === 'void';
  function reset() { setConfirm(null); setError(''); }

  async function save(close: () => void) {
    if (busy) return;
    setBusy(true);
    try {
      const detail = {name: asset, currency: coin, amount, day, note: note.trim(), allow_duplicate: confirm === 'duplicate'};
      if (entry && voiding) {
        await api(path + '/' + entry.id + '/void', {version: entry.version});
        book.saved(null);
        notify('记录已作废');
      } else {
        const result: SaveResult = entry ? await api(path + '/' + entry.id, {...detail, version: entry.version})
          : await api(path, {...detail, id, target: holding ? {holding_id: holding.id, snapshot_id: holding.snapshot_id} : null});
        if ('duplicate' in result) { setConfirm('duplicate'); setBusy(false); return; }
        book.saved(result.entry);
        notify(entry ? '已修改这笔盈亏' : '已记入已实现盈亏');
      }
      close();
    } catch (e) {
      setBusy(false); reset(); setError((e as Error).message); book.refresh();
    }
  }
  return <Modal tag="P&L" title={entry ? '编辑已实现盈亏' : '记一笔已实现盈亏'} busy={busy} onClose={() => book.setDraft(null)}
    error={error || (stale ? '持仓已更新，请重新选择持仓。' : '')} actions={[
      ...(entry && !voiding ? [{label: '作废记录', kind: 'ghost' as const, onClick: () => setConfirm('void')}] : []),
      {label: voiding ? '返回' : '取消', onClick: close => voiding ? reset() : close()},
      {label: voiding ? '确认作废' : confirm ? '仍然保存' : entry ? '保存修改' : '保存记录', kind: voiding ? 'danger' : 'primary',
        disabled: !voiding && (!valid || !!stale), onClick: close => void save(close)},
    ]}>
    <fieldset className="rp-form" disabled={busy || voiding} onChange={reset}>
      {!entry && rows.length > 0 && <label>关联持仓（选填）
        <select value={holding?.id || ''} onChange={e => setHolding(rows.find(row => row.id === e.target.value))}>
          <option value="">手动填写 · 含已清仓标的</option>
          {rows.map(h => <option value={h.id} key={h.id}>{origin(h, h.name)} · {h.currency}</option>)}
        </select>
      </label>}
      {linked && <p className="rp-context">{origin(linked)}</p>}
      <div className="rp-pair">
        <label>标的<input placeholder="名称或代码" value={holding ? asset : name} readOnly={!!linked} maxLength={150} onChange={e => setName(e.target.value)}/></label>
        <label>发生日期<input type="date" max={localDay()} value={day} onChange={e => setDay(e.target.value)}/></label>
      </div>
      <div className="rp-switch rp-sign" role="group" aria-label="盈亏方向">
        <button aria-pressed={!loss} onClick={() => { reset(); setLoss(false); }}>＋ 盈利</button>
        <button aria-pressed={loss} onClick={() => { reset(); setLoss(true); }}>− 亏损</button>
      </div>
      <div className="rp-pair">
        <label>扣费后净额（无需正负号）<input inputMode="decimal" value={raw} placeholder="0.00" maxLength={145} onChange={e => setRaw(e.target.value)}/></label>
        <label>币种<input list={linked ? undefined : 'rp-currencies'} value={holding?.currency || currency} maxLength={8} readOnly={!!linked} onChange={e => setCurrency(e.target.value.toUpperCase())}/></label>
        <datalist id="rp-currencies">{[...new Set(['USD', 'CNY', 'HKD', 'SGD', ...rows.map(h => h.currency)])].map(c => <option value={c} key={c}/>)}</datalist>
      </div>
      <label>备注（选填）<input placeholder="如分批卖出、全部赎回" value={note} maxLength={500} onChange={e => setNote(e.target.value)}/></label>
      {entry?.sale && <p className="rp-context">原核对记录 · 卖出 {fmtUnitPrice(entry.sale.quantity)} 份，均价 {fmtUnitPrice(entry.sale.price)}，分摊成本 {fmtUnitPrice(entry.sale.allocated_cost)}，费用 {fmtUnitPrice(entry.sale.fee)} {coin}</p>}
      <div className="rp-preview" aria-live="polite">本次已实现盈亏 {amount == null ? '—' : <Amount value={amount} currency={coin}/>}</div>
    </fieldset>
    <p className={'rp-hint' + (confirm ? ' rp-warn' : '')} role="status">{voiding ? '确认作废这笔记录？作废后不再计入已实现净额，持仓成本保持不变。'
      : confirm ? '已有同日、同标的、同金额的记录。请确认这是另一笔。'
      : raw && amount === null ? '金额请填非负数，盈亏方向由上方按钮选择。'
      : !/^[A-Z]{3,8}$/.test(coin) ? '请填写 3 至 8 位大写字母币种代码。'
      : day > localDay() ? '发生日期不能晚于今天。' : '仅用于记录，不改变持仓数量、剩余成本和现金余额。'}</p>
  </Modal>;
}
