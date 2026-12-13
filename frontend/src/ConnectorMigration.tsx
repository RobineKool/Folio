export function migrationReviewPending(value:any,choices:Record<string,string>={}){
 return !!value&&(value.ready===false||(value.issues||[]).some((issue:any)=>(choices[issue.id]||null)!==(issue.selected||null)));
}

export function migrationChoicesAfterChange(value:any,choices:Record<string,string>,key:string,selected:string){
 const resets=new Set((value?.issues||[]).filter((issue:any)=>issue.reset_review).map((issue:any)=>issue.id));
 const retained=resets.has(key)?Object.fromEntries(Object.entries(choices).filter(([id])=>resets.has(id))):choices;
 return {...retained,[key]:selected};
}

export function ConnectorMigration({value,accepted,onAccept,choices={},onChoice,onReview,busy=false}:{value:any;accepted:boolean;onAccept:(v:boolean)=>void;choices?:Record<string,string>;onChoice?:(key:string,value:string)=>void;onReview?:()=>void;busy?:boolean}){
 if(!value)return null;
 return <div className="notice warning"><div>
  <strong>升级并迁移现有连接</strong>
  <p>保留 {value.accounts} 个账户、{value.snapshots} 条持仓历史，迁移 {value.connections} 个连接。安装前会创建本机加密检查点，旧任务随后停止。</p>
  {!!value.pending_mappings&&<p>{value.pending_mappings} 项账户或任务归属尚待确认；完成后更新预检，再统计连接和处理剩余冲突。</p>}
  {!!value.created_accounts&&<p>为旧配置新建 {value.created_accounts} 个迁移账户记录；首次核对后才会保存新持仓。</p>}
  {!!value.partition_associations?.length&&<><p>原账户和分区历史保持，以下分区将关联到各自的配置账户：</p><ul>{value.partition_associations.map((entry:any,index:number)=><li key={entry.id+':'+index}>{entry.name}（{entry.partitions.join('、')||'旧账户配置'}） → {entry.target_name}{entry.history_only&&'；旧来源历史'}{entry.reference_missing&&'；原凭证引用未记录'}{entry.first_as_of&&`；${new Date(entry.first_as_of).toLocaleDateString('zh-CN')} 至 ${new Date(entry.last_as_of).toLocaleDateString('zh-CN')}`}</li>)}</ul></>}
  {!!value.archived_snapshots&&<p>{value.archived_snapshots} 条较早来源记录仅保留历史及原人工设置，不恢复为当前持仓，不为每个旧 Key 重建任务。</p>}
  <p>{value.scheduled} 个原同步计划暂不恢复。请逐个进入“配置账户”，重新授权并完成首次核对，再选择是否恢复计划。账户名称、历史和人工成本设置保留。</p>
  {!!value.deferred_tasks&&<p>{value.deferred_tasks} 个未采用的旧任务配置仅作为账户迁移记录保留，不建立新的同步连接。</p>}
  {!!value.deferred_global_tasks&&<p>{value.deferred_global_tasks} 个未指定账户的旧全局任务仅作为平台迁移记录保留，不建立新的同步连接。</p>}
  {!!value.associated_accounts&&<><p>以下旧账户将共用一个配置账户；历史归属和原账户名称保留。首次核对将重新确认真实账户。</p><ul>{value.account_associations.filter((a:any)=>a.id!==a.target).map((a:any)=><li key={a.id}>{a.name}（{a.range||a.id.slice(0,8)}） → {value.account_associations.find((target:any)=>target.id===a.target)?.name||'配置账户'}</li>)}</ul></>}
  {value.credentials_review_required&&<p>旧凭证仅加密保留为迁移记录。请重新填写凭证，并确认新连接的数据访问范围。</p>}
  {value.legacy_key_required&&<p>首次核对每个迁移连接前，需要使用旧持仓对应的 Key；该连接完成稳定身份核对后，可以更换同一账户的 Key。其他迁移连接仍须单独核对。</p>}
  {!!value.issues?.length&&<section aria-label="迁移选择"><h4>需要确认的迁移选择</h4>{value.issues.map((issue:any)=>{
   const selected=choices[issue.id]||'';return <div key={issue.id}><p>{issue.description}</p><label className="field">{issue.label}<select value={selected} disabled={busy||!onChoice} onChange={e=>onChoice?.(issue.id,e.target.value)}><option value="">请选择如何处理</option>{issue.options.map((option:any)=><option key={option.id} value={option.id}>{option.label}</option>)}</select></label>
    {selected&&<p className="help">{issue.options.find((option:any)=>option.id===selected)?.description}</p>}</div>
  })}{onReview&&<button className="secondary" disabled={busy||!(value.issues||[]).some((issue:any)=>(choices[issue.id]||null)!==(issue.selected||null))} onClick={onReview}>更新迁移预检</button>}
   <p role="status">{migrationReviewPending(value,choices)?'请完成选择并更新预检；当前不能安装。':'选择已通过预检。请核对数据访问范围后，再确认迁移。'}</p></section>}
  <label className="checkbox"><input type="checkbox" checked={accepted} disabled={busy||migrationReviewPending(value,choices)} onChange={e=>onAccept(e.target.checked)}/>我同意迁移现有连接，并在核对后自行恢复同步计划</label>
 </div></div>;
}

export function pendingScheduleText(schedule:any){
 if(!schedule||schedule.mode==='off')return '仅手动';
 return schedule.mode==='daily'?`每天 ${schedule.times.join('、')}（${schedule.timezone}）`:`每 ${schedule.minutes} 分钟（${schedule.timezone}）`;
}
