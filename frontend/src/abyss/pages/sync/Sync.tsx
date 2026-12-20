import {useEffect, useState} from 'react';
import {AccountWizard} from '../../../AccountWizard';
import {SyncDataSummary} from '../../../SyncDataSummary';
import {AccountMigrationHistory, PlatformMigrationHistory} from '../../../AccountMigrationHistory';
import {adapterTasks, connectionDisplayName, groupAccounts} from '../../../adapterAccounts';
import {emptyAccountCandidates} from '../../../EmptyAccountRemoval';
import type {RemovalTarget} from '../../../ImportHistory';
import {api} from '../../api';
import {useDashboard} from '../../data';
import {fmt, stamp} from '../../format';
import {useMotion} from '../../motion';
import {useNav} from '../../shell/nav';
import type {Job} from '../../types';
import {useResources} from '../../useResources';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';
import {EmptyPanel, ErrorNotice, Hub, PageFooter, SectionHead} from '../../ui/PageParts';
import {useToast} from '../../ui/Toast';
import {MarketCard} from './MarketCard';
import {CashDialog} from './CashDialog';
import {RemovalDialog} from './RemovalDialog';
import {ScheduleDialog} from './ScheduleDialog';

const scheduleText = (s: Job['config']['schedule']) => s.mode === 'off' ? '仅手动' : s.mode === 'interval' ? `每 ${s.minutes} 分钟` : `每日 ${s.times.join('、')}`;
const methods: Record<string, string> = {api: 'API', mail: '邮件', desktop: '桌面', web: '网页', statement: '结单', certificate: '资产证明', csv: 'CSV', manual: '手动导入', adapter: '适配包'};
type Configuring = {adapter: string; account?: string; connection?: string; step?: number};

export function Sync() {
  const {state, names, refresh} = useDashboard(), {page, intent, done, go} = useNav(), {moving} = useMotion(), toast = useToast();
  const {data, error, reload} = useResources(['/adapters', '/accounts', '/connectors/connections', '/platforms', '/imports', '/cash'], page === 'sync');
  const [catalog, accounts, connections, platformData, imports, cash] = data || [{installed: []}, [], [], {platforms: []}, {items: [], connections: []}, {accounts: []}];
  const platforms = platformData.platforms;
  const [configuring, setConfiguring] = useState<Configuring | null>(null), [picking, setPicking] = useState(false), [schedule, setSchedule] = useState<Job | null>(null);
  const [removal, setRemoval] = useState<{target: RemovalTarget; connection?: any; title: string} | null>(null), [emptyAccount, setEmptyAccount] = useState<any>(null);
  const [cashId, setCashId] = useState<string | null>(null), [pending, setPending] = useState(false);
  const [eventFilter, setEventFilter] = useState('all'), [source, setSource] = useState(''), [importAccount, setImportAccount] = useState(''), [importPage, setImportPage] = useState(0);
  const [target, setTarget] = useState(''), [landing, setLanding] = useState('');
  const changed = async () => { await Promise.all([reload(), refresh()]); };
  const notify = (title: string, kind: 'ok' | 'error' = 'ok') => toast({title, kind});
  const tasks: Job[] = [...state.jobs.filter((j) => j.id === 'fx'), ...adapterTasks(connections, catalog, accounts, platforms)];
  const groups = [...new Set(tasks.map((j) => j.platformId || 'other'))].map((id) => ({id, name: tasks.find((j) => j.platformId === id)?.platformName || '汇率与其他数据', jobs: tasks.filter((j) => (j.platformId || 'other') === id)}));
  const enabled = catalog.installed.filter((a: any) => a.enabled && !a.missing && !a.uninstalled && a.manifest.protocol_version === 3);
  const selected = enabled.find((a: any) => a.id === configuring?.adapter);
  const errors = tasks.filter((j) => !j.running && j.state.status === 'error').length;
  const eventRows = state.events.filter((e) => (!source || e.source === source) && (eventFilter === 'all' || e.status === 'error'));
  const eventSources = [...new Set([...state.events.map((e) => e.source), ...(source ? [source] : [])])];
  const importRows = imports.items.filter((r: any) => !importAccount || r.account_id === importAccount);
  const pages = Math.max(1, Math.ceil(importRows.length / 20)), currentPage = Math.min(importPage, pages - 1);
  const importAccounts = [...new Map<string, string>(imports.items.map((r: any) => [r.account_id, r.account])).entries()];
  const emptyIds = new Set(emptyAccountCandidates(accounts, connections).map((a: any) => a.id));
  const revision = JSON.stringify([tasks.map((j) => [j.id, j.adapterConnection?.account_id]), imports.items.map((r: any) => [r.source, r.account_id])]);

  useEffect(() => {
    if (page !== 'sync' || !intent || !data) return;
    let id = '';
    if (intent.kind === 'records') { setSource(intent.source || ''); setEventFilter('all'); id = 'sync-records'; }
    else if (intent.kind === 'section') id = intent.id;
    else if (intent.kind === 'task') {
      if (!intent.source) id = 'market-task';
      else {
        const src = intent.source, ids = new Set(imports.items.filter((r: any) => r.source === src).map((r: any) => r.account_id));
        const matches = tasks.filter((j) => j.id === src || j.adapterConnection?.id === src || j.adapterConnection?.migration_source === src || ids.has(j.adapterConnection?.account_id));
        if (matches.length === 1) id = 'task-' + matches[0].id;
        else if (matches.length > 1) id = 'platform-' + (matches[0].platformId || 'other');
        else { id = 'sync-accounts'; setLanding(`${names[src] || src} 当前没有可执行的同步任务。可在账户区配置连接，或重新导入最新持仓。`); }
      }
    } else return;
    done(); setTarget(id);
    requestAnimationFrame(() => { const el = document.getElementById(id); el?.scrollIntoView({behavior: moving ? 'smooth' : 'instant', block: 'center'}); el?.focus({preventScroll: true}); });
  }, [page, intent, data, revision, moving, done, names]);
  useEffect(() => { if (!target) return; const timer = window.setTimeout(() => setTarget(''), 4000); return () => window.clearTimeout(timer); }, [target]);

  async function sync(job: Job) {
    if (job.adapterConnection) { setConfiguring({adapter: job.adapterId!, account: job.adapterConnection.account_id, connection: job.adapterConnection.id, step: 3}); return; }
    setPending(true);
    try { const r = await api('/sync/fx', {}); notify(r.started ? '已开始更新参考汇率' : '参考汇率正在更新'); void refresh(); }
    catch (e) { notify((e as Error).message, 'error'); } finally { setPending(false); }
  }
  const openSettings = (job: Job) => job.adapterConnection ? setConfiguring({adapter: job.adapterId!, account: job.adapterConnection.account_id, connection: job.adapterConnection.id, step: job.configured ? 4 : 2}) : setSchedule(job);
  const deleteConnection = (c: any) => setRemoval({target: {connection_id: c.id}, connection: c, title: '删除同步连接'});
  return <>
    <Hub stats={[
      {code: '01 / CONNECTIONS', label: '同步任务', value: tasks.length, unit: '项', foot: `${tasks.filter((j) => j.configured).length} 项已配置 · ${tasks.filter((j) => j.running).length} 项正在运行`},
      {code: '02 / ATTENTION', label: '需要检查', value: errors, unit: '项', tone: errors ? 'danger' : 'gain', foot: errors ? '查看失败记录并检查连接' : '当前任务没有报错', onClick: () => { setEventFilter('errors'); setSource(''); document.getElementById('sync-records')?.scrollIntoView({behavior: moving ? 'smooth' : 'instant'}); }},
      {code: '03 / SCHEDULED', label: '自动计划', value: tasks.filter((j) => j.config.schedule.mode !== 'off').length, unit: '项', foot: '本机后台运行时按计划同步'},
    ]}/>
    <ErrorNotice message={error} retry={() => void reload()}/>
    <section className="psec" id="sync-tasks" tabIndex={-1}><SectionHead tag="SYNC" title="同步任务" tools={<button className="btn btn-primary btn-sm" onClick={() => setPicking(true)}><Icon name="plus"/>配置账户</button>}/><p className="pnote"><Icon name="clock"/>读取后先预览，再确认保存。自动计划需要本机后台运行。</p>
      {!data && !error && <EmptyPanel>正在读取账户与同步任务…</EmptyPanel>}
      {groups.map((g) => <section className="tgroup" key={g.id} id={'platform-' + g.id} tabIndex={-1}><div className="tg-head"><b>{g.name}</b><span>{g.jobs.length} TASKS</span></div><div className="task-grid">{g.jobs.map((j) => {
        const running = j.running || j.id === 'fx' && pending;
        const status = running ? 'run' : j.state.status === 'error' ? 'error' : j.state.status === 'waiting' ? 'warn' : j.configured ? 'ok' : 'idle';
        return <article key={j.id} id={'task-' + j.id} tabIndex={-1} className={'task st-' + status + (target === 'task-' + j.id ? ' is-target' : '')}><header><span className="task-ico"><Icon name={j.id === 'fx' ? 'chart' : 'refresh'} size={22}/></span><h3>{j.name}</h3><span className={'st ' + status}>{running ? '同步中' : status === 'error' ? '需检查' : status === 'warn' ? '等待前台' : j.configured ? '已就绪' : '待核对'}</span></header><dl className="task-facts"><div><dt>同步计划</dt><dd>{scheduleText(j.config.schedule)}{j.config.schedule.mode === 'daily' && <small>{j.config.schedule.timezone}</small>}</dd></div><div><dt>最近成功</dt><dd>{stamp(j.state.last_success)}</dd></div><div><dt>下次执行</dt><dd>{!j.configured ? '等待核对' : j.config.schedule.mode === 'off' ? '手动触发' : stamp(j.state.next_run)}</dd></div></dl><SyncDataSummary items={j.syncData||[]} compact/><p className="task-msg" role="status">{j.state.message || '先核对本次读取的完整持仓，再确认保存。'}</p>{j.adapterConnection?.kind === 'desktop' && <p className="task-hint">桌面来源仅支持手动读取，请保持目标应用在前台。</p>}<footer><button className="text-link" onClick={() => openSettings(j)} disabled={running}>设置计划</button>{j.adapterConnection && <button className="text-link danger-link" aria-label={'删除连接 ' + j.name} disabled={running} onClick={() => deleteConnection(j.adapterConnection)}><Icon name="trash"/></button>}<button className="btn btn-primary btn-sm" disabled={running} onClick={() => void sync(j)}><Icon name="refresh"/>{running ? '同步中…' : !j.configured ? '继续核对' : j.adapterConnection?.kind === 'desktop' ? '显示应用并同步' : '立即同步'}</button></footer></article>;
      })}</div></section>)}
      {data && !tasks.length && <EmptyPanel>还没有同步任务。安装适配包后可配置账户；手动与 CSV 导入仍可使用。</EmptyPanel>}
      <div className="sub-head"><b>MARKET</b><span>行情与估值</span></div><MarketCard/>
      {!!connections.filter((c: any) => !tasks.some((j) => j.adapterConnection?.id === c.id)).length && <details className="pnl pending-connections"><summary>未就绪或已停用的连接</summary>{connections.filter((c: any) => !tasks.some((j) => j.adapterConnection?.id === c.id)).map((c: any) => <div className="carry-row" key={c.id}><span>{connectionDisplayName(c, catalog.installed.find((a: any) => a.id === c.adapter_id)?.manifest, accounts.find((a: any) => a.id === c.account_id))}<small>{c.verified ? '适配包停用或不可用' : '尚需授权与首次核对'}</small></span>{enabled.some((a: any) => a.id === c.adapter_id) && <button className="text-link" onClick={() => setConfiguring({adapter: c.adapter_id, account: c.account_id, connection: c.id})}>继续配置</button>}<button className="text-link danger-link" disabled={c.running} onClick={() => deleteConnection(c)}>删除连接</button></div>)}</details>}
    </section>
    <section className="psec" id="sync-records" tabIndex={-1}><SectionHead tag="RECORDS" title="同步记录" count={eventRows.length} tools={<div className="seg"><button aria-pressed={eventFilter === 'all'} onClick={() => setEventFilter('all')}>全部</button><button aria-pressed={eventFilter === 'errors'} onClick={() => setEventFilter('errors')}>仅失败</button></div>}/><div className="record-controls"><label>任务<select aria-label="按任务筛选同步记录" value={source} onChange={(e) => setSource(e.target.value)}><option value="">全部任务</option>{eventSources.map((s) => <option key={s} value={s}>{state.events.find((e) => e.source === s)?.name || names[s] || s}</option>)}</select></label>{source && <button className="text-link" onClick={() => setSource('')}>清除任务筛选</button>}</div><ol className="rec-list">{eventRows.map((e, i) => <li className={'rec st-' + (e.status === 'error' ? 'error' : e.status === 'success' ? 'ok' : 'cancel')} key={e.id || e.at + e.source + i}><span className={'st ' + (e.status === 'error' ? 'error' : e.status === 'success' ? 'ok' : 'idle')}>{e.status === 'error' ? '失败' : e.status === 'success' ? '成功' : e.status === 'cancelled' ? '已取消' : '记录'}</span><span className="rec-main"><b>{e.name || names[e.source] || e.source}</b><span>{e.message}</span>{e.code && <small>状态码：{e.code}</small>}</span><time dateTime={e.at}>{stamp(e.at)}</time></li>)}</ol>{!eventRows.length && <EmptyPanel>{eventFilter === 'errors' ? '当前筛选下没有失败记录。' : '当前筛选下没有同步记录。'}</EmptyPanel>}</section>
    <section className="psec" id="sync-imports" tabIndex={-1}><SectionHead tag="IMPORTS" title="导入记录" count={importRows.length}/><div className="record-controls"><label>账户<select aria-label="导入账户筛选" value={importAccount} onChange={(e) => { setImportAccount(e.target.value); setImportPage(0); }}><option value="">全部账户</option>{importAccounts.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label><p className="pnote">撤销后回退到同一账户 / 分区的上一份记录。</p></div><ol className="imp-list">{importRows.slice(currentPage * 20, currentPage * 20 + 20).map((r: any) => <li className="imp" key={r.id}><span className="imp-main"><b>{r.account}</b><small>{names[r.source] || r.source} · {methods[r.method] || r.method} · {r.holding_count} 项</small></span><span className="imp-time">{stamp(r.as_of)}<small>导入于 {stamp(r.fetched_at)}</small></span><span className={'st ' + (r.current ? 'ok' : 'idle')}>{r.current ? '当前采用' : '历史记录'}</span><button className="text-link" aria-label={'撤销导入 ' + r.account + ' ' + r.as_of} onClick={() => setRemoval({target: {snapshot_id: r.id}, title: '撤销这次导入'})}><Icon name="undo"/>撤销</button></li>)}</ol>{!importRows.length && <EmptyPanel>尚无符合筛选的导入记录。</EmptyPanel>}{pages > 1 && <div className="pagination"><button className="btn btn-ghost btn-sm" disabled={currentPage === 0} onClick={() => setImportPage(currentPage - 1)}>上一页</button><span>{currentPage + 1} / {pages}</span><button className="btn btn-ghost btn-sm" disabled={currentPage === pages - 1} onClick={() => setImportPage(currentPage + 1)}>下一页</button></div>}
      {!!imports.connections?.length && <details className="pnl pending-connections"><summary>按连接清理历次导入</summary>{imports.connections.map((g: any) => <div key={JSON.stringify(g.target)} className="carry-row"><span>{g.name}<small>{g.count} 条记录 · {g.accounts.join('、')}</small></span><button className="text-link danger-link" onClick={() => setRemoval({target: g.target, title: '删除连接及导入数据'})}>核对并清理</button></div>)}</details>}
    </section>
    <section className="psec" id="sync-accounts" tabIndex={-1}><SectionHead tag="ACCOUNTS" title="本地账户" count={accounts.length} tools={<button className="btn btn-ghost btn-sm" onClick={() => setPicking(true)}><Icon name="plus"/>配置账户</button>}/>{landing && <p className="pnl-warn">{landing}</p>}
      {groupAccounts(accounts, platforms).map((g) => { const record = catalog.installed.find((a: any) => a.id === g.id), adapter = enabled.find((a: any) => a.id === g.id); return <section className="tgroup" key={g.id}><div className="tg-head"><b>{g.name}</b><span>{g.accounts.length} ACCOUNTS</span></div><div className="legacy-module"><PlatformMigrationHistory platform={platforms.find((p: any) => p.id === g.id)} accounts={accounts} manifest={record?.manifest}/></div><div className="acc-grid">{g.accounts.map((a: any) => <article className={'acc' + (!a.has_imports ? ' is-empty' : '')} key={a.id}><header><span className="acc-plat">{g.name}</span><h3>{a.name}</h3><span className={'st ' + (a.has_imports ? 'ok' : 'idle')}>{a.has_imports ? '已导入' : '未导入'}</span></header><div className="acc-parts">{(a.partition_names?.length ? a.partition_names : a.partitions.map((id: string) => a.partition_labels?.[id] || record?.manifest?.scopes?.[id]?.label || id)).map((label: string, index: number) => <span className="tg tg-blue" key={index}>{label}</span>)}</div><dl><div><dt>连接数</dt><dd>{connections.filter((c: any) => c.account_id === a.id).length}</dd></div><div><dt>最近成功同步</dt><dd>{stamp(a.last_synced_at)}</dd></div></dl><div className="legacy-module"><AccountMigrationHistory account={a} accounts={accounts} connections={connections} manifest={record?.manifest}/></div><footer>{emptyIds.has(a.id) && <button className="text-link danger-link" aria-label={'删除空账户 ' + a.name} onClick={() => setEmptyAccount(a)}><Icon name="trash"/></button>}{adapter && !a.connector_migration_targets?.length ? <button className="btn btn-ghost btn-sm" onClick={() => setConfiguring({adapter: adapter.id, account: a.id})}>配置账户 ›</button> : <small className="gp-sub">{a.connector_migration_targets?.length ? '原分区历史保留，请在迁移记录中的账户配置' : g.id === 'manual' ? '通过手动或 CSV 导入更新' : '安装并启用对应适配包后可配置'}</small>}</footer></article>)}</div></section>; })}
      {platforms.filter((p: any) => p.connector_migration_task_history?.length && !accounts.some((a: any) => a.platform_id === p.id)).map((p: any) => <div className="pnl legacy-module" key={p.id}><h3>{p.name}</h3><PlatformMigrationHistory platform={p} accounts={accounts} manifest={catalog.installed.find((a: any) => a.id === p.id)?.manifest}/></div>)}
      {!accounts.length && <EmptyPanel>尚未配置本地账户。</EmptyPanel>}
    </section>
    <section className="psec" id="sync-cash" tabIndex={-1}><SectionHead tag="CASH" title="场外现金" tools={<button className="btn btn-primary btn-sm" onClick={() => setCashId('')}><Icon name="plus"/>记录余额</button>}/><p className="pnote">仅记录未被券商或交易平台统计的余额，避免重复计入。</p><div className="acc-grid">{cash.accounts.map((a: any) => <article className="acc" key={a.id}><header><span className="acc-plat">OFF-PLATFORM CASH</span><h3>{a.name}</h3></header><div className="cash-bal"><strong>{fmt(a.balance)}</strong><small>{a.currency}</small></div><p className="gp-sub">余额截至 {stamp(a.as_of)}</p><footer><button className="btn btn-ghost btn-sm" onClick={() => setCashId(a.id)}>修改余额 ›</button></footer></article>)}</div>{!cash.accounts.length && <EmptyPanel>还没有场外现金账户。</EmptyPanel>}</section><PageFooter/>
    {picking && <Dialog tag="CONNECT" title="选择平台配置账户" onClose={() => setPicking(false)} actions={[cancelAction('关闭')]}>{enabled.length ? <div className="am-options">{enabled.map((a: any) => <button className="am-opt" key={a.id} onClick={() => { setPicking(false); setConfiguring({adapter: a.id}); }}><b>{a.manifest.name}</b><small>账户 → 范围与授权 → 读取预览 → 确认保存</small></button>)}</div> : <p className="am-sub">还没有可配置的平台。</p>}<button className="text-link" onClick={() => { setPicking(false); go('adapters'); }}>管理平台与适配包 ›</button></Dialog>}
    {configuring && selected && <AccountWizard adapter={selected} initialAccount={configuring.account} initialConnection={configuring.connection} initialStep={configuring.step} api={api} onChange={() => void changed()} onCompleted={(message) => notify(message)} onClose={() => setConfiguring(null)}/ >}
    {schedule && <ScheduleDialog job={schedule} onClose={() => setSchedule(null)} onSaved={() => { setSchedule(null); void changed(); notify('同步计划已保存'); }}/ >}
    {removal && <RemovalDialog {...removal} onClose={() => setRemoval(null)} onSaved={() => { setRemoval(null); void changed(); notify('已按确认范围删除，持仓已刷新'); }}/ >}
    {emptyAccount && <EmptyAccountDialog account={emptyAccount} onClose={() => setEmptyAccount(null)} onSaved={() => { setEmptyAccount(null); void changed(); notify('空账户已删除'); }}/ >}
    {cashId !== null && <CashDialog accountId={cashId || undefined} onClose={() => setCashId(null)} onSaved={() => { setCashId(null); void changed(); notify('场外现金已保存'); }}/ >}
  </>;
}

function EmptyAccountDialog({account, onClose, onSaved}: {account: any; onClose: () => void; onSaved: () => void}) {
  const [plan, setPlan] = useState<any>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false), [attempt, setAttempt] = useState(0);
  useEffect(() => { let live = true; setPlan(null); setError(''); api('/accounts/' + account.id + '/removal').then((p) => { if (live) setPlan(p); }).catch((e) => { if (live) setError(e.message); }); return () => { live = false; }; }, [account.id, attempt]);
  async function remove() { setBusy(true); setError(''); try { await api('/accounts/' + account.id + '/remove', {revision: plan.revision}); onSaved(); } catch (e) { setError((e as Error).message); setPlan(null); } finally { setBusy(false); } }
  return <Dialog tag="DELETE" title={'删除空账户 · ' + account.name} busy={busy} error={error} onClose={onClose} actions={[cancelAction(), {label: '确认删除空账户', kind: 'danger', icon: 'trash', disabled: !plan, onClick: () => void remove()}]}>{plan ? <p className="am-sub">将删除此本地空账户、{plan.connections} 条未完成连接、{plan.credentials} 组专用凭证及 {plan.diagnostic_records} 条未成功的读取记录。其他账户、适配包和共用邮箱登录保留。</p> : !error && <p className="am-sub">正在核对账户与连接…</p>}{error && <button className="text-link" onClick={() => setAttempt((n) => n + 1)}>重新核对</button>}</Dialog>;
}
