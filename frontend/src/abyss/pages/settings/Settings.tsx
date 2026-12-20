import {useEffect, useState} from 'react';
import {SoftwareUpdate} from '../../../SoftwareUpdate';
import {BinanceNetwork} from '../../../BinanceNetwork';
import {Modal} from '../../../Modal';
import {switchUi} from '../../../uiPreference';
import {api} from '../../api';
import {useDashboard} from '../../data';
import {useMotion} from '../../motion';
import {useNav} from '../../shell/nav';
import {useResources} from '../../useResources';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';
import {ErrorNotice, Hub, PageFooter, SectionHead} from '../../ui/PageParts';
import {useToast} from '../../ui/Toast';
import {MarketSettingsDialog} from '../sync/MarketCard';
import {BackupPanels} from './BackupPanels';
import {InterfaceWaveSettings} from './InterfaceWaveSettings';
import {MailboxDialog} from './MailboxDialog';

const FAQ = [
  ['首次使用，按什么顺序配置？', '先在“平台与适配包”安装对应平台，再在“账户与同步”配置账户。依次核对账户、读取方式与范围、凭证、首次完整持仓；确认保存后再开启自动计划。手动与 CSV 导入无需安装适配包。'],
  ['同步成功后，持仓日期为什么没有变化？', '同步成功代表本次检查完成。未收到新结单或资产证明时，持仓日期不会前进。更新行情只更新价格；发生交易、申购或赎回后，请同步或导入新的持仓记录。'],
  ['自动成本和手动成本如何配合？', '手动成本和手动盈亏会跨同步保留，数量变化时提示核对。结单成本需要完整证据与连续记录，合并成本需要核对范围。来源没有提供的数量、净值或成本保持未知，同步成功不等于成本已确认。'],
  ['关闭浏览器后还会自动同步吗？', '本机后台运行时会继续按计划同步；关机、休眠或退出后台时暂停。恢复运行后是否补跑一次，由每项任务的“错过的计划补跑一次”设置决定。桌面来源仅支持手动读取，需要目标应用在前台。'],
  ['如何转发投资资料邮件？', '在主邮箱按发件人与主题设置过滤规则，转发到独立的投资邮箱，并保留原信。确认转发后的 PDF 完整，用实际收到的 From 地址填写筛选。理财通仍需在微信端申请新的资产证明。共用邮箱授权在连接设置中保存，附件密码与规则在账户向导中配置。'],
  ['误导入或删除后如何恢复？', '在“账户与同步 → 导入记录”撤销某次导入，核对删除后的持仓来源。移除资产可以在提示条撤销，或在资产总览的垃圾桶中重新纳入。永久清理导入记录后，需要重新导入或从加密备份恢复。'],
  ['备份包含密钥和自动计划吗？', '备份包含本地持仓、成本、标签及配置，API 密钥、邮箱授权、微软令牌和 PDF 密码不包含在内。恢复会合并新增记录，已有记录保留；新增同步计划保持关闭，连接需要重新授权与首次核对。'],
];

export function Settings() {
  const {state, refresh} = useDashboard(), {page, intent, done} = useNav(), motion = useMotion(), toast = useToast();
  const {data, error, reload} = useResources(['/connections'], page === 'settings'), connection = data?.[0];
  const [open, setOpen] = useState<'mail' | 'network' | 'market' | 'classic' | null>(null), [startupBusy, setStartupBusy] = useState(false);
  const changed = () => { void reload(); void refresh(); };
  const notify = (title: string) => toast({title, kind: 'ok'});
  useEffect(() => {
    if (page !== 'settings' || intent?.kind !== 'section') return;
    const id = intent.id; done();
    requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({behavior: motion.moving ? 'smooth' : 'instant'}));
  }, [page, intent, done, motion.moving]);
  async function autostart() {
    if (!connection || startupBusy) return;
    setStartupBusy(true);
    try { await api('/settings/autostart', {enabled: !connection.autostart}); await reload(); notify('Windows 登录启动设置已更新'); }
    catch (e) { toast({title: '启动设置未保存', text: (e as Error).message, kind: 'error'}); } finally { setStartupBusy(false); }
  }
  const mailSaved = connection?.mail_connection?.mail_provider === 'microsoft' ? connection.microsoft?.connected : connection?.credentials?.mail?.auth_code;
  return <>
    <Hub stats={[
      {code: '01 / LOCAL & PRIVATE', label: '资料保存位置', value: '本机', foot: '持仓与专用凭证由本机管理'},
      {code: '02 / BACKUP', label: '备份方式', value: '加密', foot: '使用你设置的密码保护备份文件'},
      {code: '03 / INTERFACE', label: '当前界面', value: '新界面', foot: '随时切换经典界面'},
    ]}/>
    <section className="psec" id="settings-backup"><SectionHead tag="BACKUP" title="备份与恢复"/><BackupPanels/></section>
    <section className="psec" id="settings-interface"><SectionHead tag="INTERFACE" title="界面"/><div className="pnl set-pnl"><div className="set-row"><span className="set-label"><b>界面风格</b><small>切换只改变界面，继续使用同一份持仓与设置。</small></span><div className="ui-opts"><button className="ui-opt is-on" aria-pressed="true"><span className="mini mini-reload" aria-hidden="true"><i/><i/><i/><i/></span><b>新界面</b><small>当前使用</small></button><button className="ui-opt" aria-pressed="false" onClick={() => setOpen('classic')}><span className="mini mini-classic" aria-hidden="true"><i/><i/><i/><i/></span><b>经典界面</b><small>切换并记住选择</small></button></div></div><div className="set-row"><span className="set-label"><b>动态视觉</b><small>{motion.reduced ? '系统已开启减少动画，此处跟随系统保持静止。' : '深海背景、数字与转场动画。偏好与经典界面共用。'}</small></span><button className="tgl" role="switch" aria-label="设置动态视觉" aria-checked={motion.moving} onClick={motion.toggle}><i/>{motion.moving ? '已开启' : '已关闭'}</button></div>
      <div className="set-row">
        <span className="set-label"><b>动效模式</b><small aria-live="polite">
          {!motion.moving ? '动态视觉已暂停，恢复后使用所选模式。' :
            motion.preference === 'auto' ? `已按设备配置自动选择${motion.light ? '精简' : '完整'}动效。` : ''}
          精简模式下海面和水晶保持静止，金额直接显示，保留按钮反馈和页面转场。
        </small></span>
        <div className="seg" role="group" aria-label="动效模式">
          {([['auto', '自动'], ['full', '完整'], ['light', '精简']] as const).map(([id, label]) =>
            <button type="button" key={id} aria-pressed={motion.preference === id} onClick={() => motion.choose(id)}>{label}</button>)}
        </div>
      </div>
      <InterfaceWaveSettings visible={page === 'settings'}/></div></section>
    <section className="psec" id="settings-connections"><SectionHead tag="CONNECTIONS" title="连接设置"/><ErrorNotice message={error} retry={() => void reload()}/><div className="conn-grid">
      <article className="pnl conn"><h3><Icon name="file"/>投资资料邮箱</h3><p>邮件连接共用收件邮箱和登录授权；附件密码、筛选规则与计划在各账户向导管理。</p><dl className="kv"><div><dt>收件邮箱</dt><dd>{connection?.mail_connection?.username || '尚未设置'}</dd></div><div><dt>登录授权</dt><dd className={mailSaved ? 'ok' : ''}>{connection ? mailSaved ? '授权已保存' : '待配置' : '读取中…'}</dd></div></dl><button className="btn btn-ghost btn-sm" disabled={!connection} onClick={() => setOpen('mail')}>管理共用邮箱 ›</button></article>
      <article className="pnl conn"><h3><Icon name="layers"/>网络与代理</h3><p>API 适配包与免费行情共用网络路径；邮箱使用自身连接设置。</p><dl className="kv"><div><dt>当前路径</dt><dd>{connection?.binance_network?.error || connection?.binance_network?.route || '读取中…'}</dd></div></dl><button className="btn btn-ghost btn-sm" disabled={!connection} onClick={() => setOpen('network')}>设置网络 ›</button></article>
      <article className="pnl conn"><h3><Icon name="clock"/>后台自动运行</h3><p>登录 Windows 后启动持仓簿后台。关机与休眠时暂停；是否补跑由各任务计划决定。</p><dl className="kv"><div><dt>登录启动</dt><dd>{connection ? connection.autostart ? '已开启' : '已关闭' : '读取中…'}</dd></div></dl><button className="tgl" role="switch" aria-label="登录 Windows 时后台启动" aria-checked={!!connection?.autostart} disabled={!connection || startupBusy} onClick={() => void autostart()}><i/>{startupBusy ? '保存中…' : '后台启动'}</button></article>
    </div></section>
    <section className="psec" id="settings-market"><SectionHead tag="MARKET & RISK" title="行情与风险"/><div className="pnl set-pnl"><div className="set-row"><span className="set-label"><b>行情来源与更新计划</b><small>仅查询已授权标的的代码，价格与持仓日期分别显示。数据源中断时保留旧值。</small></span><button className="btn btn-ghost btn-sm" disabled={!state.market?.settings} onClick={() => setOpen('market')}>管理设置 ›</button></div><div className="set-row"><span className="set-label"><b>参考估值</b><small>是否将参考估值纳入当前统计。</small></span><span className="st ready">{state.market?.settings?.include_estimates ? '包含参考估值' : '不含参考估值'}</span></div><div className="set-row"><span className="set-label"><b>波动分界</b><small>至少 60 个有效日收益后计算；默认风险同时考虑产品类型。</small></span><span className="kv-inline"><b>{state.market?.settings?.low_volatility}% / {state.market?.settings?.high_volatility}%</b><small>年化波动</small></span></div></div></section>
    <section className="psec" id="settings-updates"><SectionHead tag="UPDATES" title="软件更新"/><SoftwareUpdate api={api}/></section>
    <section className="psec" id="settings-guide"><SectionHead tag="GUIDE" title="使用指南"/><div className="faq">{FAQ.map(([q, a], i) => <details className="faq-item" key={q}><summary><span className="faq-n">{String(i + 1).padStart(2, '0')}</span><b>{q}</b></summary><p>{a}</p></details>)}</div></section><PageFooter/>
    {open === 'classic' && <Dialog tag="INTERFACE" title="切换到经典界面" onClose={() => setOpen(null)} actions={[cancelAction(), {label: '切换经典界面', kind: 'primary', icon: 'check', onClick: () => switchUi('classic')}]}><p className="am-sub">页面会重新加载，继续使用当前持仓与设置。可以从经典界面右上角再次试用新界面。</p></Dialog>}
    {open === 'market' && <MarketSettingsDialog onClose={() => setOpen(null)} onSaved={() => { setOpen(null); changed(); notify('行情与风险设置已保存'); }}/ >}
    {open === 'mail' && connection && <MailboxDialog data={connection} api={api} onChange={changed} notify={notify} onClose={() => setOpen(null)}/ >}
    {open === 'network' && <Modal title="网络与代理" onClose={() => setOpen(null)} className="connection-modal"><div className="modal-body"><BinanceNetwork status={connection?.binance_network} api={api} onChange={changed}/></div><div className="modal-actions"><button className="secondary" onClick={() => setOpen(null)}>关闭</button></div></Modal>}
  </>;
}
