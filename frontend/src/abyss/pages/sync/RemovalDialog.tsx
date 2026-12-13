import {useEffect, useState} from 'react';
import type {RemovalTarget} from '../../../ImportHistory';
import {api} from '../../api';
import {stamp} from '../../format';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';

/** The server supplies the exact affected records and a revision checked again at commit time. */
export function RemovalDialog({target, connection, title, onClose, onSaved}: {target: RemovalTarget; connection?: any; title: string; onClose: () => void; onSaved: () => void}) {
  const [plan, setPlan] = useState<any>(null), [clear, setClear] = useState(!connection), [error, setError] = useState(''), [busy, setBusy] = useState(false), [attempt, setAttempt] = useState(0);
  const [connectionRevision, setConnectionRevision] = useState(connection?.revision);
  const targetKey = JSON.stringify(target);
  useEffect(() => {
    let live = true; setPlan(null); setError('');
    const currentConnection = attempt > 0 && connection?.protocol_version === 3
      ? api<any[]>('/connectors/connections').then((rows) => {
        const current = rows.find((c) => c.id === connection.id);
        if (!current) throw new Error('连接已删除，请关闭后刷新列表。');
        return current.revision;
      }) : Promise.resolve(connection?.revision);
    Promise.all([api('/imports/removal-preview', JSON.parse(targetKey)), currentConnection]).then(([value, revision]) => {
      if (live) { setPlan(value); setConnectionRevision(revision); }
    }).catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [targetKey, attempt, connection?.id, connection?.protocol_version, connection?.revision]);
  async function remove() {
    if (!plan || busy) return;
    setBusy(true); setError('');
    try {
      if (connection && !clear) await api((connection.protocol_version === 3 ? '/connectors/connections/' : '/connections/adapters/') + connection.id + '/disconnect', {revision: connectionRevision});
      else await api('/imports/remove', {...target, revision: plan.revision});
      onSaved();
    } catch (e) { setError((e as Error).message); setPlan(null); }
    finally { setBusy(false); }
  }
  return <Dialog tag="DELETE" title={title} wide busy={busy} error={error} onClose={onClose} actions={[cancelAction(), {label: connection && !clear ? '确认删除连接' : '确认删除并回退', kind: 'danger', icon: 'trash', disabled: !plan, onClick: () => void remove()}]}>
    {connection && <label className="am-confirm"><input type="checkbox" checked={clear} disabled={busy} onChange={(e) => setClear(e.target.checked)}/><i/><span>同时清理这条连接导入的持仓记录</span></label>}
    {!plan && !error && <p className="am-sub" role="status">正在核对删除与保留的内容…</p>}
    {!plan && error && <button className="text-link" disabled={busy} onClick={() => setAttempt((n) => n + 1)}>重新核对删除范围</button>}
    {plan && <>
      <p className="am-sub">{plan.connection_name || plan.accounts.join('、') || '所选记录'}</p>
      <div className="am-grid2"><div className="am-col del"><b>将删除</b><ul>
        {connection && <li>这条连接、自动计划及专用凭证</li>}
        {clear && <li>{plan.count} 条导入记录 · {plan.holding_count} 条持仓明细</li>}
        {clear && plan.adapter_cleanup && <li>{plan.account_count} 个账户 · {plan.connection_count} 条连接及专用凭证</li>}
        {clear && plan.observation_count > 0 && <li>{plan.observation_count} 条受影响的净资产历史点</li>}
      </ul></div><div className="am-col keep"><b>将保留</b><ul>
        {connection && !clear && <li>全部 {plan.count} 条导入记录及 {plan.holding_count} 条持仓明细、历史与成本</li>}
        {!plan.adapter_cleanup && <li>本地账户、其他连接及与本次清理无关的导入</li>}
        <li>适配包及共用邮箱登录</li><li>仍对应保留资产的手动设置</li>
      </ul></div></div>
      {clear && <>
        {!!plan.selected?.length && <div className="data-table"><table><caption>将撤销的导入</caption><thead><tr><th>账户</th><th>持仓截至</th><th>导入于</th></tr></thead><tbody>{plan.selected.map((r: any) => <tr key={r.id}><td>{r.account}</td><td>{stamp(r.as_of)}</td><td>{stamp(r.fetched_at)}</td></tr>)}</tbody></table></div>}
        <h3 className="removal-heading">删除后的持仓来源</h3>
        {plan.remaining.length ? <ul className="am-sum">{plan.remaining.map((r: any) => <li key={r.id}><Icon name="file"/><span><b>{r.account} · {r.partition_id || r.method}</b><small>{stamp(r.as_of)} · {r.holding_count} 项持仓</small></span></li>)}</ul> : <p className="am-sub">涉及的账户将不再有已导入持仓，其他账户不受影响。</p>}
        {plan.accounts.filter((a: string) => !plan.remaining.some((r: any) => r.account === a)).length > 0 && plan.remaining.length > 0 && <p className="am-sub">无剩余持仓：{plan.accounts.filter((a: string) => !plan.remaining.some((r: any) => r.account === a)).join('、')}</p>}
        {(plan.connection_notes || []).map((note: string) => <p className="am-sub" key={note}>{note}</p>)}
        {plan.paused_jobs.length > 0 && <p className="am-sub">相关计划将删除或暂停；核对剩余持仓后可重新配置。</p>}
        <div className="am-note"><Icon name="alert"/><span>清理记录无法直接撤销，需要重新导入或从备份恢复。受影响的历史净资产不能按过去价格重建。</span></div>
      </>}
    </>}
  </Dialog>;
}
