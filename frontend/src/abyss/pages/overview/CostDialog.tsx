import {useEffect, useMemo, useRef, useState, type ComponentProps, type ComponentType} from 'react';
import {entryId, localDay, netSale, signedAmount, type RealizedEntry, type SaveResult} from '../../../realizedPnl';
import {platform} from '../../../portfolioGrouping';
import {api} from '../../api';
import {fmt, quantity, signed, signedPct, tone} from '../../format';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';
import type {Row} from '../../types';
import {calculateReconcileCost, convertManualCost, costToSave, fmtUnitPrice, getReconcileContext, isValidNonNegativeDecimal, type ReduceMethod} from './costReconcile';

type EntryMode = 'quick' | 'total' | 'unit';

/** Same endpoint and rules as the classic QuickCostModal: cost is in the holding's own currency. */
export function CostDialog({h, onClose, onSaved, modal: Modal = Dialog, post = api}: {
  h: Row; onClose: () => void; onSaved: (text: string, entry?: RealizedEntry) => void;
  modal?: ComponentType<ComponentProps<typeof Dialog>>; post?: (path: string, body: unknown) => Promise<any>;
}) {
  const review = !!h.pnl_needs_review;
  const foreign = !!h.cost_currency && h.cost_currency !== h.currency;
  const qty = h.quantity === null ? NaN : Number(h.quantity);
  const unitOk = Number.isFinite(qty) && qty > 0;
  const savedUnit = h.pnl_manual?.mode === 'unit_cost' && unitOk;
  const ctx = useMemo(() => getReconcileContext(h), [h]);

  const [mode, setMode] = useState<EntryMode>(ctx ? 'quick' : savedUnit ? 'unit' : 'total');
  const [manualMode, setManualMode] = useState<'total' | 'unit'>(savedUnit ? 'unit' : 'total');
  const [input, setInput] = useState(foreign ? '' : savedUnit ? h.pnl_manual!.amount : h.cost ?? '');
  const [changed, setChanged] = useState(false);

  const [tradePrice, setTradePrice] = useState('');
  const [reduceMethod, setReduceMethod] = useState<ReduceMethod>('diluted');
  const [quickTouched, setQuickTouched] = useState(false);

  const [journalId] = useState(entryId);
  const [record, setRecord] = useState(false), [fee, setFee] = useState(''), [day, setDay] = useState(localDay);
  const [duplicate, setDuplicate] = useState('');
  const saved = useRef<(() => void) | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const raw = input.trim() === '' ? null : Number(input);
  const valid = raw === null || (Number.isFinite(raw) && raw >= 0);

  const tradeTrimmed = tradePrice.trim();
  const tradeValid = isValidNonNegativeDecimal(tradePrice);
  const calc = useMemo(() => (ctx ? calculateReconcileCost(ctx, tradePrice, reduceMethod) : null), [ctx, tradePrice, reduceMethod]);

  const quickCost = ctx && calc ? costToSave(ctx, calc) : null;
  const canRecord = mode === 'quick' && ctx?.action === 'reduce' && !ctx.isReceipt && reduceMethod === 'average';
  const recording = canRecord && record;
  const net = netSale(calc?.realizedPnl, fee);
  const checkKey = JSON.stringify([tradeTrimmed, fee, day]);
  const confirmedDuplicate = recording && duplicate === checkKey;
  const saleReady = net !== null && !!day && day <= localDay();
  const fields = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!recording || !fields.current) return;
    const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches ||
      document.querySelector('.motion-paused,.motion-light');
    fields.current.scrollIntoView({behavior: reduced ? 'instant' : 'smooth', block: 'nearest'});
  }, [recording, confirmedDuplicate]);
  const total = mode === 'quick'
    ? (calc ? Number(calc.totalCost) : null)
    : (raw === null || !valid ? null : mode === 'unit' ? raw * qty : raw);
  const value = h.value === null ? null : Number(h.value);
  const pnl = total !== null && value !== null ? value - total : null;
  const rate = pnl !== null && total !== null && total > 0 ? (pnl / total) * 100 : null;

  const canSave = mode === 'quick'
    ? (quickCost !== null && tradeValid && !busy && (!recording || saleReady))
    : (valid && (changed || (review && raw !== null)) && !busy);

  function switchMode(next: EntryMode) {
    if (next === mode) return;
    setRecord(false); setDuplicate('');
    if (next === 'quick') {
      setMode('quick');
      return;
    }
    if (mode === 'quick') {
      if (calc && (quickTouched || tradeTrimmed !== '')) {
        setInput(next === 'unit' ? calc.unitCost : calc.totalCost);
        setManualMode(next);
        setChanged(true);
      } else if (next !== manualMode) {
        if (raw !== null && valid && unitOk) {
          setInput(convertManualCost(input, h.quantity, next));
        }
        setManualMode(next);
      }
      setMode(next);
      return;
    }
    if (raw !== null && valid && unitOk) {
      setInput(convertManualCost(input, h.quantity, next));
    }
    setManualMode(next);
    setMode(next);
    setChanged(true);
  }

  function applyQuickToManual() {
    if (!calc) return;
    setRecord(false); setDuplicate('');
    setInput(calc.unitCost);
    setManualMode('unit');
    setMode('unit');
    setChanged(true);
  }

  async function save(close: () => void) {
    if (!canSave || saved.current) return;
    setBusy(true);
    setError('');
    try {
      if (mode === 'quick') {
        if (!calc || !ctx || !quickCost) return;
        const realized = recording ? {id: journalId, day, price: tradeTrimmed, fee: fee.trim(), confirmed: true, allow_duplicate: confirmedDuplicate} : undefined;
        const response: SaveResult | {ok: true} = await post('/holdings/' + h.id + '/cost', {
          snapshot_id: h.snapshot_id, previous_cost_at: h.pnl_manual?.at, ...quickCost, realized,
        });
        if ('duplicate' in response) { setDuplicate(checkKey); return; }
        const entry = 'entry' in response ? response.entry : undefined;
        const op = ctx.action === 'add' ? '加仓' : '减仓';
        const basis = quickCost.cost_mode === 'unit' ? '单位成本' : '剩余总成本';
        const text = entry ? `${h.symbol} 已记录净额 ${signedAmount(entry.amount)} ${h.currency}。`
          : `${h.symbol} 已按${op}核对保存${basis} ${fmtUnitPrice(quickCost.cost)} ${h.currency}，盈亏已重新计算。`;
        saved.current = () => onSaved(text, entry);
        close();
        return;
      }
      await post('/holdings/' + h.id + '/cost', {snapshot_id: h.snapshot_id, cost: raw === null ? null : input.trim(), cost_mode: mode});
      saved.current = () => onSaved(raw === null ? `${h.symbol} 的成本已设为未知，盈亏显示为待补充。` : `${h.symbol} 的盈亏已按新成本重新计算。`);
      close();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      if (!saved.current) setBusy(false);
    }
  }

  const actionLabel = confirmedDuplicate ? '仍保存并记录' : recording ? '保存成本并记一笔' : mode === 'quick'
    ? (calc?.clampedZero ? '按 0 成本保存' : '应用并保存')
    : (review && !changed ? '确认成本' : '保存成本');

  const actionNote = recording && !saleReady ? '请核对卖出均价、费用和日期' : mode === 'quick' && calc && !quickCost ? '计算结果超出可保存的精度，请手动核对成本' : mode === 'quick'
    ? (!tradeValid ? '请输入不小于 0 的均价' : !calc ? (ctx?.action === 'add' ? '请先填写本次加仓均价' : '请先填写本次减仓均价') : undefined)
    : (!valid ? '请输入不小于 0 的数字' : undefined);

  const title = [review ? '核对成本' : h.cost == null ? '补充成本' : '修改成本', h.symbol, h.accountTag].filter(Boolean).join(' · ');
  const provider = h.accountTag && platform(h.source);
  return <Modal tag={review ? 'REVIEW' : 'COST'} title={title} onClose={() => (saved.current || onClose)()} busy={busy} error={error}
    actions={[cancelAction(), {label: actionLabel, kind: 'primary', icon: 'check', disabled: !canSave, note: actionNote, onClick: (close) => void save(close)}]}>
    <p className="am-sub">{[h.name, provider, h.account || h.source, h.partition_label].filter(Boolean).join(' · ')}</p>
    {review && mode !== 'quick' && <div className="am-warn"><Icon name="alert" size={18}/><span>{
      h.pnl_manual?.mode === 'amount'
        ? '持有数量和上次设置手动盈亏时不同。上次保存的是盈亏金额而非成本，请直接填写当前剩余持仓的成本。'
        : ctx
          ? '持有数量和上次设置成本时不同。可直接填写当前剩余持仓成本，或切回“便捷成本核对”按均价自动换算。'
          : '持有数量和上次设置成本时不同。如果期间有买入或卖出，请按当前剩余持仓重新填写成本；没有变化就直接确认。'
    }</span></div>}
    {foreign && <div className="am-note"><Icon name="info" size={18}/><span>当前自动成本以 {h.cost_currency} 记录。这里需要填写 {h.currency} 成本，保存后会替换这项持仓的自动成本。</span></div>}
    {ctx ? <dl className="am-facts">
      <div>
        <dt>持有数量变动</dt>
        <dd>{fmtUnitPrice(ctx.currQty)}<small>上次 {fmtUnitPrice(ctx.prevQty)}（{ctx.action === 'add' ? '+' : '−'}{fmtUnitPrice(ctx.deltaQty)}）</small></dd>
      </div>
      <div>
        <dt>上次核对成本</dt>
        <dd>{ctx.prevUnitCost !== null ? fmtUnitPrice(ctx.prevUnitCost) : fmtUnitPrice(ctx.prevTotalCost)}<small>{ctx.prevUnitCost !== null ? `${ctx.currency}/份 · 总成本 ${fmtUnitPrice(ctx.prevTotalCost)}` : `${ctx.currency} · 上次总成本`}</small></dd>
      </div>
      <div>
        <dt>当前市值</dt>
        <dd>{fmt(h.value)}<small>{h.currency}</small></dd>
      </div>
    </dl> : <dl className="am-facts">
      <div><dt>当前持有数量</dt><dd>{quantity(h.quantity)}</dd></div>
      <div><dt>当前剩余总成本</dt><dd>{h.cost == null ? '未知' : fmt(h.cost)}<small>{h.cost_currency || h.currency}</small></dd></div>
      <div><dt>当前市值</dt><dd>{fmt(h.value)}<small>{h.currency}</small></dd></div>
    </dl>}
    <div className="am-field"><span>{ctx ? '核对与录入方式' : '成本录入方式'}</span>
      <div className="seg" role="group" aria-label={ctx ? '核对与录入方式' : '成本录入方式'}>
        {ctx && <button aria-pressed={mode === 'quick'} onClick={() => switchMode('quick')}>便捷成本核对</button>}
        <button aria-pressed={mode === 'total'} onClick={() => switchMode('total')}>剩余持仓总成本</button>
        <button aria-pressed={mode === 'unit'} disabled={!unitOk} title={unitOk ? undefined : '份额未知，只能录入总成本'} onClick={() => switchMode('unit')}>单位持仓成本价</button>
      </div>
      {!unitOk && <small className="am-why-inline">份额未知，只能录入剩余持仓总成本。</small>}
    </div>

    {mode === 'quick' && ctx ? <div className={'am-quick ' + (ctx.action === 'add' ? 'is-add' : 'is-reduce')}>
      <div className="am-quick-head">
        <span className={'am-qbadge ' + (ctx.action === 'add' ? 'is-add' : 'is-reduce')}>
          {ctx.action === 'add' ? `自动识别 · 加仓 +${fmtUnitPrice(ctx.deltaQty)}` : `自动识别 · 减仓 −${fmtUnitPrice(ctx.deltaQty)}`}
        </span>
        <span className="am-quick-delta">
          {ctx.action === 'add'
            ? '填写本次买入均价，自动加权算出新成本价'
            : reduceMethod === 'diluted'
              ? '填写本次卖出均价，自动核算摊薄后的新成本价'
              : '保持原单位成本价不变，按当前持有数量调整剩余总成本'}
        </span>
      </div>

      <p className="am-quick-empty">{ctx.isReceipt
        ? '凭证份额变化不能用于推算已实现盈亏。请核实成交后在「记一笔」中单独记录。'
        : '按两次持仓的数量差额核算。期间有双向交易、拆并或费用调整时，请直接录入核对后的成本。'}</p>
      {ctx.action === 'reduce' && <div className="am-quick-method">
        <span>减仓核算方式</span>
        <div className="seg seg-sm" role="group" aria-label="减仓核算方式">
          <button aria-pressed={reduceMethod === 'diluted'} onClick={() => { setRecord(false); setDuplicate(''); setReduceMethod('diluted'); setQuickTouched(true); }}>按减仓均价摊薄</button>
          <button aria-pressed={reduceMethod === 'average'} onClick={() => { setReduceMethod('average'); setQuickTouched(true); }}>持仓均价不变</button>
        </div>
      </div>}

      <label className="am-field am-quick-field">
        <span>{ctx.action === 'add'
          ? `本次加仓均价（${h.currency}）`
          : reduceMethod === 'diluted'
            ? `本次减仓均价（${h.currency}）`
            : `本次减仓均价（${h.currency}${recording ? '' : '，选填'}）`}</span>
        <span className="inp">
          <input autoFocus inputMode="decimal" autoComplete="off" value={tradePrice} aria-invalid={!tradeValid}
            placeholder={ctx.action === 'add' ? '输入买入均价（送股/奖励可填 0）' : reduceMethod === 'diluted' || recording ? '输入卖出均价' : '可留空直接应用原均价'}
            onChange={(e) => { setTradePrice(e.target.value); setQuickTouched(true); }}/>
          <small>{h.currency}</small>
        </span>
      </label>

      {!tradeValid ? <p className="am-quick-empty is-err">请输入不小于 0 的数字。</p>
        : calc ? <div className="am-quick-result" aria-live="polite">
          <div className="am-quick-grid">
            <div>
              <span>算出单位成本价</span>
              <strong>{fmtUnitPrice(calc.unitCost)}<small>{h.currency}</small></strong>
            </div>
            <div>
              <span>算出剩余总成本</span>
              <strong>{fmtUnitPrice(calc.totalCost)}<small>{h.currency}</small></strong>
            </div>
          </div>
          <p className="am-quick-formula">{
            ctx.action === 'add'
              ? `公式：(${fmtUnitPrice(ctx.prevTotalCost)} + ${fmtUnitPrice(ctx.deltaQty)} × ${fmtUnitPrice(tradeTrimmed)}) ÷ ${fmtUnitPrice(ctx.currQty)}`
              : reduceMethod === 'diluted'
                ? `公式：(${fmtUnitPrice(ctx.prevTotalCost)} − ${fmtUnitPrice(ctx.deltaQty)} × ${fmtUnitPrice(tradeTrimmed)}) ÷ ${fmtUnitPrice(ctx.currQty)}`
                : `公式：保持原单位成本价 ${fmtUnitPrice(ctx.prevUnitCost)} × 当前数量 ${fmtUnitPrice(ctx.currQty)}`
          }</p>
          {calc.realizedPnl !== null && !recording && <p className="am-quick-pnl">
            本次减仓参考已实现盈亏（未扣卖出费用） <b className={tone(calc.realizedPnl)}>{(Number(calc.realizedPnl) > 0 ? '+' : '') + fmtUnitPrice(calc.realizedPnl)} {h.currency}</b>
          </p>}
          {calc.clampedZero && <p className="am-quick-clamp">
            <Icon name="alert" size={14}/>
            <span>本次减仓回笼 {fmtUnitPrice(calc.tradeAmount)} {h.currency} 已超过原总成本（理论摊薄总成本 {fmtUnitPrice(calc.rawTotalCost)} {h.currency}）。系统成本下限为 0，保存后将按 0 成本记录；如需保留原均价，可切换为“持仓均价不变”。</span>
          </p>}
          <div className="am-quick-foot">
            <button type="button" className="text-link" onClick={applyQuickToManual}>填入单位成本框微调 ›</button>
          </div>
        </div> : <p className="am-quick-empty">{ctx.action === 'add' ? '输入加仓均价后，这里会实时显示新成本价和总成本。' : '输入减仓均价后，这里会实时显示摊薄后的新成本价和总成本。'}</p>}
      {ctx.action === 'reduce' && !ctx.isReceipt && reduceMethod === 'diluted' && <p className="am-quick-empty">摊薄已抵扣卖出回款。可另行手记盈亏，或选「持仓均价不变」同时记录。</p>}
      {canRecord && <div className="rp-sale" ref={fields}>
        <label className="am-confirm"><input type="checkbox" checked={record} disabled={busy} onChange={e => { setRecord(e.target.checked); setDuplicate(''); }}/><i aria-hidden="true"/>
          <span>同时记录已实现盈亏 · 实验<small>我确认{h.accountTag && `「${provider}」账户 ${h.accountTag} `}在此期间仅卖出 {fmtUnitPrice(ctx.deltaQty)} 份，原成本可用于计算本次盈亏。</small></span>
        </label>
        {recording && <div className="rp-form rp-pane">
          <div className="rp-pair">
            <label>卖出费用（{h.currency}）<input inputMode="decimal" placeholder="无费用请填 0" value={fee} maxLength={72} onChange={e => setFee(e.target.value)}/></label>
            <label>卖出日期<input type="date" max={localDay()} value={day} onChange={e => setDay(e.target.value)}/></label>
          </div>
          <div className="rp-preview" aria-live="polite">本次已实现净额 <b className={tone(net)}>{net === null ? '—' : signedAmount(net) + ' ' + h.currency}</b></div>
          {confirmedDuplicate && <p role="alert">已有同日、同标的、同金额的记录。请确认这是另一笔，或取消联记后只保存成本。</p>}
        </div>}
      </div>}
    </div> : <label className="am-field"><span>{mode === 'unit' ? `单位持仓成本价（${h.currency}）` : `剩余持仓总成本（${h.currency}，含买入费用）`}</span>
      <span className="inp"><input autoFocus inputMode="decimal" autoComplete="off" value={input} aria-invalid={!valid} placeholder="未知请留空" onChange={(e) => { setInput(e.target.value); setChanged(true); }}/><small>{h.currency}</small></span>
    </label>}

    <p className="am-live" aria-live="polite">{mode === 'quick'
      ? (calc && !quickCost ? '计算结果超出可保存的精度，请手动核对成本。' : !tradeValid ? '请输入有效的均价后再应用。'
        : !calc ? '填好均价后，点击下方“应用并保存”即可直接生效。'
          : pnl === null ? '暂无市值，保存后会在有行情时按这个成本计算盈亏。'
            : <>应用后持仓盈亏 <b className={tone(pnl)}>{signed(pnl)} {h.currency}{rate !== null ? ` · ${signedPct(rate)}` : ''}</b></>)
      : (!valid ? '请输入不小于 0 的数字。'
        : raw === null ? (changed ? '留空保存会把成本设为未知，盈亏显示为待补充。' : '请填写当前剩余持仓的成本。')
          : pnl === null ? '暂无市值，保存后会在有行情时按这个成本计算盈亏。'
            : <>按这个成本：持仓盈亏 <b className={tone(pnl)}>{signed(pnl)} {h.currency} · {signedPct(rate)}</b>{mode === 'unit' && <small>剩余持仓总成本 {fmt(total)} {h.currency}（按当前数量 {quantity(h.quantity)} 换算）</small>}</>)}</p>
    <p className="am-hint"><Icon name="info" size={14}/>保存后按成本计算盈亏，并替换原有的手动盈亏金额。成本会跨同步保留，数量变化时会提醒核对。</p>
  </Modal>;
}
