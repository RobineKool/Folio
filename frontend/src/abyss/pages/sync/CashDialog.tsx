import {useEffect, useState} from 'react';
import {api} from '../../api';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';

type CashAccount = {id: string; name: string; currency: string; balance: string; as_of: string; note: string; version: string};
const localDate = (iso: string) => {
  const date = new Date(iso);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
};

export function CashDialog({accountId, onClose, onSaved}: {accountId?: string; onClose: () => void; onSaved: () => void}) {
  const [accounts, setAccounts] = useState<CashAccount[] | null>(null), [selected, setSelected] = useState(accountId || '');
  const [name, setName] = useState(''), [currency, setCurrency] = useState('CNY'), [balance, setBalance] = useState(''), [note, setNote] = useState('');
  const [timestamp, setTimestamp] = useState(() => new Date().toISOString()), [editedDate, setEditedDate] = useState<string | null>(null);
  const [error, setError] = useState(''), [busy, setBusy] = useState(false), [attempt, setAttempt] = useState(0);
  const current = accounts?.find((a) => a.id === selected);
  useEffect(() => {
    let live = true;
    setAccounts(null); setError('');
    api<{accounts: CashAccount[]}>('/cash').then((data) => { if (live) setAccounts(data.accounts); }).catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [attempt]);
  useEffect(() => {
    if (!accounts) return;
    setName(current?.name || ''); setCurrency(current?.currency || 'CNY'); setBalance(current?.balance || ''); setNote(current?.note || '');
    // Keep the exact instant until the user edits it; rounding it to the input's
    // displayed seconds can put it before a recently saved balance.
    setTimestamp(new Date().toISOString()); setEditedDate(null);
    setError(selected && !current ? '现金账户已不存在，请关闭后刷新。' : '');
  }, [accounts, selected, current]);
  const dateValue = editedDate ?? localDate(timestamp);
  const valid = !!accounts && (!selected || !!current) && !!name.trim() && balance !== '' && Number.isFinite(Number(balance)) && Number(balance) >= 0 && !!dateValue;
  async function save() {
    if (!valid || busy) return;
    setBusy(true); setError('');
    try {
      await api('/cash' + (selected ? '/' + selected : ''), {name: name.trim(), currency, balance, as_of: editedDate === null ? timestamp : new Date(editedDate).toISOString(), note, version: current?.version || null});
      onSaved();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <Dialog tag="CASH" title="场外现金" busy={busy} error={error} onClose={onClose} actions={[cancelAction(), {label: '保存余额', kind: 'primary', icon: 'check', disabled: !valid, onClick: () => void save()}]}>
    <div className="am-note"><Icon name="info"/><span>仅记录尚未被券商或交易平台统计的余额，避免重复计入。</span></div>
    {!accounts ? <p className="am-sub">{error ? <button className="text-link" onClick={() => setAttempt((n) => n + 1)}>重新读取现金账户</button> : '正在读取现金账户…'}</p> : <>
      <label className="fld"><span>现金账户</span><select value={selected} disabled={busy} onChange={(e) => setSelected(e.target.value)}><option value="">＋ 新建现金账户</option>{accounts.map((a) => <option key={a.id} value={a.id}>{a.name} · {a.currency}</option>)}</select></label>
      <label className="fld"><span>账户名称</span><span className="inp"><input value={name} maxLength={80} disabled={busy} onChange={(e) => setName(e.target.value)} placeholder="例如：银行卡余额、美元现金"/></span></label>
      <div className="am-grid2"><label className="fld"><span>币种</span><select value={currency} disabled={busy || !!selected} onChange={(e) => setCurrency(e.target.value)}>{['CNY', 'USD', 'HKD', 'SGD', 'EUR'].map((c) => <option key={c}>{c}</option>)}</select></label><label className="fld"><span>当前余额</span><span className="inp"><input type="number" min={0} step="any" value={balance} disabled={busy} onChange={(e) => setBalance(e.target.value)}/></span></label></div>
      <label className="fld"><span>余额截至时间</span><span className="inp"><input type="datetime-local" step={1} value={dateValue} disabled={busy} onChange={(e) => setEditedDate(e.target.value)}/></span></label>
      <label className="fld"><span>备注（选填）</span><span className="inp"><input value={note} maxLength={300} disabled={busy} onChange={(e) => setNote(e.target.value)}/></span></label>
      <p className="am-sub">每个账户独立保存历史。余额设为 0 可清零，账户间转移不计作投资收益。</p>
    </>}
  </Dialog>;
}
