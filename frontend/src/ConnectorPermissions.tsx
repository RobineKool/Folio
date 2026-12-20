import {BrowserPermissions} from './BrowserPermissions';
import {InstrumentPermissions} from './InstrumentPermissions';
import {AccrualPermissions} from './AccrualPermissions';
import {PositionPermissions} from './PositionPermissions';
import {ActivityPermissions} from './ActivityPermissions';

export function ConnectorPermissions({manifest,method,config,scopes}:{manifest:any;method?:string;config?:Record<string,any>;scopes?:string[]}){
 const selected=method?manifest.methods[method]:null,proof=selected?.proof;
 const allowed=proof?.kind==='http_portfolio'&&scopes?new Set([proof.identity_operation,...scopes.flatMap(s=>proof.scopes[s].evidence),...scopes.flatMap(s=>{const q=proof.scopes[s].quote||proof.scopes[s].positions?.quote;return q?[q.operation]:[]}),...selected.operations.filter((id:string)=>manifest.operations[id].capability==='portfolio.baseline.read'&&scopes.includes(manifest.operations[id].spec.scope))]):null;
 const ids:string[]=(selected?selected.operations:Object.keys(manifest.operations)).filter((id:string)=>!allowed||allowed.has(id)||manifest.operations[id].capability.startsWith('checkpoint.'));
 const desktop=ids.filter(id=>manifest.operations[id].capability.startsWith('desktop.'));
 const targets=[...new Set(desktop.map(id=>JSON.stringify(manifest.operations[id].spec.target)))];
 const browsers=Object.entries(manifest.methods).filter(([id,definition]:[string,any])=>(!method||id===method)&&definition.browser);
 const checks=(scopes||selected?.scopes||[]).filter((scope:string)=>selected?.absence_checks?.[scope]?.length);
 return <div className="connector-permissions">
 {checks.map((scope:string)=><section className="notice" key={'check-'+scope}><div>
   <strong>{manifest.scopes[scope].label} · 额外核验</strong>
   <p>{manifest.scopes[scope].description}</p>
   <p>Folio 会在本机核验额外持仓是否为零，核验失败会停止同步。适配包不会收到这些持仓的代码或数量。</p>
   <details><summary>查看核验请求</summary>{selected.absence_checks[scope].map((id:string)=><p key={id}>{manifest.operations[id].purpose}</p>)}</details>
 </div></section>)}
 {ids.filter(id=>!desktop.includes(id)&&!manifest.operations[id].capability.startsWith('browser.')).map(id=>{const op=manifest.operations[id],s=op.spec,keyNames=op.capability==='http.request'&&[...Object.values(s.fields||{}),...Object.values(s.rows||{}).flatMap((row:any)=>Object.values(row.fields||{}))].some((field:any)=>field.kind==='keys');return <section className="notice" key={id}><div><strong>{op.purpose}</strong>
  {op.capability==='file.read_text'&&<p>读取{op.parameters?.handle?'本次获准查询的附件':'本次选择的文件'} · {s.format.toUpperCase()} · 上限 {Math.round((s.max_bytes||12582912)/1024)} KB</p>}
  {op.capability==='mail.attachments'&&<p>只读收件箱 · 发件人：{s.sender_field&&config?config[s.sender_field]??s.sender:s.sender}<br/>主题包含：{s.subject_field&&config?config[s.subject_field]??s.subject:s.subject} · 附件：{s.suffix}<br/>最近 {s.days||45} 天，最多 {s.max_messages||50} 封匹配邮件 / {s.max_attachments||10} 个附件。IMAP 在本机检查最多 200 封近期邮件的发件人、主题与日期；仅从符合条件的邮件提取附件。{(s.sender_field||s.subject_field)&&<><br/>支持由你在连接信息中指定筛选条件；适配包不能自行扩大查询范围。</>}</p>}
  {op.capability==='http.request'&&<><p>{s.method||'GET'} {s.origin}{s.path}<br/>认证：{s.auth?.kind||'none'} · 响应上限 {Math.round((s.max_bytes||2097152)/1024)} KB</p><p>仅发送清单声明的固定参数和已授权字段；凭证由本机加密保存并注入上述目标，适配包不能读取密钥或签名。不跟随重定向；请求仍可能由服务商记录，接口用途由发布者声明。</p>{keyNames&&<p>还会读取响应中的字段名称列表，用于检查接口结构；列表不包含对应字段的值。</p>}{s.auth?.external_clock&&<p>还会通过 GET {s.origin}{s.auth.external_clock.path} 校准服务时间，此请求不携带 API 凭证。仅当声明的签名时间错误匹配时，整次核对最多重新校准并重试一次；所有请求仍受原有上限约束。</p>}</>}
  {op.capability==='portfolio.baseline.read'&&<p>读取你在此账户与连接中确认的完整持仓基线，包含截止时间、代码、数量和已知剩余成本。适配包不能创建或替你确认基线；这份本地基线不是服务商资产证明。</p>}
  {op.capability.startsWith('checkpoint.')&&<p>保存本连接的加密游标：{s.slot} · 最长 {Math.round((s.ttl_seconds||86400)/3600)} 小时。不能读取其他账户，不进入便携备份，也不能代替本次持仓获取证据。</p>}
  {!['file.read_text','mail.attachments','http.request','portfolio.baseline.read'].includes(op.capability)&&!op.capability.startsWith('checkpoint.')&&<p>{op.capability}</p>}
 </div></section>})}
 {browsers.map(([id,definition]:[string,any])=><BrowserPermissions key={id} definition={definition} operations={definition.operations.map((name:string)=>manifest.operations[name])}/>)}
 <InstrumentPermissions manifest={manifest} method={method} scopes={scopes}/>
 <AccrualPermissions manifest={manifest} method={method} scopes={scopes}/>
 <PositionPermissions manifest={manifest} method={method} scopes={scopes}/>
 <ActivityPermissions manifest={manifest} method={method} scopes={scopes}/>
 {(scopes||(selected?selected.scopes:Object.keys(manifest.scopes))).flatMap((scope:string)=>(manifest.scopes[scope].representations||[]).map((r:any)=><section className="notice" key={`${scope}:${r.market}:${r.symbol}`}><div><strong>凭证对账：{r.symbol} → {r.target_symbol}</strong><p>{manifest.scopes[scope].label}的原始份额保留；与{manifest.scopes[r.target_scope].label}的{r.label}匹配时，凭证不重复计入估值或盈亏。{r.group?'核对指定分项余额。':'核对对应标的总数量。'}限定同一账户、连接和凭证代次，两次持仓允许相差 {r.max_age_seconds/3600} 小时。缺少新鲜的对应余额时保留待核对，份额与余额不要求相等。</p></div></section>))}
 {(scopes||(selected?selected.scopes:Object.keys(manifest.scopes))).flatMap((scope:string)=>(manifest.scopes[scope].representation_prefixes||[]).map((r:any)=><section className="notice" key={`${scope}:${r.market}:${r.prefix}`}><div><strong>凭证对账：{r.prefix}{'{币种}'} → {'{币种}'}</strong><p>{manifest.scopes[scope].label}保留原始凭证份额，按币种通用匹配{manifest.scopes[r.target_scope].label}的活期分项，不限于固定币种名单。限定同一账户、连接、凭证代次且间隔不超过 {r.max_age_seconds/3600} 小时；只有存在新鲜、正数的对应活期余额时才避免重复估值。缺少对应余额或代码有歧义时保留待核对；不把凭证份额当作余额，不据此换算数量或推算收益。币种代码为 {r.min_suffix}–{r.max_suffix} 位大写字母或数字。</p></div></section>))}
 {!!Object.keys(manifest.coverage||{}).length&&<section className="notice"><div><strong>持仓更新范围</strong>
  <p>{[...new Set((scopes||(method?manifest.methods[method].scopes:Object.keys(manifest.scopes))).flatMap((scope:string)=>manifest.scopes[scope].covers||[]))].map((unit:any)=>manifest.coverage[unit].label).join('、')}</p>
  <p>同一账户的重叠范围按来源时间选择最新结果；时间相同时采用后确认的结果。历史保留，其他范围不受影响。</p>
 </div></section>}
 {targets.map(target=>{const t=JSON.parse(target),operations=desktop.map(id=>manifest.operations[id]).filter(op=>JSON.stringify(op.spec.target)===target),actions=operations.filter(op=>op.capability!=='desktop.read');return <section className="notice" key={target}><div>
  <strong>读取目标软件：{t.title}（{t.executable}）</strong><p>只读取已授权窗口中的控件信息，跳过密码及可编辑输入框；不读取其他应用。</p>
  {!!actions.length&&<><strong>另需授权的桌面操作</strong><ul>{actions.map((op,i)=>{const s=op.spec.selector;return <li key={i}>{op.capability==='desktop.navigate'?'切换页面':op.capability==='desktop.scroll'?'滚动列表':'操作控件'}：{s?.name||s?.automation_id||(s?.number_name?`${s.number_name.prefix}数量${s.number_name.suffix||''}`:s?.route_suffix)}</li>})}</ul></>}
  <p>登录由你完成。手动读取可显示目标窗口；自动任务不会抢占前台。页面或账户变化时停止读取。</p>
 </div></section>})}
 {!!manifest.software?.length&&<section><h3>软件兼容说明</h3>{manifest.software.filter((s:any)=>!method||s.methods.includes(method)).map((s:any,i:number)=><p key={i}>{s.name} · {s.environment}<br/>{s.verified_versions.length?'发布者声明已验证：'+s.verified_versions.join('、'):'此执行方式尚无已验证版本'}<br/>{s.note}</p>)}<p className="help">这些兼容信息由适配包发布者提供，不代表主程序独立认证。</p></section>}
 </div>;
}
