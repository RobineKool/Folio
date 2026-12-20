import {partitionParts} from './partitionProjection';
import {useLayoutEffect,useRef,useState, type CSSProperties, type ReactNode} from 'react';
import {ArrowDownToLine, CircleHelp, LayoutGrid, List, Settings2} from 'lucide-react';
import {AssetIcon, assetAccent} from './AssetIcon';
import {BookmarkTags} from './CustomTags';
import {priceKinds} from './PortfolioTools';
import {ProfitDisplay} from './ProfitDisplay';
import type {Row} from './main';
import {holdingLocation, holdingsTree, type GroupMode, type HoldingBranch, type CustomGroup} from './portfolioGrouping';
import {GroupOptions} from './GroupOptions';
import './holdings.css';
import {useAssetDisposal} from './useAssetDisposal';
import type {CleanupServices} from './AssetCleanup';

const fmt=(n:string|number|null|undefined,digits=2)=>n==null?'—':Number(n).toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits});
const fullDate=(s:string)=>new Date(s).toLocaleDateString('zh-CN');
const age=(s:string)=>Math.floor((Date.now()-new Date(s).getTime())/86400000);
const quantity=(h:Row)=>h.quantity===null?'未知':fmt(h.quantity,Math.min(8,(h.quantity.split('.')[1]||'').length));
const canHavePnl=(h:Row)=>h.category!=='cash'&&!h.symbol.startsWith('ROUNDING')&&!h.excluded;
function priceDate(h:Row){
 if(!h.price_as_of)return '';
 return h.valuation_kind==='nav'?fullDate(h.price_as_of):new Date(h.price_as_of).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
}
function Pnl({row:h,base,onEdit,onProfit}:{row:Row;base:string;onEdit:(h:Row)=>void;onProfit?:(h:Row)=>void}){
 if(!canHavePnl(h))return <div className="holding-pnl unavailable"><span>{h.excluded?'重复记录 · 未计入合计':h.category==='cash'?'现金余额':'账户舍入调整'}</span><strong>不计算盈亏</strong></div>;
 return <div className="holding-pnl-stack"><ProfitDisplay row={h} base={base} onEdit={onProfit}/><button className="text-button profit-cost-button" onClick={()=>onEdit(h)} aria-label={(h.cost==null?'补充成本 ':'修改成本 ')+h.symbol}>{h.cost==null?'补充成本':'修改成本'}{h.cost==null&&<small> · 成本未知</small>}</button></div>;
}

type Props={cleanup?:CleanupServices;motion?:boolean;onProfit?:(h:Row)=>void;customGroups?:CustomGroup[];activeTag?:string;onCost?:(h:Row)=>void;onTags?:(h:Row)=>void;onTagFilter?:(id:string)=>void;group?:GroupMode;onGroupChange?:(group:GroupMode)=>void;title?:string;selection?:string|null;onClearSelection?:()=>void;gross?:number;rows:Row[];base:string;caption:string;names:Record<string,string>;categories:Record<string,string>;risks:Record<string,string>;onEdit:(h:Row)=>void;onValue:(h:Row)=>void;onExport:()=>void};
export function HoldingsSection({cleanup,motion=true,onProfit,rows,base,caption,names,categories,risks,onEdit,onValue,onExport,onCost,onTags,onTagFilter,activeTag,customGroups=[],group='category',onGroupChange,title='持仓明细',selection,onClearSelection,gross=0}:Props){
 const [view,setView]=useState<'cards'|'table'>(()=>{try{return localStorage.getItem('folio-holdings-view')==='table'?'table':'cards'}catch{return 'cards'}});
 const choose=(next:'cards'|'table')=>{setView(next);try{localStorage.setItem('folio-holdings-view',next)}catch{/* View still works without storage. */}};
 const section=useRef<HTMLElement>(null);
 useLayoutEffect(()=>{
  const panel=section.current;
  if(view!=='table'||!panel)return;
  const tables=panel.querySelectorAll('tbody');
  let frame=0;
  function alignRows(){
   if(!panel)return;
   panel.style.removeProperty('--holding-row-height');
   let height=0;
   for(const body of tables)for(const row of body.rows)height=Math.max(height,row.getBoundingClientRect().height);
   if(height)panel.style.setProperty('--holding-row-height',Math.ceil(height)+'px');
  }
  alignRows();
  const observer=new ResizeObserver(()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(alignRows)});
  tables.forEach(body=>observer.observe(body));
  return ()=>{observer.disconnect();cancelAnimationFrame(frame);panel.style.removeProperty('--holding-row-height')};
 },[view,rows,group,base,onProfit]);
 const tree=holdingsTree(rows,group);
 const disposal=useAssetDisposal(cleanup,motion);
 const tag=(h:Row)=><span className={'tag '+h.risk}><span/>{risks[h.risk]}</span>;
 const valuation=(h:Row)=><>{h.excluded?'未计入合计':priceKinds[h.valuation_kind]}{priceDate(h)?' · '+priceDate(h):''}{h.price_stale?' · 较旧':''}</>;
 const renderLeaves=(sorted:Row[])=>view==='cards'?<div className="holding-grid">{sorted.map((h,i)=><article className={'holding-card risk-'+h.risk+' '+(h.excluded?'is-excluded ':'')+(disposal.removing.includes(h.id)?'asset-removing':'')} {...disposal.bindings(h.name,partitionParts(h))} key={h.id} data-risk={h.risk} aria-label={h.name+' · '+holdingLocation(h,names)} style={{'--asset-accent':assetAccent(h),'--entry-delay':`${Math.min(i,8)*35}ms`} as CSSProperties}>
   <div className="holding-watermark" aria-hidden="true"><AssetIcon asset={h}/></div>
   <header className="holding-card-head">{disposal.grip(h.name,partitionParts(h))}<AssetIcon asset={h}/><div className="holding-identity"><h3>{h.name}</h3><p>{holdingLocation(h,names)}</p></div><button className="icon-button" aria-label={'编辑 '+h.symbol} title="调整分类与成本" onClick={()=>onEdit(h)}><Settings2 size={16}/></button></header>
   <div className="holding-tags"><span>{categories[h.category]}</span>{tag(h)}{h.excluded&&<span>重复记录</span>}</div>
   <BookmarkTags row={h} onEdit={onTags} onFilter={onTagFilter} activeTag={activeTag}/>
   <div className="holding-value"><span>当前市值 <small>{base}</small></span><button onClick={()=>onValue(h)} aria-label={'查看估值依据 '+h.symbol}>{h.excluded?'—':fmt(h.base_value)}<CircleHelp size={14}/></button>{h.currency!==base&&<small>{fmt(h.value)} {h.currency}</small>}</div>
   <div className="holding-position"><div><span>持有数量</span><strong>{quantity(h)}</strong></div><div><span>总仓位占比</span><strong>{h.weight==null?'—':fmt(h.weight,1)+'%'}</strong></div></div>
   <div className="holding-weight" aria-hidden="true"><i style={{width:`${Math.min(100,Math.max(0,Number(h.weight||0)))}%`}}/></div>
   <Pnl onProfit={onProfit} row={h} base={base} onEdit={onCost||onEdit}/>
   <footer className="holding-card-foot"><span className={h.valuation_kind==='estimate'?'estimate-label':''}>{valuation(h)}</span><span className={age(h.as_of)>3?'stale':''}>{h.method==='web'?'网页读取于':h.method==='desktop'?'桌面读取于':'持仓截至'} {fullDate(h.as_of)}</span></footer>
  </article>)}</div>:<div className="table-wrap"><table><colgroup>{[18,8,8,10,13,17,9,12,5].map((width,i)=><col key={i} style={{width:width+'%'}}/>)}</colgroup><thead><tr><th>标的 / 账户 / 来源范围</th><th>类型 / 风险</th><th>币种 / 敞口</th><th className="num">持有数量</th><th className="num">市值 · {base}</th><th>收益 / 盈亏（币种见金额）</th><th className="num">总仓位占比</th><th>持仓 / 读取日期</th><th><span className="sr-only">操作</span></th></tr></thead><tbody>{sorted.map(h=><tr className={'holding-row risk-'+h.risk+(disposal.removing.includes(h.id)?' asset-removing':'')} {...disposal.bindings(h.name,partitionParts(h))} data-risk={h.risk} key={h.id} style={{'--asset-accent':assetAccent(h)} as CSSProperties}>
   <td className="holding-name-cell"><span className="row-watermark" aria-hidden="true">{h.symbol.replace(/^EQ_/, '')}</span><div className="asset-cell">{disposal.grip(h.name,partitionParts(h))}<AssetIcon asset={h}/><div><strong>{h.name}</strong><small>{holdingLocation(h,names)}</small></div></div><BookmarkTags row={h} onEdit={onTags} onFilter={onTagFilter} activeTag={activeTag}/></td>
   <td>{categories[h.category]}<small>{tag(h)}</small></td><td><strong>{h.currency}</strong><small>{h.exposure_label}</small><small>{h.liquidity!=='investment'?h.liquidity_label:''}</small></td>
   <td className="num">{quantity(h)}</td><td className="num"><button className="valuation-link" onClick={()=>onValue(h)} title="查看价格、估算与风险依据">{h.excluded?'重复记录':fmt(h.base_value)}<CircleHelp size={12}/></button><small className={h.valuation_kind==='estimate'?'estimate-label':''}>{valuation(h)}</small>{h.currency!==base&&<small>{fmt(h.value)} {h.currency}</small>}</td>
   <td><Pnl onProfit={onProfit} row={h} base={base} onEdit={onCost||onEdit}/></td><td className="num">{h.weight==null?'—':fmt(h.weight,1)+'%'}<div className="weight-track"><i style={{width:`${Number(h.weight||0)}%`}}/></div></td><td>{['web','desktop'].includes(h.method)&&<small>{h.method==='desktop'?'桌面读取':'网页读取'}</small>}<span className={age(h.as_of)>3?'stale':''}>{fullDate(h.as_of)}</span><small>{age(h.as_of)>3?`${age(h.as_of)} 天前`:'最近更新'}</small></td><td><button className="icon-button" title="调整分类与成本" aria-label={'编辑 '+h.symbol} onClick={()=>onEdit(h)}><Settings2 size={16}/></button></td>
  </tr>)}</tbody></table></div>;
 return <section ref={section} className={'panel holdings-panel holdings-'+view+(disposal.dragging?' holdings-dragging':'')} aria-label="持仓明细" id="holdings-detail">
  <div className="section-head"><div><span className="panel-kicker">YOUR HOLDINGS</span><h2>{title} <span className="count">{rows.length}</span></h2><p>{caption}</p>{selection&&<button className="selection-clear" onClick={onClearSelection}>当前：{selection} · 清除图表筛选</button>}</div><div className="holdings-actions">{disposal.toolbar}
   {onGroupChange&&<select className="group-select" aria-label="明细分组" value={group} onChange={e=>onGroupChange(e.target.value as GroupMode)}><GroupOptions groups={customGroups}/></select>}
   <div className="view-switch" role="group" aria-label="持仓显示方式"><button aria-label="卡片视图" aria-pressed={view==='cards'} onClick={()=>choose('cards')}><LayoutGrid size={15}/>卡片</button><button aria-label="列表视图" aria-pressed={view==='table'} onClick={()=>choose('table')}><List size={15}/>列表</button></div>
   <button className="text-button" onClick={onExport} disabled={!rows.length}><ArrowDownToLine size={15}/>导出 CSV</button>
  </div></div>
  {disposal.feedback}
  {rows.length===0?<div className="empty">还没有符合条件的持仓。</div>:<div className="holdings-tree" aria-label={title+'分组'}>{tree.map(branch=><HoldingNode key={group+':'+branch.key} branch={branch} base={base} gross={gross} disposal={disposal}>
   {branch.children.length?<div className="platform-branches">{branch.children.map(child=><HoldingNode key={child.key} branch={child} base={base} gross={gross} disposal={disposal} dragLabel={branch.label+' · '+child.label} nested>{renderLeaves(child.rows)}</HoldingNode>)}</div>:renderLeaves(branch.rows)}
  </HoldingNode>)}</div>}
  <div className="risk-color-key" aria-label="节点背景风险说明">节点底色：{Object.entries(risks).map(([key,label])=><span key={key} className={'risk-'+key}><i/>{label}</span>)}<small>背景表示风险，盈亏文字颜色表示涨跌</small></div>
  <div className="holdings-note">每项持仓只计一次盈亏。优先采用手动设置，其次采用已核对的来源盈亏，其余按市值减成本计算。参考收益率以市值减盈亏为基数；缺失数据保留未知。</div>
  {disposal.overlay}
 </section>;
}

function HoldingNode({branch,base,gross,disposal,dragLabel=branch.label,nested=false,children}:{branch:HoldingBranch;base:string;gross:number;disposal:ReturnType<typeof useAssetDisposal>;dragLabel?:string;nested?:boolean;children:ReactNode}){
 const [open,setOpen]=useState(true);
 const [interacted,setInteracted]=useState(false);
 return <details className={'holding-branch '+(nested?'platform-branch':'root-branch')} open={open} data-interacted={interacted||undefined} onToggle={e=>setOpen(e.currentTarget.open)}>
  <summary {...disposal.bindings(dragLabel,branch.rows.flatMap(partitionParts))} className={branch.rows.every(h=>disposal.removing.includes(h.id))?'asset-removing':undefined} onClick={()=>setInteracted(true)}>{disposal.grip(dragLabel,branch.rows.flatMap(partitionParts))}<span className="branch-chevron" aria-hidden="true">›</span><strong>{branch.label}</strong><span className="branch-count">{branch.rows.length} 项</span><span className="branch-value">{branch.pending?'已估值 ':''}{fmt(branch.value)} <small>{base}</small></span><span className="branch-share">{gross>0?fmt(branch.value/gross*100,1)+'% 总资产':'—'}</span>{branch.pending>0&&<span className="branch-pending">{branch.pending} 项待估值</span>}</summary>
  <div className="branch-content">{children}</div>
 </details>;
}
