import {useState} from 'react';
import {QuoteApprovalDialog} from '../../../QuoteApprovalDialog';
import {api} from '../../api';
import {useDashboard} from '../../data';
import {stamp} from '../../format';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';
import {useToast} from '../../ui/Toast';
import {ScheduleFields, scheduleBody} from './ScheduleDialog';

export function MarketCard() {
  const {state, refresh} = useDashboard(), toast = useToast(), status = state.market;
  const [busy, setBusy] = useState(false), [permissions, setPermissions] = useState<any>(null), [settings, setSettings] = useState(false);
  const notify = (title: string, kind: 'ok' | 'error' = 'ok') => toast({title, kind});
  async function sync(reviewOnly = false, skip = false) {
    setBusy(true);
    try {
      if (!skip) { const p = await api('/market/approvals'); if (p.items.length) { setPermissions(p); return; } }
      if (reviewOnly) { notify('当前可查询标的均已授权公开行情'); return; }
      const r = await api('/market/refresh', {}); notify(r.started ? '正在更新行情，持仓份额保持不变' : '行情正在更新'); void refresh();
    } catch (e) { notify((e as Error).message, 'error'); } finally { setBusy(false); }
  }
  if (!status) return null;
  return <><article className={'task market' + (status.state?.status === 'error' ? ' st-error' : '')} id="market-task" tabIndex={-1}><header><span className="task-ico"><Icon name="chart" size={22}/></span><h3>行情与估值<small>价格与历史波动</small></h3><span className={'st ' + (status.running ? 'run' : 'ready')}>{status.running ? '更新中' : '按授权查询'}</span></header><dl className="task-facts"><div><dt>最近成功</dt><dd>{stamp(status.state?.last_success)}</dd></div><div><dt>下次更新</dt><dd>{stamp(status.next_run)}</dd></div><div><dt>估算部分</dt><dd>{Number(state.valuation?.estimated_weight || 0).toFixed(1)}%<small>{state.valuation?.estimated_count || 0} 项</small></dd></div></dl><p className="task-msg" role="status">{status.state?.message || '只更新价格；持仓份额以最近一次同步或导入为准。'}</p><footer><button className="text-link" disabled={busy || status.running} onClick={() => void sync(true)}>行情授权</button><button className="text-link" onClick={() => setSettings(true)}>设置</button><button className="btn btn-primary btn-sm" disabled={busy || status.running} onClick={() => void sync()}><Icon name="refresh"/>更新价格</button></footer></article>
    {permissions && <QuoteApprovalDialog data={permissions} api={api} onClose={() => setPermissions(null)} onUpdate={() => { setPermissions(null); void sync(false, true); }}/ >}
    {settings && <MarketSettingsDialog onClose={() => setSettings(false)} onSaved={() => { setSettings(false); void refresh(); notify('行情与风险设置已保存'); }}/ >}
  </>;
}

export function MarketSettingsDialog({onClose, onSaved}: {onClose: () => void; onSaved: () => void}) {
  const {state} = useDashboard();
  const [config, setConfig] = useState(state.market.settings), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true); setError('');
    try { await api('/market/settings', {...config, schedule: scheduleBody(config.schedule)}); onSaved(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <Dialog tag="MARKET" title="行情与风险设置" busy={busy} error={error} onClose={onClose} actions={[cancelAction(), {label: '保存设置', kind: 'primary', icon: 'check', onClick: () => void save()}]}>
    <ScheduleFields value={config.schedule} onChange={(schedule) => setConfig({...config, schedule})} minimum={1}/>
    <label className="am-confirm"><input type="checkbox" checked={config.include_estimates} onChange={(e) => setConfig({...config, include_estimates: e.target.checked})}/><i/><span>包含参考估值</span></label>
    <label className="am-confirm"><input type="checkbox" checked={config.allow_yahoo} onChange={(e) => setConfig({...config, allow_yahoo: e.target.checked})}/><i/><span>启用 Yahoo 免费备用报价和历史行情</span></label>
    <p className="am-sub">股票公开报价与历史行情使用 Yahoo；基金净值最多每 6 小时重新查询。查询沿用本地代理，仅发送已授权标的代码。</p>
    <div className="am-grid2"><label className="fld"><span>低／中波动分界（年化 %）</span><span className="inp"><input type="number" min={1} max={50} value={config.low_volatility} onChange={(e) => setConfig({...config, low_volatility: Number(e.target.value)})}/></span></label><label className="fld"><span>中／高波动分界（年化 %）</span><span className="inp"><input type="number" min={2} max={200} value={config.high_volatility} onChange={(e) => setConfig({...config, high_volatility: Number(e.target.value)})}/></span></label></div>
    <p className="am-sub">按历史波动分级需要至少 60 个有效日收益。来源市值持仓中，已识别的股票、ETF、股票基金和商品基金在样本不足时按产品类型暂列中风险。新阈值在下次更新行情后生效。</p>
  </Dialog>;
}
