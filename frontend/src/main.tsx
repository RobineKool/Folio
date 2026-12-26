import {sourceNames} from './sourceNames.ts';
import {usePartitionActions} from './PartitionActions';
import {partitionChoices,partitionCount,partitionRows} from './partitionProjection';
import {platformProfitLabel} from './profitSummary';
import {Modal} from './Modal';
import {EditModal} from './EditModal';
import {ImportModal} from './ImportModal';
import React, {useEffect, useMemo, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import * as echarts from 'echarts/core';
import {PieChart, LineChart} from 'echarts/charts';
import {TooltipComponent, GridComponent} from 'echarts/components';
import {CanvasRenderer} from 'echarts/renderers';
import {ArrowDownToLine, ArrowUpRight, BarChart3, Bookmark, Check, ChevronRight, CircleHelp, Clock3, Database, FolderInput, Landmark, LayoutDashboard, Link2, LoaderCircle, LockKeyhole, PieChart as PieIcon, Plus, RefreshCw, Search, Settings2, ShieldCheck, SlidersHorizontal, Sparkles, Wallet, X} from 'lucide-react';
import {switchUi} from './uiPreference';
import './style.css';
import './upgrade.css';
import {csvCell} from './csv';
import {HoldingsSection} from './HoldingsSection';
import type {ReportedReturns} from './ReportedReturns';
import {AllocationLegend, ProfitDisplay, ProfitModal} from './ProfitDisplay';
import {TagManager,TagPicker,type CustomTag,type TagCatalog} from './CustomTags';
import {RealizedBook, useJournal} from './RealizedBook';
import {ClassicPnlDialog} from './ClassicPnlDialog';
import {getReconcileContext} from './abyss/pages/overview/costReconcile';
import {CostDialog} from './abyss/pages/overview/CostDialog';
import {QuickCostModal} from './QuickCostModal';
import {GroupOptions} from './GroupOptions';
import {CostAutomation} from './CostAutomation';
import {ReceiptReconciliation} from './ReceiptReconciliation';
import {categories, risks, platform, customGroupId, allocationGroups, holdingTotal, selectAllocation, detailTitle, type GroupMode} from './portfolioGrouping';
import {CashModal, MarketBar, ValuationModal, exposures, liquidities, priceKinds} from './PortfolioTools';
import {smallHoldingIds, loadSmallFilter, mainHoldings, toggleTagFilter} from './portfolioFilters';
import {ReloadSidebar, ReloadDate, ReloadHero, ReloadBoot, SceneMotionButton, useSceneMotion} from './ReloadChrome';
import './reload.css';
import {Adapters} from './Adapters';
import {Connections, type Job} from './Connections';
import {setPlatformNames} from './portfolioGrouping';
import {withAccountTags} from './accountTags';

echarts.use([PieChart, LineChart, TooltipComponent, GridComponent, CanvasRenderer]);
export type Row = {
 is_receipt?:boolean; accountTag?:string;
 row_kind?:'asset'|'adjustment'; timestamp_kind?:'source'|'retrieved';
 partition_key?:string; partition_name?:string; partition_total?:Partial<Row>&{partition_members:string[]}; partition_parts?:Row[];
 pnl_source?:string;pnl_amount?:string|null;pnl_currency?:string;pnl_basis?:string|null;pnl_note?:string;pnl_rate_estimated?:boolean;pnl_needs_review?:boolean;pnl_manual?:{mode:string;amount:string;currency:string;snapshot_id?:string;quantity?:string|null;at?:string}|null;reported_returns?:ReportedReturns|null;custom_tags?:CustomTag[];hidden_by_default?:boolean;exclusion_reason?:string|null;receipt_match?:{symbol:string;holding_id:string;snapshot_id:string;account:string;as_of:string;matched_quantity:string;total_quantity:string;provider?:string;label?:string;source_label?:string;max_age_seconds?:number}|null;unrealized_percent:string|null;base_cost:string|null;unit_cost:string|null;cost_source:string;cost_currency?:string;cost_note?:string;id:string;snapshot_id:string;symbol:string;name:string;source:string;account:string;account_id?:string;partition_id?:string;partition_label?:string;category:string;risk:string;currency:string;quantity:string|null;price:string|null;value:string|null;cost:string|null;base_value:string|null;unrealized:string|null;weight:string|null;as_of:string;price_as_of:string|null;note:string;method:string;instrument_id:string;icon:string;issuer:string;exposure:string;exposure_label:string;liquidity:string;liquidity_label:string;risk_mode:string;risk_reason:string;risk_provisional?:boolean;volatility:any;valuation_kind:string;price_source:string;excluded:boolean;cash_account_id?:string;threshold_values:Record<string,string|null>;price_stale:boolean};
type State = {platforms?:{id:string;name:string}[];installed_adapters?:string[];tag_catalog:TagCatalog;market:any;valuation:any;base:string;gross:string;net:string;liabilities:string;missing_valuations:number;fx_as_of:string|null;holdings:Row[];sources:{id:string;partition_key?:string;source:string;account:string;as_of:string;fetched_at:string;method:string;warnings:string[];summary:Record<string,string>}[];pnl:{percent?:string|null;rate_estimated?:boolean;unrealized:string|null;coverage:string;known_value:string;invested_value:string};history:{date:string;net:string;accounts:string[][]}[];jobs:Job[];events:{source:string;at:string;status:string;message:string}[]};
const names:Record<string,string>={...sourceNames};
const colors=['#22dcf1','#418bff','#f7faff','#bba7ff','#fd81b5','#8bdebe','#f8d580','#7093cb'];
let csrf='';
async function api(path:string,body?:unknown,method?:string){
 const multipart=body instanceof FormData;
 const result=await fetch('/api'+path,{method:method||(body===undefined?'GET':'POST'),headers:{...(multipart?{}:{'Content-Type':'application/json'}),'X-Folio-Token':csrf},body:body===undefined?undefined:multipart?body:JSON.stringify(body)});
 const data=await result.json(); if(!result.ok)throw new Error(data.detail||'操作失败，请稍后再试。');return data;
}
const fmt=(n:string|number|null|undefined,digits=2)=>n===null||n===undefined?'—':Number(n).toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits});
const date=(s?:string|null)=>s?new Date(s).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'—';
const fullDate=(s:string)=>new Date(s).toLocaleDateString('zh-CN');
const age=(s:string)=>Math.floor((Date.now()-new Date(s).getTime())/86400000);

function Chart({option,height=250,onSelect}:{option:echarts.EChartsCoreOption;height?:number;onSelect?:(name:string)=>void}){
 const ref=useRef<HTMLDivElement>(null),chartRef=useRef<ReturnType<typeof echarts.init>|null>(null);useEffect(()=>{if(!ref.current)return;const chart=echarts.init(ref.current);chartRef.current=chart;const resize=new ResizeObserver(()=>chart.resize());resize.observe(ref.current);return()=>{resize.disconnect();chart.dispose();chartRef.current=null}},[]);useEffect(()=>{chartRef.current?.setOption({...option,animation:!window.matchMedia('(prefers-reduced-motion: reduce)').matches,animationDuration:500},true)},[option]);
 useEffect(()=>{const chart=chartRef.current;if(!chart||!onSelect)return;const clicked=(event:any)=>{if(event.componentType==='series'&&typeof event.name==='string')onSelect(typeof event.data?.id==='string'?event.data.id:event.name)};chart.on('click',clicked);return()=>{chart.off('click',clicked)}},[onSelect]);
 return <div ref={ref} style={{height,width:'100%'}} role="img" aria-label="资产分布或历史趋势图，数据同时列于页面表格"/>;
}
function Empty({text,action}:{text:string;action?:React.ReactNode}){return <div className="empty"><div className="empty-icon"><Database size={26}/></div><p>{text}</p>{action}</div>}
function Tag({risk}:{risk:string}){return <span className={'tag '+risk}><span/>{risks[risk]}</span>}

function App(){
 const motion=useSceneMotion();
 const [instanceLabel,setInstanceLabel]=useState('');
 const navigate=(next:string)=>{setPage(next);window.scrollTo({top:0,behavior:'instant'})};
 const [state,setState]=useState<State|null>(null),[base,setBase]=useState('USD'),[page,setPage]=useState('overview'),[ready,setReady]=useState(false),[error,setError]=useState(''),[toast,setToast]=useState('');
 const [group,setGroup]=useState<GroupMode>('category'),[selection,setSelection]=useState<string|null>(null),[currencyFilter,setCurrencyFilter]=useState('all');
 const [profitEditing,setProfitEditing]=useState<Row|null>(null);
 const [showProfit,setShowProfit]=useState(()=>{try{return localStorage.getItem('folio-allocation-profit')!=='false'}catch{return true}});
 useEffect(()=>{try{localStorage.setItem('folio-allocation-profit',String(showProfit))}catch{}},[showProfit]);
 const [cashAccount,setCashAccount]=useState<string|null>(null),[valuationRow,setValuationRow]=useState<Row|null>(null);
 const [small,setSmall]=useState(loadSmallFilter);
 const [tagging,setTagging]=useState<Row|null>(null),[costEditing,setCostEditing]=useState<Row|null>(null),[tagFilter,setTagFilter]=useState('all');
 useEffect(()=>{try{localStorage.setItem('folio-small-filter',JSON.stringify(small))}catch{}},[small]);
 const [importing,setImporting]=useState(false),[editing,setEditing]=useState<Row|null>(null),[scope,setScope]=useState('全部平台'),[risk,setRisk]=useState('all'),[search,setSearch]=useState('');
 const notify=(message:string)=>{setToast(message);window.setTimeout(()=>setToast(''),4500)};
 async function refresh(){try{const next:State=await api('/dashboard?base='+base);setPlatformNames(next.platforms||[]);for(const p of next.platforms||[])names['custom.'+p.id]=p.name;setState({...next,holdings:withAccountTags(next.holdings)});setError('')}catch(e){setError((e as Error).message)}}
 useEffect(()=>{api('/bootstrap').then(r=>{csrf=r.token;setBase(r.settings.base);setInstanceLabel(r.instance_label||'');if(r.instance_label)document.title=r.instance_label+' · 持仓簿';setReady(true)}).catch(e=>setError(e.message))},[]);
 useEffect(()=>{if(!ready)return;refresh();const timer=setInterval(refresh,5000);return()=>clearInterval(timer)},[ready,base]);
 async function changeBase(value:string){setBase(value);try{await api('/settings/base?base='+value,{});notify('记账货币已切换')}catch(e){notify((e as Error).message)}}
 useEffect(()=>{if(state&&tagFilter!=='all'&&tagFilter!=='untagged'&&!state.tag_catalog.groups.some(g=>g.tags.some(t=>t.id===tagFilter)))setTagFilter('all')},[state?.tag_catalog.version,tagFilter]);
 const customGroups=state?.tag_catalog.groups||[];
 useEffect(()=>{const id=customGroupId(group);if(state&&id!==null&&!state.tag_catalog.groups.some(g=>g.id===id)){setGroup('category');setSelection(null)}},[state?.tag_catalog.version,group]);
 const chooseTag=(id:string)=>setTagFilter(current=>toggleTagFilter(current,id));
 const sourceRows=useMemo(()=>mainHoldings(state?.holdings||[]),[state]);
 const partitions=usePartitionActions();
 const [partition,setPartition]=useState('');
 const choices=partitionChoices(sourceRows.filter(h=>scope==='全部平台'||platform(h.source)===scope));
 const mainRows=useMemo(()=>partitionRows(sourceRows,partition),[sourceRows,partition]);
 useEffect(()=>{if(partition&&!sourceRows.some(h=>h.partition_key===partition))setPartition('')},[sourceRows,partition]);
 const rows=useMemo(()=>mainRows.filter(h=>(scope==='全部平台'||platform(h.source)===scope)&&(risk==='all'||h.risk===risk)&&(currencyFilter==='all'||h.currency===currencyFilter)&&(tagFilter==='all'||(tagFilter==='untagged'?!h.custom_tags?.length:h.custom_tags?.some(t=>t.id===tagFilter)))&&(!search||(h.symbol+' '+h.name).toLowerCase().includes(search.toLowerCase())))||[],[mainRows,scope,risk,search,currencyFilter,tagFilter]);
 const hiddenIds=useMemo(()=>smallHoldingIds(state?.holdings||[],small),[state,small]);
 const selectedRows=selectAllocation(rows,group,selection);
 const visibleRows=selectedRows.filter(h=>!hiddenIds.has(h.id));
 const hiddenRows=selectedRows.filter(h=>hiddenIds.has(h.id));
 const hiddenCount=new Set(hiddenRows.map(h=>h.instrument_id)).size;
 const hiddenSum=hiddenRows.reduce((sum,h)=>sum+Number(h.threshold_values?.[small.currency]||0),0);
 const total=holdingTotal(rows);
 const selectGroup=(next:GroupMode)=>{setGroup(next);setSelection(null)};
 const chooseSlice=(label:string,next:GroupMode=group)=>{setGroup(next);setSelection(group===next&&selection===label?null:label)};
 useEffect(()=>setSelection(null),[scope,partition,risk,currencyFilter,search,tagFilter]);
 const grouped=useMemo(()=>allocationGroups(rows,group),[rows,group]);
 const allocation=useMemo(()=>grouped.filter(g=>g.value>0),[grouped]);
 const selectionLabel=selection===null?null:grouped.find(g=>g.key===selection)?.label||null;
 useEffect(()=>{if(selection!==null&&!grouped.some(g=>g.key===selection))setSelection(null)},[grouped,selection]);
 const pie=useMemo<echarts.EChartsCoreOption>(()=>({color:colors,tooltip:{show:false},series:[{type:'pie',radius:['65%','86%'],center:['50%','50%'],avoidLabelOverlap:true,label:{show:false},emphasis:{scaleSize:4},itemStyle:{borderColor:'#081c63',borderWidth:4,borderRadius:0},data:allocation.map(({key,label,value})=>({id:key,name:label,value,selected:key===selection,itemStyle:{opacity:selection&&key!==selection?0.48:1}}))}]}),[allocation,selection]);
 const filtered=!!partition||scope!=='全部平台'||risk!=='all'||!!search||currencyFilter!=='all'||tagFilter!=='all';
 const staleSources=state?.sources.filter(s=>age(s.as_of)>3)||[];
 const known=rows.filter(h=>h.base_value!==null&&h.row_kind!=='adjustment').length;
 const riskTotals=Object.keys(risks).map(k=>({key:k,value:rows.filter(h=>h.risk===k).reduce((s,h)=>s+Number(h.base_value||0),0)}));
 if(!state)return <ReloadBoot error={error}/>;
 return <div className={'app-shell '+(motion.enabled?'motion-enabled':'motion-paused')}>
  <a href="#main-content" className="skip-link">跳转到主要内容</a>
  {instanceLabel&&<div role="status" className="acceptance-instance">{instanceLabel}</div>}
  <ReloadSidebar page={page} onNavigate={navigate}/>
  <main id="main-content"><header className="topbar"><ReloadDate/><div className="breadcrumb">我的投资空间 <ChevronRight size={13}/> {({overview:'资产总览',holdings:'全部持仓',analysis:'盈亏分析',tags:'分类与标签',adapters:'平台与适配包',connections:'连接与同步'} as Record<string,string>)[page]}</div><div className="topbar-right"><button className="scene-toggle" onClick={()=>switchUi('new')} title="切换到新界面，数据不受影响"><Sparkles size={14}/>试用新界面</button><SceneMotionButton enabled={motion.enabled} onToggle={motion.toggle}/><span className="private-badge"><LockKeyhole size={13}/> 本地私有</span><label className="currency"><span>记账货币</span><select aria-label="记账货币" value={base} onChange={e=>changeBase(e.target.value)}>{['USD','CNY','HKD','SGD'].map(c=><option key={c}>{c}</option>)}</select></label></div></header>
   <div className={'page page-'+page}><ReloadHero page={page} motion={motion.enabled} onHoldings={()=>navigate('holdings')}/><div className={'page-heading'+(page==='connections'?' connection-page-heading':'')}><div><span className="eyebrow">{page==='overview'?'THE BIG PICTURE':page==='connections'?'KEEP EVERYTHING CONNECTED':page==='tags'?'A PLACE FOR EVERYTHING':'EVERY DETAIL MATTERS'}</span><h2>{({overview:'我的资产概况',holdings:'持仓管理',analysis:'收益与记录',tags:'自定义分类',adapters:'平台与适配包',connections:'同步与连接管理'} as Record<string,string>)[page]}</h2><p>{page==='overview'?'此刻的全貌，下一个决定的起点。':page==='holdings'?'查看每项持仓，补充成本并调整分类。':page==='analysis'?'查看持仓盈亏与收益率，逐日积累净资产记录。':page==='tags'?'创建自己的分类与标签，用书签整理每个投资标的。':'分别设置每个平台的连接方式与自动同步时间。'}</p></div><div className="heading-actions">{page==='connections'?<button className="secondary" onClick={()=>navigate('adapters')}><Link2 size={16}/> 平台与适配包</button>:<button className="secondary" onClick={()=>setCashAccount('')}><Wallet size={16}/> 场外现金</button>}<button className="primary" onClick={()=>setImporting(true)}><Plus size={17}/> 导入持仓</button></div></div>
   {page!=='connections'&&page!=='tags'&&page!=='adapters'&&<div className="metrics"><div className="metric featured"><span className="metric-code" aria-hidden="true">01 / NET ASSETS</span><div className="metric-label">{state.missing_valuations?'已估值净资产':'净资产'}<Wallet size={18}/></div><div className="metric-value"><span>{base}</span>{fmt(state.net)}</div><div className="metric-foot">资产 {fmt(state.gross)} <span>− 负债 {fmt(state.liabilities)}</span></div></div><div className="metric"><span className="metric-code" aria-hidden="true">02 / UNREALIZED P&amp;L</span><div className="metric-label">持仓盈亏<ArrowUpRight size={19}/></div><div className={'metric-value '+(Number(state.pnl.unrealized)>=0?'positive':'negative')}>{state.pnl.unrealized===null?'—':(Number(state.pnl.unrealized)>0?'+':'')+fmt(state.pnl.unrealized)}<span>{base}</span></div><div className="metric-foot">{state.pnl.rate_estimated?'参考收益率':'收益率'} {state.pnl.percent==null?'—':fmt(state.pnl.percent)+'%'} <span>· 盈亏覆盖 {fmt(state.pnl.coverage,1)}%</span></div></div><div className="metric"><span className="metric-code" aria-hidden="true">03 / IN YOUR PORTFOLIO</span><div className="metric-label">已纳入资产<Landmark size={18}/></div><div className="metric-value">{mainRows.filter(h=>!h.excluded&&h.row_kind!=='adjustment').length}<span>项持仓</span></div><div className="metric-foot">{new Set(state.sources.map(s=>platform(s.source))).size} 个平台 <span>· {partitionCount(state.sources, state.holdings)} 个账户分区</span></div></div></div>}
   {error&&<div className="notice danger">连接中断：{error}。当前仍显示上次读取的数据。</div>}
   {page!=='connections'&&staleSources.length>0&&<div className="notice warning"><Clock3 size={18}/><span>{partitionCount(staleSources, state.holdings)} 个账户分区的持仓记录已超过 3 天，请同步或导入最新记录。网页和桌面来源保留上次读取的市值；其他来源的价格更新不代表持仓份额已同步。</span></div>}
   {page!=='connections'&&state.missing_valuations>0&&<div className="notice warning"><CircleHelp size={18}/>{state.missing_valuations} 项资产或负债缺少行情 / 汇率。已估值 {state.holdings.filter(h=>!h.excluded&&h.base_value!==null).length}/{state.holdings.filter(h=>!h.excluded).length} 项持仓；以下合计及比例仅覆盖已估值部分。<button onClick={()=>setPage('connections')}>检查数据 <ArrowUpRight size={14}/></button></div>}
   {page!=='connections'&&<MarketBar status={state.market} valuation={state.valuation} api={api} onChange={refresh} notify={notify}/>}
   {page==='adapters'?<Adapters api={api} onChange={refresh}/>:page==='connections'?<Connections state={state} api={api} csrfToken={csrf} sourceNames={names} notify={notify} refresh={refresh} onAdapters={()=>navigate('adapters')} onImport={()=>setImporting(true)}/>:page==='tags'?<TagManager catalog={state.tag_catalog} api={api} onChange={refresh} notify={notify}/>:<>
   {page==='analysis'?<Analysis notify={notify} onProfit={setProfitEditing} state={state} base={base} refresh={refresh} onEdit={setEditing}/>:<><div className="filters"><div className="filter-left"><SlidersHorizontal size={16}/><select aria-label="平台筛选" value={scope} onChange={e=>{setScope(e.target.value);setPartition('')}}>{['全部平台',...new Set(state.holdings.map(h=>platform(h.source)))].map(p=><option key={p}>{p}</option>)}</select> {!!choices.length&&<select aria-label="账户分区" value={partition} onChange={e=>setPartition(e.target.value)}><option value="">全部分区</option>{choices.map(p=><option key={p.key} value={p.key}>{p.label}</option>)}</select>}<select aria-label="风险筛选"  value={risk} onChange={e=>setRisk(e.target.value)}><option value="all">全部风险</option>{Object.entries(risks).map(([k,n])=><option key={k} value={k}>{n}</option>)}</select><select aria-label="计价币种筛选" value={currencyFilter} onChange={e=>setCurrencyFilter(e.target.value)}><option value="all">全部币种</option>{Array.from(new Set(mainRows.map(h=>h.currency))).sort().map(c=><option key={c}>{c}</option>)}</select><select className="custom-tag-filter" aria-label="自定义标签筛选" value={tagFilter} onChange={e=>setTagFilter(e.target.value)}><option value="all">全部自定义标签</option><option value="untagged">尚未打标签</option>{state.tag_catalog.groups.map(g=><optgroup key={g.id} label={g.name}>{g.tags.map(t=><option key={t.id} value={t.id}>{g.name} / {t.name}</option>)}</optgroup>)}</select>{filtered&&<button className="text-button" onClick={()=>{setScope('全部平台');setPartition('');setRisk('all');setSearch('');setCurrencyFilter('all');setTagFilter('all');setSelection(null)}}>重置</button>}</div><label className="search"><Search size={16}/><input placeholder="搜索标的名称或代码" value={search} onChange={e=>setSearch(e.target.value)}/></label></div>
   <div className="small-filter"><button className={'secondary small-button '+(small.enabled?'selected':'')} aria-pressed={small.enabled} onClick={()=>setSmall({...small,enabled:!small.enabled})}><SlidersHorizontal size={14}/>{small.enabled?'已隐藏小额':'隐藏小额标的'}</button><span>合并标的市值低于</span><input aria-label="小额阈值" type="number" min="0" step="0.01" value={small.amount} onChange={e=>setSmall({...small,amount:e.target.value})}/><select aria-label="小额阈值币种" value={small.currency} onChange={e=>setSmall({...small,currency:e.target.value})}>{['CNY','USD','HKD','SGD'].map(c=><option key={c}>{c}</option>)}</select><span>{small.enabled?`已隐藏 ${hiddenCount} 个标的 · ${fmt(hiddenSum)} ${small.currency}`:'只隐藏明细，不改变总资产或配置比例'}</span>{hiddenIds.size>0&&<button className="text-button" onClick={()=>setSmall({...small,enabled:false})}>显示全部</button>}</div>
   {page==='overview'&&<div className="chart-grid"><section className="panel"><div className="section-head"><div><span className="panel-kicker">ASSET ALLOCATION</span><h2>资产配置</h2><label className="profit-toggle"><input type="checkbox" checked={showProfit} onChange={e=>setShowProfit(e.target.checked)}/>显示盈亏与收益率</label><p>{filtered?'当前筛选':'全部资产'} · {base}{selectionLabel?' · 明细已筛选：'+selectionLabel:''}</p></div><select className="group-select" aria-label="分布维度" value={group} onChange={e=>selectGroup(e.target.value as GroupMode)}><GroupOptions groups={customGroups}/></select></div>{allocation.length?<div className="allocation"><div className="donut"><Chart option={pie} height={250} onSelect={chooseSlice}/><div className="donut-center"><small>已估值资产</small><strong>{fmt(total)}</strong><span>{known} 项 · {base}</span></div></div><AllocationLegend groups={allocation} total={total} gross={Number(state.gross)} dimension={group} moving={motion.enabled} base={base} colors={colors} selection={selection} showProfit={showProfit} onSelect={chooseSlice}/></div>:<Empty text={state.holdings.length?'当前筛选没有可估值的资产':'配置平台账户或导入持仓，开始了解你的资产分布。'} action={!state.holdings.length&&<button className="secondary" onClick={()=>setImporting(true)}><FolderInput size={16}/>导入持仓</button>}/>}<div className="panel-foot">点击扇区或图例可筛选下方持仓，再点一次取消。悬停图例可查看各标的和占比。配置比例包含隐藏的小额资产，负债单列。{showProfit&&'盈亏按已知项汇总，收益率按对应基数加权；参考收益率以市值减盈亏为基数。'}{customGroupId(group)!==null&&'未打本分类标签的资产归入“不在分类中”；同类多个标签按组合单列，每项资产只计一次。'}</div></section><section className="panel"><div className="section-head"><div><span className="panel-kicker">RISK RADAR</span><h2>风险分布</h2><p>历史波动＋产品规则 · 支持手动调整</p></div><ShieldCheck size={19} className="muted"/></div><div className="risk-stack">{riskTotals.map(r=><button key={r.key} className={r.key} style={{width:total?`${r.value/total*100}%`:'25%'}} aria-label={"筛选"+risks[r.key]} aria-pressed={group==='risk'&&selection===risks[r.key]} onClick={()=>chooseSlice(risks[r.key],'risk')} title={`${risks[r.key]} ${fmt(r.value)} ${base}`}/>)}</div><div className="risk-list">{riskTotals.map(r=><button key={r.key} className="risk-row" aria-pressed={group==='risk'&&selection===risks[r.key]} onClick={()=>chooseSlice(risks[r.key],'risk')}><Tag risk={r.key}/><div className="risk-track"><i className={r.key} style={{width:total?`${r.value/total*100}%`:'0%'}}/></div><strong>{total?fmt(r.value/total*100,1):'0.0'}%</strong><ChevronRight size={14}/></button>)}</div><div className="risk-note"><CircleHelp size={15}/><span>待分类资产保留在分母内。风险标签是个人管理分类，不代表保本或投资建议。</span></div></section></div>}
   {partitions.dialog}
   <HoldingsSection cleanup={{api,refresh,notify,sourceNames:names}} motion={motion.enabled} onProfit={partitions.choose(setProfitEditing)} onCost={partitions.choose(setCostEditing)} onTags={setTagging} onTagFilter={chooseTag} activeTag={tagFilter} customGroups={customGroups} rows={visibleRows} base={base} group={group} onGroupChange={selectGroup} title={detailTitle(group,selectionLabel,customGroups)} selection={selectionLabel} onClearSelection={()=>setSelection(null)} gross={Number(state.gross)} caption={`${selectionLabel?selectionLabel+' · ':''}当前范围 ${fmt(holdingTotal(selectedRows))} ${base} · ${group==='platform'?'平台 → 标的':'分组 → 平台 → 标的'}${small.enabled?' · 小额过滤仅影响明细':''}`} names={names} categories={categories} risks={risks} onEdit={partitions.choose(h=>h.cash_account_id?setCashAccount(h.cash_account_id):setEditing(h))} onValue={partitions.choose(setValuationRow)} onExport={()=>downloadCsv(visibleRows,base)}/>
   {page==='overview'&&<SourceHealth state={state} setPage={setPage}/>}
   <ReceiptReconciliation rows={state.holdings}/></>}
   </>}
   <footer><span><LockKeyhole size={13}/>个人持仓统计 · 不含交易功能</span><span>汇率参考：{state.fx_as_of?`${state.fx_as_of}`:'尚未同步，原币种仍可查看'} · 数据时间以各来源为准</span></footer>
   </div></main>
  {toast&&<div className="toast"><Check size={17}/>{toast}</div>}
  {tagging&&<TagPicker row={tagging} catalog={state.tag_catalog} api={api} onClose={()=>setTagging(null)} onDone={()=>{setTagging(null);refresh();notify('书签标签已更新')}} onManage={()=>{setTagging(null);setPage('tags')}}/>}
  {profitEditing&&<ProfitModal row={profitEditing} base={base} api={api} onClose={()=>setProfitEditing(null)} onDone={()=>{setProfitEditing(null);refresh();notify('盈亏设置已保存')}}/>}
  {costEditing&&<QuickCostModal row={costEditing} api={api} onClose={()=>setCostEditing(null)} onDone={()=>{setCostEditing(null);refresh();notify('成本已更新，盈亏已重新计算')}}/>}
  {importing&&<ImportModal api={api} names={names} onAdapters={()=>{setImporting(false);navigate('adapters')}} onClose={()=>setImporting(false)} onDone={(title,detail)=>{setImporting(false);refresh();notify(title+' · '+detail)}}/>}
  {cashAccount!==null&&<CashModal api={api} accountId={cashAccount||undefined} onClose={()=>setCashAccount(null)} onDone={()=>{setCashAccount(null);refresh();notify('现金余额已保存')}}/>}
  {valuationRow&&<ValuationModal row={valuationRow} onClose={()=>setValuationRow(null)}/>}
  {editing&&<EditModal row={editing} api={api} names={names} onClose={()=>setEditing(null)} onDone={()=>{setEditing(null);refresh();notify('分类与成本已保存')}}/>}
 </div>;
}

function SourceHealth({state,setPage}:{state:State;setPage:(p:string)=>void}){return <section className="panel sources-panel"><div className="section-head"><div><span className="panel-kicker">CONNECTION STATUS</span><h2>数据状态</h2><p>同步成功时间与持仓所属日期分别展示</p></div><button className="text-button" onClick={()=>setPage('connections')}>管理连接 <ArrowUpRight size={15}/></button></div><div className="source-list">{Array.from(new Set(state.sources.map(s=>platform(s.source)))).map(p=>{const sources=state.sources.filter(s=>platform(s.source)===p);return <div className="source-item" key={p}><div className="source-logo">{Array.from(p)[0]||'·'}</div><div><strong>{p}</strong><small>{sources.length?`已纳入 ${partitionCount(sources, state.holdings)} 个账户分区`:'尚未纳入统计'}</small></div><span className={'status '+(sources.length?'success':'')}>{sources.length?'已有数据':'待配置'}</span></div>})}</div>{state.sources.map(s=><div className="source-detail" key={s.id}><div><strong>{s.account}</strong><span>{s.summary.timestamp_kind==='retrieved'?'读取时间':'持仓日期'} {fullDate(s.as_of)} · 获取于 {date(s.fetched_at)}</span></div>{s.warnings.length>0&&<p>原始导入说明（不含后续行情与分类更新）：</p>}{s.warnings.map((w,i)=><p key={i}>{w}</p>)}</div>)}</section>}

function Analysis({state,base,refresh,onEdit,onProfit,notify}:{notify:(text:string)=>void;state:State;base:string;refresh:()=>void;onEdit:(row:Row)=>void;onProfit:(row:Row)=>void}){
 const trend=useMemo<echarts.EChartsCoreOption>(()=>({tooltip:{trigger:'axis'},grid:{left:65,right:25,top:20,bottom:32},xAxis:{type:'category',data:state.history.map(h=>h.date),axisLine:{lineStyle:{color:'#27487a'}},axisLabel:{color:'#adc2e4'}},yAxis:{type:'value',scale:true,splitLine:{lineStyle:{color:'#213964'}},axisLabel:{color:'#adc2e4'}},series:[{type:'line',data:state.history.map(h=>Number(h.net)),smooth:false,symbolSize:7,itemStyle:{color:'#26e0ed'},lineStyle:{width:3},areaStyle:{color:'rgba(38,224,237,.12)'}}]}),[state.history]);
 const book=useJournal();
 const [reducing,setReducing]=useState<Row|null>(null);
 const costRows=state.holdings.filter(h=>!h.excluded&&!h.hidden_by_default&&h.category!=='cash'&&h.row_kind!=='adjustment');
 return <><CostAutomation api={api} revision={JSON.stringify(state.holdings.map(h=>[h.snapshot_id,h.cost,h.cost_source]))} onChange={refresh}/><div className="notice"><CircleHelp size={18}/><span>已核对的来源盈亏采用来源金额；手动设置优先，其他持仓按市值减成本计算。未知值不按零计算。</span></div><section className="panel"><div className="section-head"><div><span className="panel-kicker">ASSET HISTORY</span><h2>净资产记录</h2><p>按本机记录日展示 · {base} · 记录可能沿用较旧持仓，不能当作实时市值</p></div><span className="subtle-pill">{state.history.length} 个记录日</span></div>{state.history.length>1?<Chart option={trend} height={280}/>:<Empty text="净资产记录会随导入与同步逐日积累。至少两个记录日后显示趋势。"/>}</section><section className="panel" style={{marginTop:20}}><div className="section-head"><div><span className="panel-kicker">PROFIT &amp; LOSS</span><h2>盈亏明细</h2>{!book.visible&&<p>已知盈亏覆盖 {fmt(state.pnl.coverage,1)}% 的非现金资产市值</p>}</div>{!book.visible&&<span className="subtle-pill">{base}</span>}</div>
 <RealizedBook book={book} active modal={ClassicPnlDialog} api={api} rows={costRows} names={names} base={base} notify={notify}>
 {costRows.length?<div className="table-wrap"><table><thead><tr><th>标的</th><th>平台</th><th className="num">剩余成本（原币）</th><th>持仓盈亏 / 收益率</th><th>数据状态</th></tr></thead><tbody>{costRows.map(h=><tr key={h.id}><td><strong>{h.name}</strong><small>{h.symbol}</small></td><td>{names[h.source]}<small>{[h.accountTag,h.account,h.partition_label].filter(Boolean).join(' · ')}</small></td><td className="num">{h.cost===null?'—':`${fmt(h.cost)} ${h.cost_currency||h.currency}`}</td><td><ProfitDisplay row={h} base={base} onEdit={onProfit}/></td><td><span className={'status '+(h.unrealized!==null?'success':'')}>{h.pnl_source?.startsWith('manual')?'手动 · 同步保留':h.pnl_source==='platform'?platformProfitLabel(h):h.unrealized===null?'待补充':'按成本计算'}</span><small className="cost-note">{h.cost_note}</small><button className="text-button" onClick={()=>getReconcileContext(h)?.action==='reduce'?setReducing(h):onEdit(h)}>{h.cost===null?'补录首次成本':'核对成本'}</button> <button className="text-button" onClick={()=>book.setDraft({holding:h})}>记一笔</button></td></tr>)}</tbody></table></div>:<Empty text="导入持仓后，可在持仓明细中补充剩余成本。"/>}
 </RealizedBook>
 {reducing&&<CostDialog h={reducing} post={api} modal={ClassicPnlDialog} onClose={()=>setReducing(null)} onSaved={(text,entry)=>{
   setReducing(null);if(entry)book.saved(entry);refresh();notify(text);
 }}/>}
 </section><div className="analysis-note"><ShieldCheck size={20}/><div><strong>关于盈亏口径</strong><p>每项持仓只计一次盈亏。手动设置优先于同步数据；手动成本价和手动盈亏金额会跨同步保留，数量变化时提示核对。参考收益率按盈亏 ÷（市值 − 盈亏）计算，不代表完整历史回报率，也不会写入成本。净资产变化不等于投资收益。</p></div></div></>;
}

function downloadCsv(rows:Row[],base:string){const columns=['symbol','name','source','category','risk','currency','exposure','liquidity','quantity','value','cost','base_value','base_cost','unrealized','unrealized_percent','pnl_source','pnl_amount','pnl_currency','pnl_rate_estimated','pnl_needs_review','cost_source','cost_currency','cost_note','as_of','price_as_of','valuation_kind','price_source'];const escape=csvCell;const content='\ufeff'+columns.join(',')+'\r\n'+rows.map(r=>columns.map(k=>escape((r as any)[k])).join(',')).join('\r\n');const url=URL.createObjectURL(new Blob([content],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download=`持仓_${base}_${new Date().toISOString().slice(0,10)}.csv`;a.click();URL.revokeObjectURL(url)}

createRoot(document.getElementById('root')!).render(<App/>);
