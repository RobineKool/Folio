import {archivedBackupLabels} from '../../../legacySources.ts';
import {useState} from 'react';
import {FileDropZone} from '../../../FileDropZone';
import {api, download} from '../../api';
import {useDashboard} from '../../data';
import {stamp} from '../../format';
import {Icon} from '../../ui/Icon';
import {ErrorNotice} from '../../ui/PageParts';

const LABELS: Record<string, string> = {snapshot: '持仓记录', override: '手动成本与分类', override_history: '手动设置历史', observation: '净资产历史', baseline: '历史基线', config: '同步设置', settings: '界面与行情设置', cash_account: '场外现金账户', tag_catalog: '分类与标签', platform: '平台', account: '账户', adapter: '旧版适配包', adapter_connection: '旧版连接', adapter_document: '导入文档索引', adapter_event: '读取记录', mail_state: '邮箱读取进度', graph_mail_state: '微软邮箱读取进度', import_gap: '导入缺口', import_run: '导入历史', quote_approval: '行情授权', api_policy: '接口策略', policy_revoked: '撤销的策略', asset_exclusion: '已移除资产', pnl_override: '手动盈亏', pnl_override_history: '手动盈亏历史', connector_package: '适配包', connector_connection: '同步连接', connector_baseline: '持仓基线', connector_baseline_history: '持仓基线历史', cost_statement: '结单成本', ...archivedBackupLabels, cost_basis_history: '成本基线历史', cost_report: '成本报告', cost_report_history: '成本报告历史', connector_cost_basis: '合并成本基线', connector_cost_basis_history: '合并成本基线历史', connector_cost_report: '合并成本报告', connector_cost_report_history: '合并成本报告历史'};

export function BackupPanels() {
  const {refresh} = useDashboard();
  const [password, setPassword] = useState(''), [repeat, setRepeat] = useState(''), [exportBusy, setExportBusy] = useState(false), [exportError, setExportError] = useState(''), [exported, setExported] = useState(false);
  const [file, setFile] = useState<File | null>(null), [restorePassword, setRestorePassword] = useState(''), [step, setStep] = useState(0), [preview, setPreview] = useState<any>(null), [result, setResult] = useState<any>(null), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const enough = [...password].length >= 12, match = enough && password === repeat;
  async function backup() {
    if (!match || exportBusy) return;
    setExportBusy(true); setExportError(''); setExported(false);
    try {
      const blob = await download('/backup/export', {password});
      const url = URL.createObjectURL(blob), link = document.createElement('a');
      link.href = url; link.download = `持仓簿备份_${new Date().toLocaleDateString('sv-SE')}.folio`; link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setPassword(''); setRepeat(''); setExported(true);
    } catch (e) { setExportError((e as Error).message); } finally { setExportBusy(false); }
  }
  function select(selected: File | null) {
    if (busy) return;
    setError(''); setFile(selected); setPreview(null); setResult(null); setRestorePassword('');
    if (selected) setStep(1);
  }
  async function read() {
    if (!file || !restorePassword || busy) return;
    setBusy(true); setError('');
    try { const body = new FormData(); body.append('file', file); body.append('password', restorePassword); setPreview(await api('/backup/preview', body)); setStep(2); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function restore() {
    if (!file || !preview || busy) return;
    setBusy(true); setError('');
    try { const body = new FormData(); body.append('file', file); body.append('password', restorePassword); setResult(await api('/backup/restore', body)); setRestorePassword(''); setFile(null); setPreview(null); setStep(3); void refresh(); }
    catch (e) { setError((e as Error).message); setPreview(null); setStep(1); } finally { setBusy(false); }
  }
  return <div className="bk-grid">
    <article className="pnl bk"><h3 className="pnl-title"><span>EXPORT</span>导出加密备份</h3><p className="pnl-desc">包含持仓、成本、标签与本地设置，可迁移到其他 Windows 用户。API 密钥、邮箱授权、微软令牌与 PDF 密码不包含在内。</p>
      <label className="fld"><span>设置备份密码</span><span className="inp"><input type="password" autoComplete="new-password" value={password} disabled={exportBusy} onChange={(e) => { setPassword(e.target.value); setExported(false); }}/></span></label><label className="fld"><span>再次输入密码</span><span className="inp"><input type="password" autoComplete="new-password" value={repeat} disabled={exportBusy} onChange={(e) => setRepeat(e.target.value)}/></span></label>
      <ul className="checks"><li className={enough ? 'ok' : ''}>至少 12 个字符</li><li className={match ? 'ok' : ''}>两次输入一致</li></ul><p className="pnl-warn"><Icon name="lock"/>请妥善保管密码，恢复时需要输入，无法代为找回。</p><ErrorNotice message={exportError}/>
      {exported && <div className="bk-done" role="status"><Icon name="check"/><span><b>加密备份已生成</b><small>请在浏览器下载中确认文件，并安全保管密码。</small></span></div>}
      <div className="pnl-actions"><button className="btn btn-primary" disabled={!match || exportBusy} onClick={() => void backup()}><Icon name={exportBusy ? 'loader' : 'download'}/>{exportBusy ? '正在加密…' : '导出备份'}</button></div>
    </article>
    <article className="pnl bk" aria-label="从备份恢复"><h3 className="pnl-title"><span>RESTORE</span>从备份恢复</h3><p className="pnl-desc">合并恢复会保留本机已有记录，只导入尚不存在的内容。预览不会写入数据。</p><ol className="stepper" aria-label="恢复步骤">{['文件', '密码', '核对', '完成'].map((label, i) => <li key={label} className={i === step ? 'is-on' : i < step ? 'is-done' : ''} aria-current={i === step ? 'step' : undefined}>{label}</li>)}</ol>
      <div className="rs-body is-swap" key={step}>
        {step === 0 && <FileDropZone label="恢复文件" accept=".folio" maxBytes={12 * 1024 * 1024} file={file} disabled={busy} onChange={select} nextAction="核对内容"/>}
        {step === 1 && <><div className="file-line"><Icon name="file"/><span><b>{file?.name}</b><small role="status">文件已接收 · {file && (file.size / 1024).toFixed(1)} KB</small></span><button className="text-link" disabled={busy} onClick={() => { setStep(0); setFile(null); setRestorePassword(''); setError(''); }}>重选</button></div><label className="fld"><span>原备份密码</span><span className="inp"><input type="password" autoComplete="off" value={restorePassword} disabled={busy} onChange={(e) => setRestorePassword(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void read(); }}/></span></label><div className="pnl-actions"><button className="btn btn-primary" disabled={!restorePassword || busy} onClick={() => void read()}><Icon name="shield"/>{busy ? '解密核对中…' : '核对内容'}</button></div></>}
        {step === 2 && preview && <><p className="rs-meta">备份最新持仓 <b>{stamp(preview.latest_as_of)}</b></p><div className="data-table"><table className="rs-table"><thead><tr><th>内容</th><th>将新增</th><th>已有保留</th></tr></thead><tbody>{Object.entries(preview.kinds).map(([kind, counts]: any) => <tr key={kind}><td>{LABELS[kind] || kind}</td><td className={counts.add ? 'add' : 'none'}>{counts.add}</td><td>{counts.keep}</td></tr>)}</tbody><tfoot><tr><td>合计</td><td>{preview.add}</td><td>{preview.keep}</td></tr></tfoot></table></div><p className="pnl-warn"><Icon name="info"/>恢复新增的同步计划保持关闭；凭证需要重新配置并核对。确认结果以实际合并报告为准。</p><div className="pnl-actions"><button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => { setPreview(null); setStep(1); }}>返回</button><button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void restore()}>{busy ? '合并恢复中…' : '确认合并恢复'}</button></div></>}
        {step === 3 && result && <><div className="rs-done" role="status"><span className="rs-big">{result.restored}</span><span><b>条记录已恢复</b><small>跳过 {result.skipped} 条已有记录</small></span></div><div className="bk-done"><Icon name="check"/><span><b>合并恢复完成</b><small>原有资料保留。新增同步计划已关闭，请重新配置凭证并核对连接；原先已有计划保持原设置。</small></span></div><div className="pnl-actions"><button className="btn btn-ghost btn-sm" onClick={() => { setStep(0); setResult(null); setError(''); }}>恢复另一份备份</button></div></>}
        <ErrorNotice message={error}/>
      </div>
    </article>
  </div>;
}
