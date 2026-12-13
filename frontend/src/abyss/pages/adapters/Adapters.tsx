import {useState} from 'react';
import {AccountWizard} from '../../../AccountWizard';
import {FileDropZone} from '../../../FileDropZone';
import {AdapterPermissionTable} from '../../../Adapters';
import {ConnectorMigration, migrationChoicesAfterChange, migrationReviewPending} from '../../../ConnectorMigration';
import {ConnectorPermissions} from '../../../ConnectorPermissions';
import {PolicyDetails} from '../../../LegacyPolicyArchive';
import {localDataText, usePlatformData} from '../../../PlatformData';
import {platformItems} from '../../../PlatformManager';
import {SoftwareCompatibility} from '../../../SoftwareCompatibility';
import {api} from '../../api';
import {useDashboard} from '../../data';
import {useNav} from '../../shell/nav';
import {useResources} from '../../useResources';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';
import {EmptyPanel, ErrorNotice, Hub, PageFooter, SectionHead} from '../../ui/PageParts';
import {useToast} from '../../ui/Toast';
import {RemovalDialog} from '../sync/RemovalDialog';

export function Adapters() {
  const {page, go} = useNav(), {refresh} = useDashboard(), toast = useToast();
  const {data, error: loadError, reload} = useResources(['/adapters', '/adapters/policies'], page === 'adapters');
  const [catalog, policies] = data || [{installed: [], bundled: [], retained: []}, []];
  const [busy, setBusy] = useState(false), [error, setError] = useState(''), [preview, setPreview] = useState<any>(null), [approved, setApproved] = useState(false), [renew, setRenew] = useState(false), [migrate, setMigrate] = useState(false), [choices, setChoices] = useState<Record<string, string>>({});
  const [releases, setReleases] = useState<Record<string, any[]>>({}), [configuring, setConfiguring] = useState<any>(null);
  const [info, setInfo] = useState<any>(null), [manage, setManage] = useState<string | null>(null), [uninstall, setUninstall] = useState<any>(null), [cleanup, setCleanup] = useState<any>(null), [importing, setImporting] = useState(false);
  const items = platformItems(catalog), current = items.find((p) => p.id === manage);
  const changed = async () => { await Promise.all([reload(), refresh()]); };
  const notify = (title: string) => toast({title, kind: 'ok'});
  async function work(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError('');
    try { await fn(); await changed(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  function showPreview(v: any) { setPreview(v); setApproved(false); setRenew(false); setMigrate(false); setChoices(Object.fromEntries((v.migration?.issues || []).filter((i: any) => i.selected).map((i: any) => [i.id, i.selected]))); }
  const inspectOfficial = (id: string) => work(async () => showPreview(await api('/adapters/official/' + id, {})));
  async function updates(item: any) { await work(async () => { const r = await api('/adapters/' + item.id + '/updates', {}); setReleases((old) => ({...old, [item.id]: r.releases})); notify(r.message || (r.releases.length ? '发现新版，请核对后安装' : '未发现更高版本')); }); }
  async function action(item: any, action: string, digest?: string) { await work(async () => { const r = await api('/adapters/' + item.id + '/action', {action, revision: item.revision, ...(digest ? {digest} : {})}); if (action !== 'disable') { setManage(null); showPreview(r); } else notify('适配包已停用，持仓和历史保留'); }); }
  async function install() { await work(async () => { await api('/adapters/install', {preview_id: preview.preview_id, digest: preview.digest, permissions: preview.permission_hash, renew_trust: renew, migrate_legacy: migrate}); notify(preview.manifest.name + (preview.migration ? ' 已迁移，请重新授权并核对连接' : ' 已安装')); setPreview(null); setReleases({}); }); }
  return <>
    <Hub stats={[
      {code: '01 / ADAPTERS', label: '已安装适配包', value: catalog.installed.length, unit: '个', foot: '按平台管理读取方式与授权范围'},
      {code: '02 / ACTIVE', label: '已启用', value: catalog.installed.filter((a: any) => a.enabled && !a.missing && !a.execution_retired).length, unit: '个', foot: '完成账户核对后才可执行同步', tone: 'gain'},
      {code: '03 / LOCAL', label: '解析位置', value: '本机', foot: '专用凭证在本机加密保存'},
    ]}/>
    <section className="psec" aria-label="平台管理"><SectionHead tag="PLATFORMS" title="平台与适配包" tools={<button className="btn btn-primary btn-sm" disabled={busy} onClick={() => { setError(''); setImporting(true); }}><Icon name="upload"/>导入适配包</button>}/><p className="pnote"><Icon name="shield"/>核对发布者、读取范围与软件兼容性后安装；网络路径在备份与设置中管理。</p>
      <ErrorNotice message={loadError} retry={() => void reload()}/>{!preview && !manage && !importing && !uninstall && <ErrorNotice message={error}/>}
      {!data && !loadError && <EmptyPanel>正在读取已安装平台…</EmptyPanel>}
      <div className="ad-grid">{items.map((p) => {
        const channel = p.update_channel || (p.manifest.update_url ? 'online' : p.official && p.bundled ? 'bundled' : 'manual');
        return <article className={'ad-card' + (!p.enabled ? ' st-off' : '')} key={p.id} data-adapter-id={p.id}><header><span className="ad-origin">{p.official ? '官方适配包' : '第三方适配包'}</span><span className={'st ' + (p.execution_retired || p.policy_error || p.missing ? 'warn' : p.enabled ? 'ok' : 'idle')}>{p.execution_retired ? '需要升级' : !p.installed ? '未安装' : p.policy_error ? '策略需检查' : p.missing ? '缺少文件' : p.enabled ? '已启用' : '已停用'}</span></header><span className="ad-en">{p.id.split('.').slice(-1)[0]}</span><h3>{p.manifest.name}</h3><p className="ad-ver">{p.manifest.version} · {p.manifest.author || 'Folio Contributors'}</p><ul className="ad-methods">{Object.entries(p.manifest.methods || {}).map(([id, method]: any) => <li key={id}>{method.label || methodsLabel(method.kind)}</li>)}</ul><dl><div><dt>本地资料</dt><dd>{p.local_data_error || localDataText(p.local_data)}</dd></div>{p.software_compatibility && <div><dt>软件兼容</dt><dd>{p.software_compatibility.summary}</dd></div>}</dl>
          <div className="ad-links"><button className="text-link" onClick={() => setInfo(p)}>权限与发布信息 ›</button>{p.installed && <button className="text-link" disabled={busy || channel === 'manual' && !p.bundled_upgrade} onClick={() => void updates(p)}>{channel === 'manual' && !p.bundled_upgrade ? '仅文件更新' : channel === 'online' ? '检查更新' : '检查随附版本'}</button>}</div>
          {(releases[p.id] || []).map((r) => <div className="ad-update" key={r.digest}><b>发现新版 {r.version}</b><button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void work(async () => showPreview(await (r.source === 'bundled' ? api('/adapters/official/' + r.id, {}) : api('/adapters/inspect-url', {url: r.url, expected_digest: r.digest}))))}>核对并安装</button></div>)}
          <footer><button className="text-link" onClick={() => setManage(p.id)}>管理 ›</button>{p.execution_retired ? p.bundled_upgrade && <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void inspectOfficial(p.id)}>查看新版</button> : p.installed ? <button className="btn btn-primary btn-sm" disabled={busy || !p.enabled || p.missing || !!p.policy_error} onClick={() => setConfiguring(p)}>配置账户</button> : p.bundled ? <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void inspectOfficial(p.id)}>查看并安装</button> : <small>可导入适配包重新安装</small>}</footer>
        </article>;
      })}<button className="ad-card ad-add" disabled={busy} onClick={() => setImporting(true)}><Icon name="plus" size={40}/><b>导入适配包</b><small>本地 .folio-adapter 文件<br/>或开发者的 HTTPS 地址</small></button></div>
    </section>
    {!!policies.length && <section className="psec"><SectionHead tag="ARCHIVE" title="历史接口策略"/><div className="pnl legacy-module">{policies.map((p: any, i: number) => <details key={p.digest || i}><summary>{p.name || p.id || '策略记录'} · {p.version}</summary><PolicyDetails record={p}/></details>)}</div></section>}
    <div className="pnl note-pnl"><Icon name="shield"/><div><b>每次变更都保留核对步骤</b><p>安装、启用、版本回退和更新会先展示发布信息与数据访问范围。平台账户与同步任务在“账户与同步”管理。</p><button className="text-link" onClick={() => go('sync')}>查看账户与同步 ›</button></div></div><PageFooter/>
    {importing && <AdapterImportDialog onClose={() => setImporting(false)} onReady={(v) => { setImporting(false); showPreview(v); }}/ >}
    {info && <Dialog tag="PERMISSIONS" title={'权限与发布信息 · ' + info.manifest.name} wide onClose={() => setInfo(null)} actions={[cancelAction('关闭')]}><div className="legacy-module"><SoftwareCompatibility value={info.software_compatibility}/><dl className="am-kv"><div><dt>版本与许可证</dt><dd>{info.manifest.version} · {info.manifest.license}</dd></div><div><dt>发布者</dt><dd>{info.manifest.author}</dd></div></dl><p>{info.manifest.changes || info.manifest.description}</p>{info.publisher && <p className="fingerprint">发布者指纹：{info.publisher}</p>}{info.manifest.source_url && <p className="fingerprint">源码：{info.manifest.source_url}</p>}{info.manifest.protocol_version === 3 && <ConnectorPermissions manifest={info.manifest}/>}<AdapterPermissionTable permissions={info.access || info.permissions || []}/></div></Dialog>}
    {current && <Dialog tag="MANAGE" title={'管理 · ' + current.manifest.name} busy={busy} error={error} onClose={() => { setManage(null); setError(''); }} actions={[cancelAction('关闭')]}><p className="am-sub">{current.manifest.version} · {current.enabled ? '已启用' : '未启用'}</p><p className="am-sub">{current.local_data_error || localDataText(current.local_data)}</p><div className="manage-actions">
      {current.installed && <>{!current.missing && <a className="btn btn-ghost btn-sm" href={'/api/adapters/' + current.id + '/export'} download><Icon name="download"/>导出适配包</a>}{current.enabled ? <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => void action(current, 'disable')}>停用</button> : !current.execution_retired && !current.missing && <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void action(current, 'enable')}>重新启用</button>}<button className="btn btn-danger btn-sm" disabled={busy} onClick={() => { setManage(null); setUninstall(current); }}>卸载</button>{!current.execution_retired && current.versions?.length > 1 && !current.missing && <label className="fld"><span>回退到已安装版本</span><select value="" disabled={busy} onChange={(e) => void action(current, 'rollback', e.target.value)}><option value="">选择版本后核对</option>{current.versions.filter((v: any) => v.digest !== current.active).map((v: any) => <option key={v.digest} value={v.digest}>{v.version}</option>)}</select></label>}</>}
      <button className="text-link danger-link" disabled={busy} onClick={() => { setManage(null); setCleanup(current); }}>核对并清除本平台本地数据…</button>
    </div></Dialog>}
    {uninstall && <UninstallDialog item={uninstall} busy={busy} error={error} onClose={() => { setUninstall(null); setError(''); }} onClear={() => { setCleanup(uninstall); setUninstall(null); }} onRemove={() => void work(async () => { await api('/adapters/' + uninstall.id + '/action', {action: 'uninstall', revision: uninstall.revision}); setUninstall(null); notify('适配包已卸载，本地资料保留'); })}/ >}
    {cleanup && <RemovalDialog target={{adapter_id: cleanup.id}} title={'清除本地数据 · ' + cleanup.manifest.name} onClose={() => setCleanup(null)} onSaved={() => { setCleanup(null); void changed(); notify('平台本地数据已清除，适配包保留'); }}/ >}
    {preview && <Dialog tag="INSTALL" title={'确认安装 · ' + preview.manifest.name} wide busy={busy} error={error} onClose={() => { setPreview(null); setError(''); }} actions={[cancelAction(), {label: '确认安装此版本', kind: 'primary', icon: 'check', disabled: !approved || preview.trust_changed && !renew || !!preview.migration && !migrate || migrationReviewPending(preview.migration, choices), note: '请核对访问范围与迁移内容并勾选确认', onClick: () => void install()}]}><div className="legacy-module">
      <p>{preview.previous_version && `${preview.previous_version} → `}{preview.manifest.version} · {preview.manifest.author}</p><p>{preview.manifest.changes || preview.manifest.description}</p><p className="fingerprint">发布者指纹：{preview.publisher}</p><p className="help">签名验证来源连续性，不代表第三方内容已通过官方审核。</p>{preview.trust_changed && <p className="notice warning">发布者或更新来源发生变化，旧授权与专用凭证将解除，需要重新核对连接。</p>}<SoftwareCompatibility value={preview.software_compatibility}/><AdapterPermissionTable permissions={preview.permissions || []}/>{preview.manifest.protocol_version === 3 && <ConnectorPermissions manifest={preview.manifest}/>}
      <ConnectorMigration value={preview.migration} accepted={migrate} onAccept={setMigrate} choices={choices} onChoice={(key, value) => { setChoices((old) => migrationChoicesAfterChange(preview.migration, old, key, value)); setMigrate(false); setApproved(false); }} onReview={() => work(async () => showPreview(await api('/adapters/migration/resolve', {preview_id: preview.preview_id, choices: Object.fromEntries(Object.entries(choices).filter(([, v]) => v))})))} busy={busy}/>
      {!!preview.previous_permissions?.length && <details><summary>对照旧版本权限</summary>{preview.previous_permissions.map((p: any) => <p key={p.data}>{p.data}：{p.purpose}</p>)}</details>}
      {preview.manifest.api_policy && <p>核验接口策略：{preview.manifest.api_policy} · 操作：{preview.manifest.operations.join('、')}</p>}{preview.policy && <PolicyDetails record={preview.policy}/ >}{preview.previous_policy && preview.previous_policy.digest !== preview.policy?.digest && <details><summary>对照原接口策略</summary><PolicyDetails record={preview.previous_policy}/><p>策略发生变化，已有连接将停用并要求重新核对。</p></details>}{preview.destinations && !preview.policy && <details><summary>服务地址及核验依据</summary><p>{preview.destinations.origin}</p><p>{preview.destinations.read_only_basis}</p><pre>{JSON.stringify({auth: preview.destinations.auth, operations: preview.destinations.operations, endpoints: preview.destinations.endpoints}, null, 2)}</pre></details>}
    </div>{preview.trust_changed && <label className="am-confirm"><input type="checkbox" checked={renew} disabled={busy} onChange={(e) => setRenew(e.target.checked)}/><i/><span>我已核对新发布者与更新地址，同意解除旧授权并重新建立信任</span></label>}<label className="am-confirm"><input type="checkbox" checked={approved} disabled={busy} onChange={(e) => setApproved(e.target.checked)}/><i/><span>我已核对发布者和本次数据访问范围</span></label></Dialog>}
    {configuring && <AccountWizard adapter={configuring} api={api} onChange={() => void changed()} onCompleted={(message) => toast({title: message, kind: 'ok'})} onClose={() => setConfiguring(null)}/ >}
  </>;
}

function methodsLabel(kind: string) { return ({api: 'API', mail: '邮件', desktop: '桌面', web: '网页', file: '文件'} as Record<string, string>)[kind] || kind; }

function AdapterImportDialog({onClose, onReady}: {onClose: () => void; onReady: (value: any) => void}) {
  const [url, setUrl] = useState(''), [file, setFile] = useState<File | null>(null), [mode, setMode] = useState<'file' | 'url'>('file'), [busy, setBusy] = useState(false), [error, setError] = useState('');
  let validUrl = false;
  try { const parsed = new URL(url); validUrl = parsed.protocol === 'https:' && !parsed.username && !parsed.password; } catch { /* input is incomplete */ }
  async function inspect() {
    setBusy(true); setError('');
    try { if (mode === 'file') { const body = new FormData(); body.append('file', file!); onReady(await api('/adapters/inspect', body)); } else onReady(await api('/adapters/inspect-url', {url: url.trim()})); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <Dialog tag="IMPORT" title="导入适配包" busy={busy} error={error} onClose={onClose} actions={[cancelAction(), {label: '检查适配包', kind: 'primary', icon: 'shield', disabled: mode === 'file' ? !file : !validUrl, onClick: () => void inspect()}]}><div className="seg"><button aria-pressed={mode === 'file'} disabled={busy} onClick={() => setMode('file')}>本地文件</button><button aria-pressed={mode === 'url'} disabled={busy} onClick={() => setMode('url')}>HTTPS 地址</button></div>{mode === 'file' ? <FileDropZone label="适配包文件" accept=".folio-adapter" file={file} disabled={busy} onChange={selected => { setFile(selected); setError(''); }} nextAction="检查适配包"/> : <label className="fld"><span>HTTPS 适配包地址</span><span className="inp"><input type="url" value={url} disabled={busy} onChange={(e) => setUrl(e.target.value)} placeholder="https://…/package.folio-adapter"/></span></label>}<p className="am-sub">先检查签名、兼容性与数据访问范围；核对下一步的信息后再安装。</p></Dialog>;
}

function UninstallDialog({item, busy, error, onClose, onClear, onRemove}: {item: any; busy: boolean; error: string; onClose: () => void; onClear: () => void; onRemove: () => void}) {
  const {data, loadError, retry} = usePlatformData(item, api);
  return <Dialog tag="UNINSTALL" title={'卸载 · ' + item.manifest.name} busy={busy} error={error || loadError} onClose={onClose} actions={[cancelAction(), {label: data?.has_data ? '保留数据并卸载' : '确认卸载', kind: 'danger', icon: 'trash', disabled: !data, onClick: onRemove}]}><p className="am-sub">卸载将移除适配包文件、停止相关同步并清除专用凭证。账户、持仓与历史保留，可在平台卡片继续管理。</p><p className="am-sub">{data ? localDataText(data) : '正在核对本地数据…'}</p>{loadError && <button className="text-link" disabled={busy} onClick={retry}>重新核对</button>}{data?.has_data && <button className="text-link danger-link" disabled={busy} onClick={onClear}>先核对并清除本地数据…</button>}</Dialog>;
}
