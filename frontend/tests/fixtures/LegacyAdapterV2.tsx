// Historical protocol 2 rendering fixtures; never imported by the shipped UI.
import {useState} from 'react';
export function ScopeBindings({scopes,partitions,value,onChange,selectable=false}:{scopes:any[];partitions:string[];value:Record<string,string>;onChange:(scope:string,partition:string)=>void;selectable?:boolean}){
 return <div className="scope-bindings"><p>{selectable?'仅查询勾选范围及其核验证据；至少选择一项。':'逐一绑定更新范围；'}一次查询的所有范围会一起核验、一起保存。</p>{scopes.map(scope=><div className="scope-choice" key={scope.id}>{selectable?<label className="checkbox"><input type="checkbox" checked={!!value[scope.id]} onChange={e=>onChange(scope.id,e.target.checked?(partitions.includes(scope.id)?scope.id:partitions[0]||''):'')}/>{scope.label||scope.id}</label>:<strong>{scope.label||scope.id}</strong>}<p className="help">{scope.description}</p><select disabled={selectable&&!value[scope.id]} aria-label={'绑定 '+(scope.label||scope.id)} value={value[scope.id]||''} onChange={e=>onChange(scope.id,e.target.value)}><option value="">选择账户分区</option>{partitions.map(p=><option key={p} value={p}>{p}</option>)}</select></div>)}</div>
}

export function resolveScopeMap(scopes:any[],partitions:string[],changes:Record<string,string>,selectable:boolean,fallback:string){
 return Object.fromEntries(scopes.map((s,i)=>[s.id,selectable&&((changes[s.id]===undefined&&i>0)||changes[s.id]==='')?'':partitions.includes(changes[s.id])?changes[s.id]:partitions.includes(s.id)?s.id:scopes.length===1?fallback:'']).filter(([,v])=>!selectable||v));
}

export function ConnectionScopes({connection,adapter,partitions,busy,onSave}:{connection:any;adapter:any;partitions:string[];busy:boolean;onSave:(mapping:Record<string,string>)=>void}){
 const [value,setValue]=useState<Record<string,string>>(connection.partition_map||{});
 const scopes=(adapter?.manifest.scopes||[]).map((id:string)=>({id,...adapter?.policy_info?.scopes?.[id]}));
 const mapping=Object.fromEntries(Object.entries(value).filter(([k,v])=>v&&scopes.some((s:any)=>s.id===k)));
 const selectable=!!adapter?.manifest.selectable_scopes;
 const valid=Object.keys(mapping).length>0&&new Set(Object.values(mapping)).size===Object.keys(mapping).length&&(selectable||Object.keys(mapping).length===scopes.length);
 if(!scopes.length)return null;
 const retired=Object.keys(value).filter(k=>!scopes.some((s:any)=>s.id===k));
 return <details className="connection-scopes"><summary>选择同步账户 / 理财范围</summary>{retired.length>0&&<p className="notice warning">当前版本不支持原连接的部分范围。保存将停止更新这些范围，已有持仓保留。</p>}<ScopeBindings selectable={selectable} scopes={scopes} partitions={partitions} value={value} onChange={(s,p)=>setValue(old=>({...old,[s]:p}))}/><p className="help">保存后沿用已存凭证，计划改为仅手动；请重新查询预览、核对后开启计划。取消勾选只停止更新，已有持仓继续保留并显示原日期；范围之间转入转出时建议一起同步。</p><button className="secondary" disabled={busy||connection.running||!valid} onClick={()=>onSave(mapping)}>保存同步范围</button></details>
}

export function ImportBatches({preview}:{preview:any}){
 const entries=preview.batches||[preview];
 return <>{preview.account_fingerprint&&<p className="adapter-fingerprint">已核验账户指纹：{preview.account_fingerprint}（根据服务和用户 ID 生成，换钥不变）</p>}{entries.map((entry:any)=>{const snap=entry.snapshot;const quantity=snap.summary?.valuation==='quantity';const count=snap.holdings.filter((h:any)=>h.value!=null).length;
 return <div key={snap.partition_id} className="import-scope"><h3>{snap.summary?.acquisition?.scope||snap.partition_id} · {snap.partition_id}</h3><p>持仓时间 {snap.as_of} · 新增 {entry.diff.added} · 变化 {entry.diff.changed} · 移除 {entry.diff.removed}</p>
 {quantity&&<p className="notice">数量快照 · 来源金额覆盖 {count}/{snap.holdings.length} 项。保存后由行情服务补充已确认标的的估值；缺价保持未知。</p>}
 {(snap.warnings||[]).map((warning:string,i:number)=><p className="notice warning" key={i}>{warning}</p>)}
  {entry.diff.historical&&<p>较旧结单只补充历史，不覆盖更新持仓。</p>}
  {!snap.holdings.length&&<p>已核验完整查询结果为空仓；确认后此分区将清空。</p>}
  <div className="table-wrap"><table><thead><tr><th>代码 / 市场</th><th>名称</th><th>数量</th><th>来源市值</th><th>成本</th></tr></thead><tbody>{snap.holdings.map((h:any)=><tr key={h.market+':'+h.symbol}><td>{h.symbol}<small>{h.market?.startsWith('unmapped_')?'待映射 · 暂不查询行情':h.market}</small></td><td>{h.name}</td><td>{h.quantity}</td><td>{h.value==null?'未估值':`${h.value} ${h.currency}`}</td><td>{h.cost??'未知'}</td></tr>)}</tbody></table></div>
 </div>})}{entries.length>1&&<p className="notice">确认将同时提交以上 {entries.length} 个分区；任何分区校验失败都保留原持仓。</p>}</>
}

export function connectionBody(c:any,changes:any={}){
 return {adapter_id:c.adapter_id,account_id:c.account_id,partition_id:c.partition_id,partition_map:c.partition_map||{},kind:c.kind,sender:c.sender||'',subject:c.subject||'',parameters:c.parameters||{},schedule:c.schedule,expected_revision:c.revision,...changes};
}
