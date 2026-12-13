import {useEffect,useState} from 'react';
import {FileDropZone} from './FileDropZone';
import {categories} from './portfolioGrouping';
import type {AdapterApi} from './adapterAccounts';

type Row={symbol:string;name:string;category:string;quantity:string;cost:string};
const localTime=(value:string)=>{const d=new Date(value);return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,19)};
const blank=(definition:any):Row=>({symbol:'',name:'',category:definition.categories[0],quantity:'',cost:''});

export function baselinePayload(definition:any,connection:any,revision:string|null,asOf:string,rows:Row[],empty:boolean,confirmed:boolean){
 if(!confirmed)throw Error('请确认基线包含该时点的全部持仓。');
 const date=new Date(asOf);if(!Number.isFinite(date.getTime()))throw Error('请填写准确的基线时间。');
 if(!empty&&(!rows.length||rows.some(row=>!row.symbol.trim()||!row.quantity.trim())))throw Error('请填写每一项的代码与数量，空基线请明确勾选。');
 return {connection_revision:connection.revision,expected_revision:revision,as_of:date.toISOString(),complete:confirmed,
  holdings:empty?[]:rows.map(row=>({market:definition.market,currency:definition.currency,symbol:row.symbol.trim(),
   name:row.name.trim()||row.symbol.trim(),category:row.category,quantity:row.quantity.trim(),cost:row.cost.trim()||null}))};
}

export function ConnectorBaseline({definition,connection,api,busy,onChange,onReady,onBusy}:{definition:any;connection:any;api:AdapterApi;busy:boolean;
 onChange:()=>Promise<void>;onReady:(value:boolean)=>void;onBusy:(value:boolean)=>void}){
 const [state,setState]=useState<any>(null),[loaded,setLoaded]=useState(false),[working,setWorking]=useState(false),[error,setError]=useState('');
 const [asOf,setAsOf]=useState(()=>localTime(new Date().toISOString())),[rows,setRows]=useState<Row[]>(()=>[blank(definition)]);
 const [csvFile,setCsvFile]=useState<File|null>(null);
 const [empty,setEmpty]=useState(false),[confirmed,setConfirmed]=useState(false),[dirty,setDirty]=useState(false),[csvNotice,setCsvNotice]=useState('');
 const disabled=busy||working||!loaded;
 const apply=(value:any)=>{
  setState(value);setAsOf(localTime(value.data?.as_of||new Date().toISOString()));
  setRows(value.data?.holdings.length?value.data.holdings.map((h:any)=>({symbol:h.symbol,name:h.name,category:h.category,quantity:h.quantity,cost:h.cost??''})):[blank(definition)]);
  setEmpty(!!value.data&&!value.data.holdings.length);setConfirmed(false);setDirty(false);setCsvNotice('');setCsvFile(null);onReady(!!value.valid);
 };
 useEffect(()=>{let alive=true;setLoaded(false);setError('');onReady(false);
  void api('/connectors/connections/'+connection.id+'/baseline').then(value=>{if(alive){apply(value);setLoaded(true)}}).catch(e=>{if(alive){setError(e.message);setLoaded(true)}});
  return()=>{alive=false};
 },[connection.id,connection.revision]);
 function edit(action:()=>void){action();setDirty(true);setConfirmed(false);onReady(false)}
 async function work(action:()=>Promise<void>){if(disabled)return;setWorking(true);onBusy(true);setError('');try{await action()}catch(e){setError((e as Error).message)}finally{setWorking(false);onBusy(false)}}
 async function save(){
  await api('/connectors/connections/'+connection.id+'/baseline',baselinePayload(definition,connection,state?.revision??null,asOf,rows,empty,confirmed));
  await onChange();
 }
 async function readCsv(file:File){
  edit(()=>{});setCsvNotice('');
  if(file.size>2*1024*1024)throw Error('请选择不超过 2 MB 的 UTF-8 CSV。');
  const form=new FormData();form.append('file',file);const value=await api('/connectors/connections/'+connection.id+'/baseline/parse-csv',form);
  edit(()=>{setRows(value.holdings.length?value.holdings.map((h:any)=>({...h,cost:h.cost??''})):[blank(definition)]);setEmpty(!value.holdings.length)});
  setCsvFile(file);
  setCsvNotice('CSV 已读入草稿，请核对时间和完整持仓后确认。'+(value.ignored_valuation_columns?'价格、市值、风险及备注列未作为基线依据；估值会重新读取，风险和备注可在入账后管理。':''));
 }
 return <section className="notice"><div style={{minWidth:0,width:'100%'}}><strong>{definition.label}</strong>
  <p>{definition.description||'先确认该时点的完整持仓，再读取其后的成交。基线由你提供，不能替代来源账户核对。'}</p>
  {!loaded&&<p role="status">正在读取已保存的基线…</p>}
  {state?.valid&&!dirty&&<p role="status">已确认基线 · {new Date(state.data.as_of).toLocaleString('zh-CN',{hour12:false})} · {state.data.holdings.length} 项。{state.identity_bound?'已绑定核对过的来源账户。':'首次持仓核对并保存后绑定来源账户。'}</p>}
  {dirty&&<p role="status">有未保存的修改，请先确认保存或放弃修改，再查询。</p>}
  <details open={!state?.valid||dirty}><summary>{state?.valid?'查看或修改基线':'录入完整持仓基线'}</summary>
   <p className="help">仅含本范围的 {definition.currency} 持仓，最早可用最近 {definition.max_age_days} 天的基线。数量必须已知，剩余总成本未知请留空；修改不会直接覆盖当前持仓。</p>
   <label className="field">准确截止时间（本地时间，包含秒）<input type="datetime-local" step="1" disabled={disabled} value={asOf} onChange={e=>edit(()=>setAsOf(e.target.value))}/></label>
   <FileDropZone label="导入 CSV 草稿（选填）" accept=".csv" maxBytes={2*1024*1024} file={csvFile} disabled={disabled} description="沿用持仓模板的英文列名：symbol、name、category、currency、quantity、cost。仅在确认后保存基线。" selectedMessage="文件已读入草稿，请核对时间和完整持仓后保存基线。" onChange={file=>{setCsvFile(null);if(file)void work(()=>readCsv(file))}}/>
   <a className="text-button" href="/api/import/template" download>下载通用持仓 CSV 模板</a>
   {csvNotice&&<p role="status">{csvNotice}</p>}
   <label className="checkbox"><input type="checkbox" disabled={disabled} checked={empty} onChange={e=>edit(()=>setEmpty(e.target.checked))}/>此时点没有持仓（空基线）</label>
   {!empty&&<><div className="table-wrap"><table><thead><tr><th>代码 / 名称</th><th>类型</th><th>持有数量</th><th>剩余总成本（{definition.currency}）</th><th/></tr></thead><tbody>{rows.map((row,i)=><tr key={i}>
    <td><input aria-label={`第 ${i+1} 项代码`} disabled={disabled} value={row.symbol} maxLength={80} onChange={e=>edit(()=>setRows(v=>v.map((r,n)=>n===i?{...r,symbol:e.target.value}:r)))}/><input aria-label={`第 ${i+1} 项名称`} disabled={disabled} value={row.name} maxLength={150} placeholder="选填，默认使用代码" onChange={e=>edit(()=>setRows(v=>v.map((r,n)=>n===i?{...r,name:e.target.value}:r)))}/></td>
    <td><select aria-label={`第 ${i+1} 项类型`} disabled={disabled} value={row.category} onChange={e=>edit(()=>setRows(v=>v.map((r,n)=>n===i?{...r,category:e.target.value}:r)))}>{definition.categories.map((c:string)=><option key={c} value={c}>{categories[c]||c}</option>)}</select></td>
    <td><input aria-label={`第 ${i+1} 项数量`} disabled={disabled} inputMode="decimal" value={row.quantity} maxLength={72} onChange={e=>edit(()=>setRows(v=>v.map((r,n)=>n===i?{...r,quantity:e.target.value}:r)))}/></td>
    <td><input aria-label={`第 ${i+1} 项总成本`} disabled={disabled} inputMode="decimal" value={row.cost} maxLength={72} placeholder="未知留空" onChange={e=>edit(()=>setRows(v=>v.map((r,n)=>n===i?{...r,cost:e.target.value}:r)))}/></td>
    <td><button className="text-button" disabled={disabled||rows.length===1} onClick={()=>edit(()=>setRows(v=>v.filter((_,n)=>n!==i)))}>删除</button></td>
   </tr>)}</tbody></table></div><button className="text-button" disabled={disabled||rows.length>=definition.max_holdings} onClick={()=>edit(()=>setRows(v=>[...v,blank(definition)]))}>添加持仓</button></>}
   <label className="checkbox"><input type="checkbox" disabled={disabled} checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>我已核对准确时间，此基线包含该时点本范围的全部持仓，包括空仓状态。</label>
   <div className="modal-actions"><button className="secondary" disabled={disabled} onClick={()=>void work(async()=>{await onChange();apply(await api('/connectors/connections/'+connection.id+'/baseline'))})}>放弃修改并重新加载</button>
    {state?.revision&&<button className="secondary" disabled={disabled} onClick={()=>void work(async()=>{await api('/connectors/connections/'+connection.id+'/baseline/clear',{connection_revision:connection.revision,expected_revision:state.revision});await onChange()})}>清除当前基线</button>}
    <button className="primary" disabled={disabled||!confirmed} onClick={()=>void work(save)}>{working?'正在保存…':'确认并保存完整基线'}</button></div>
   <p className="help">保存或清除基线会暂停此连接的计划，并使旧预览失效；已入账持仓和基线历史保留。完成重新核对后，再明确恢复计划。</p>
  </details>{error&&<p className="notice danger" role="alert">{error}</p>}
 </div></section>;
}
