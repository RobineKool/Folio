// Trash: choose what to clean up, pick assets or whole platforms, then one explicit red confirm.
// Same endpoints and rules as the classic AssetManager; the toast offers 撤销.
import {useEffect, useMemo, useState} from 'react';
import {api} from '../../api';
import {selectionIsCurrent} from '../../../assetSelection';
import {fmt} from '../../format';
import {cancelAction, Dialog, type DialogAction} from '../../ui/Dialog';
import {AssetTile} from '../../ui/AssetTile';
import {Icon} from '../../ui/Icon';
import type {Row} from '../../types';

type Scope = {snapshot_id: string; platform_id: string; platform: string; account: string; partition: string; removed: boolean; has_liabilities: boolean; holdings: {id: string; symbol: string; name: string; quantity: string | null; currency: string; removed: boolean}[]};
type Step = 'choose' | 'pick' | 'confirm';
export type Removal = {action: 'remove' | 'restore'; holdings?: {id: string; snapshot_id: string}[]; platforms?: string[]; label: string};

type Props = {rows: Row[]; preset?: Row[]; onClose: () => void; onDone: (removal: Removal) => void; onSync: () => void};

export function RemoveFlow({rows, preset, onClose, onDone, onSync}: Props) {
  const [step, setStep] = useState<Step>(preset ? 'confirm' : 'choose');
  const [scopes, setScopes] = useState<Scope[] | null>(null);
  const [removed, setRemoved] = useState(false);
  const [mode, setMode] = useState<'assets' | 'platforms'>('assets');
  const [selected, setSelected] = useState<string[]>(() => (preset || []).map((h) => h.id));
  const [search, setSearch] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const byId = useMemo(() => new Map(rows.map((h) => [h.id, h])), [rows]);

  useEffect(() => {
    let alive = true;
    api<Scope[]>('/assets/manage').then((value) => {
      if (!alive) return;
      setScopes(value);
      if (preset) {
        const current = value.flatMap((s) => s.holdings.filter((h) => !h.removed).map((h) => ({id: h.id, snapshot_id: s.snapshot_id})));
        if (!selectionIsCurrent({label: '', holdings: preset.map((h) => ({id: h.id, snapshot_id: h.snapshot_id}))}, current)) {
          setError('持仓刚刚更新过，或这项资产已经移除。请重新选择后确认。');
          setSelected([]);
          setStep('pick');
        }
      }
    }).catch((e: Error) => { if (alive) setError(e.message); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const items = useMemo(() => (scopes || []).flatMap((s) => s.holdings.map((h) => ({...h, snapshot_id: s.snapshot_id, platform_id: s.platform_id, platform: s.platform, account: s.account, partition: s.partition}))), [scopes]);
  const platforms = useMemo(() => [...new Set((scopes || []).map((s) => s.platform_id))].map((id) => {
    const list = (scopes || []).filter((s) => s.platform_id === id);
    return {id, name: list[0].platform, scopes: list, count: list.reduce((n, s) => n + s.holdings.length, 0), liabilities: list.some((s) => s.has_liabilities)};
  }), [scopes]);
  const q = search.trim().toLowerCase();
  const visible = items.filter((h) => h.removed === removed && (!q || (h.platform + ' ' + h.name + ' ' + h.symbol).toLowerCase().includes(q)));
  const visiblePlatforms = platforms.filter((p) => p.scopes.some((s) => s.removed === removed) && (!q || p.name.toLowerCase().includes(q)));
  const counts = {in: items.filter((h) => !h.removed).length, out: items.filter((h) => h.removed).length};
  const choices = items.filter((h) => selected.includes(h.id));
  const platformChoices = platforms.filter((p) => selected.includes(p.id));
  const toggle = (id: string) => setSelected((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]));
  const restart = (nextRemoved: boolean, nextMode = mode) => { setRemoved(nextRemoved); setMode(nextMode); setSelected([]); setError(''); };
  const unit = mode === 'platforms' ? '个平台' : '项资产';

  async function save(close: () => void) {
    setBusy(true);
    setError('');
    const removal: Removal = mode === 'platforms'
      ? {action: removed ? 'restore' : 'remove', platforms: selected, label: platformChoices.map((p) => p.name).join('、')}
      : {action: removed ? 'restore' : 'remove', holdings: choices.map((h) => ({id: h.id, snapshot_id: h.snapshot_id})), label: choices.length === 1 ? choices[0].name : `${choices.length} 项资产`};
    try {
      await api('/assets/visibility', {action: removal.action, ...(removal.platforms ? {platforms: removal.platforms} : {holdings: removal.holdings})});
      close();
      onDone(removal);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const value = (id: string, fallback: {quantity: string | null; currency: string}) => {
    const row = byId.get(id);
    return row?.base_value != null ? fmt(row.base_value) : `数量 ${fallback.quantity ?? '未知'} ${fallback.currency}`;
  };
  const tile = (h: {id: string; symbol: string; name: string}) => <AssetTile asset={byId.get(h.id) || {icon: '', symbol: h.symbol, name: h.name, issuer: '', category: 'other'}} size={18}/>;

  let tag = 'CLEAN UP', title = '整理资产与同步', body, actions: DialogAction[] = [cancelAction('关闭')];
  if (step === 'choose') {
    body = <>
      <p className="am-lead">整理你的持仓，从这里开始。</p>
      <div className="am-options">
        <button className="am-opt" onClick={() => setStep('pick')}><span className="am-opt-code">01 / PORTFOLIO</span><b>删除或恢复资产</b><small>决定标的或整个平台是否计入总资产。移除后随时可以恢复，历史记录保留。</small></button>
        <button className="am-opt" onClick={onSync}><span className="am-opt-code">02 / CONNECTIONS</span><b>删除同步</b><small>撤销某次导入，或删除连接、专用凭证和它的同步计划。</small></button>
      </div>
      <p className="am-hint"><Icon name="grip" size={14}/>也可以把一项持仓直接拖到垃圾桶上，跳过前两步。</p>
    </>;
  } else if (step === 'pick') {
    title = '删除或恢复资产';
    body = <>
      <div className="am-row">
        <div className="seg" role="group" aria-label="纳入状态"><button aria-pressed={!removed} onClick={() => restart(false)}>已纳入 {counts.in}</button><button aria-pressed={removed} onClick={() => restart(true)}>已移除 {counts.out}</button></div>
        <div className="seg" role="group" aria-label="管理范围"><button aria-pressed={mode === 'assets'} onClick={() => restart(removed, 'assets')}>单项资产</button><button aria-pressed={mode === 'platforms'} onClick={() => restart(removed, 'platforms')}>整个平台</button></div>
      </div>
      <label className="search remove-search"><Icon name="search"/><input placeholder="平台、名称或代码" aria-label="搜索资产" value={search} onChange={(e) => setSearch(e.target.value)}/></label>
      {scopes === null && !error ? <p className="am-empty">正在读取资产…</p>
        : mode === 'assets' ? (visible.length ? <ol className="am-checks">{visible.map((h) => <li key={h.id}><label className="am-check">
          <input type="checkbox" checked={selected.includes(h.id)} onChange={() => toggle(h.id)}/><i aria-hidden="true"/>{tile(h)}
          <span><b>{h.name}</b><small>{h.symbol} · {h.platform} · {h.account}{h.partition ? ' · ' + h.partition : ''}</small></span><em>{value(h.id, h)}</em>
        </label></li>)}</ol> : <p className="am-empty">{removed ? '还没有移除过资产。' : q ? '没有匹配的资产。' : '没有可移除的资产。'}</p>)
          : (visiblePlatforms.length ? <ol className="am-checks">{visiblePlatforms.map((p) => <li key={p.id}><label className="am-check">
            <input type="checkbox" checked={selected.includes(p.id)} onChange={() => toggle(p.id)}/><i aria-hidden="true"/><span className="asset-tile fund">{[...p.name][0]}</span>
            <span><b>{p.name}</b><small>全部账户与分区{p.liabilities ? ' · 含负债' : ''}</small></span><em>{p.count} 项 · {p.scopes.length} 个分区</em>
          </label></li>)}</ol> : <p className="am-empty">{removed ? '没有已移除的平台。' : '没有可移除的平台。'}</p>)}
      <p className="am-hint"><Icon name="info" size={14}/>{mode === 'platforms' ? '整个平台的资产和负债一起退出统计，不会删除券商资产、账户配置或历史结单。' : '只移除选中的持仓，账户负债仍保留；要一并移除负债，请选择整个平台。'}</p>
    </>;
    actions = [{label: preset ? '取消' : '返回', kind: 'ghost', onClick: (close) => (preset ? close() : setStep('choose'))},
      {label: removed ? '重新纳入所选' : '移除所选', kind: removed ? 'primary' : 'ghost', icon: removed ? 'undo' : 'trash', disabled: !selected.length, note: '先勾选' + (mode === 'platforms' ? '平台' : '资产'), onClick: () => setStep('confirm')}];
  } else {
    tag = removed ? 'RESTORE' : 'REMOVE';
    title = `${removed ? '确认重新纳入' : '确认移除'} ${selected.length} ${unit}`;
    const sum = choices.reduce((n, h) => n + Number(byId.get(h.id)?.base_value || 0), 0);
    body = <>
      {scopes === null ? <p className="am-empty">正在核对这次选择…</p> : <ol className="am-sum">{mode === 'platforms'
        ? platformChoices.map((p) => <li key={p.id}><span className="asset-tile fund">{[...p.name][0]}</span><span><b>{p.name}</b><small>全部账户与分区{p.liabilities ? ' · 含负债' : ''}</small></span><em>{p.count} 项</em></li>)
        : choices.map((h) => <li key={h.id}>{tile(h)}<span><b>{h.name}</b><small>{h.symbol} · {h.platform} · {h.account}</small></span><em>{value(h.id, h)}</em></li>)}</ol>}
      <div className="am-note"><Icon name="info" size={18}/><span>{removed
        ? '恢复后按最近保留的持仓和价格重新计算；需要最新持仓时请手动同步。'
        : mode === 'platforms'
          ? '这些平台的当前资产和负债将退出总资产和配置比例。券商资产、账户配置和历史结单都不受影响，可以在“已移除”里恢复。'
          : `移除后，这 ${choices.length} 项${sum ? `（${fmt(sum)}）` : ''}不再计入总资产和配置比例。持仓记录、成本和标签都会保留，可以在“已移除”里恢复。定时同步不会重新纳入。`}</span></div>
    </>;
    actions = [{label: preset ? '取消' : '返回', kind: 'ghost', onClick: (close) => (preset ? close() : setStep('pick'))},
      {label: removed ? '确认重新纳入' : '确认移除', kind: removed ? 'primary' : 'danger', icon: removed ? 'undo' : 'trash', disabled: !selected.length || scopes === null, onClick: (close) => void save(close)}];
  }
  return <Dialog tag={tag} title={title} wide busy={busy} stepKey={step + mode + String(removed)} onClose={onClose} actions={actions} error={error}>{body}</Dialog>;
}
