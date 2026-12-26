import {sourceNames} from './sourceNames.ts';
import type {Row} from './main';

export const categories:Record<string,string>={cash:'现金',stock:'真实股票',etf:'ETF',money_fund:'货币基金',bond_fund:'债券基金',mixed_fund:'混合基金',equity_fund:'股票基金',commodity_fund:'商品基金',crypto:'加密资产',stablecoin:'稳定币',other:'其他资产'};
export const risks:Record<string,string>={low:'低风险',medium:'中风险',high:'高风险',unclassified:'待分类'};
export const groupModes={category:'按资产类型',platform:'按平台',currency:'按计价币种',exposure:'按主要敞口',liquidity:'按资金配置',risk:'按风险程度'};
export type GroupMode=keyof typeof groupModes|`custom:${string}`;
export type CustomGroup={id:string;name:string};
export const customGroupId=(mode:GroupMode)=>mode.startsWith('custom:')?mode.slice(7):null;
export const availableGroupModes=(groups:CustomGroup[]=[]):Record<string,string>=>({...groupModes,...Object.fromEntries(groups.map(g=>['custom:'+g.id,'按'+g.name]))});
let platformNames:Record<string,string>={};
export function setPlatformNames(items:{id:string;name:string}[]){platformNames=Object.fromEntries(items.flatMap(p=>[[p.id,p.name],['custom.'+p.id,p.name]]));}
export const platform=(s:string)=>platformNames[s]||sourceNames[s]||'其他平台';

export function holdingLocation(h:Pick<Row,'symbol'|'source'|'account'|'accountTag'|'partition_label'>,names:Record<string,string>){
 const provider = h.accountTag || !h.account ? names[h.source] || platform(h.source) : '';
 return [h.accountTag,h.symbol,provider,h.account,h.partition_label].filter(Boolean).join(' · ');
}

function builtinLabel(h:Row,mode:GroupMode):string{
 if(mode==='platform')return platform(h.source);
 if(mode==='currency')return h.currency;
 if(mode==='exposure')return h.exposure_label||'待确认';
 if(mode==='risk')return risks[h.risk]||'待分类';
 if(mode==='liquidity')return ['cash','cash_equivalent'].includes(h.liquidity)?'现金 / 现金等价物':h.risk==='unclassified'?'待分类':(risks[h.risk]||'待分类')+'投资';
 return categories[h.category]||'其他资产';
}

type Bucket={key:string;label:string};
/** Custom labels may collide or be renamed: identities always use tag IDs. */
export function groupBucket(h:Row,mode:GroupMode):Bucket{
 const groupId=customGroupId(mode);
 if(groupId!==null){
  const tags=(h.custom_tags||[]).filter(t=>t.group_id===groupId).sort((a,b)=>a.id.localeCompare(b.id));
  if(!tags.length)return {key:'untagged',label:'不在分类中'};
  const names=tags.map(t=>t.name).sort((a,b)=>a.localeCompare(b,'zh-CN'));
  // Overlapping labels form their own bucket so allocation always adds to 100%.
  return {key:'tags:'+JSON.stringify(tags.map(t=>t.id)),label:tags.length>1?names.join(' + ')+'（多标签）':names[0]==='不在分类中'?'不在分类中（标签）':names[0]};
 }
 const label=builtinLabel(h,mode);
 return {key:label,label};
}
export const groupLabel=(h:Row,mode:GroupMode)=>groupBucket(h,mode).label;

export const valued=(h:Row)=>!h.excluded&&h.base_value!=null&&Number.isFinite(Number(h.base_value));
export const holdingTotal=(rows:Row[])=>rows.reduce((sum,h)=>sum+(valued(h)?Number(h.base_value):0),0);
export function selectAllocation(rows:Row[],mode:GroupMode,selection:string|null){
 return selection===null?rows:rows.filter(h=>groupBucket(h,mode).key===selection);
}
export const detailTitle=(mode:GroupMode,selection:string|null,groups:CustomGroup[]=[])=>selection?(mode==='liquidity'?selection.replace(/风险投资$/,'风险'):selection)+'明细':(availableGroupModes(groups)[mode]||'按自定义分类')+'明细';

export type HoldingBranch={key:string;label:string;rows:Row[];value:number;pending:number;children:HoldingBranch[]};
function branches(rows:Row[],bucket:(h:Row)=>Bucket|string):HoldingBranch[]{
 const groups=new Map<string,{label:string;rows:Row[]}>();
 for(const h of rows){const result=bucket(h),{key,label}=typeof result==='string'?{key:result,label:result}:result;
  const entry=groups.get(key)||{label,rows:[]};entry.rows.push(h);groups.set(key,entry)}
 return [...groups].map(([key,{label,rows:items}])=>({key,label,rows:[...items].sort((a,b)=>Number(b.base_value||0)-Number(a.base_value||0)),value:holdingTotal(items),pending:items.filter(h=>!h.excluded&&!valued(h)).length,children:[]}))
  .sort((a,b)=>b.value-a.value||a.label.localeCompare(b.label,'zh-CN'));
}
export function allocationGroups(rows:Row[],mode:GroupMode):HoldingBranch[]{
 return branches(rows.filter(h=>!h.excluded&&!h.hidden_by_default),h=>groupBucket(h,mode));
}
export function holdingsTree(rows:Row[],mode:GroupMode):HoldingBranch[]{
 return branches(rows.filter(h=>!h.hidden_by_default),h=>groupBucket(h,mode)).map(branch=>({...branch,
  children:mode==='platform'?[]:branches(branch.rows,h=>platform(h.source))}));
}

const escape=(s:string)=>s.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]!));
const fmt=(n:number,digits=2)=>n.toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits});

/** ECharts expects chart-local coordinates, but a long tooltip must fit the viewport. */
export function tooltipPosition(point:number[],size:number[],origin:{left:number;top:number},viewport:number[]){
 const x=origin.left+point[0],y=origin.top+point[1],gap=16,margin=12;
 const preferredX=x+gap+size[0]<=viewport[0]-margin?x+gap:x-size[0]-gap;
 const preferredY=y+gap+size[1]<=viewport[1]-margin?y+gap:y-size[1]-gap;
 return [Math.max(margin,Math.min(preferredX,viewport[0]-size[0]-margin))-origin.left,
  Math.max(margin,Math.min(preferredY,viewport[1]-size[1]-margin))-origin.top];
}

/** Avoid ECharts' animated translate3d layer: it resamples small text while moving. */
export const allocationTooltipPresentation = {
 className:'allocation-tooltip-layer', renderMode:'html' as const,
 transitionDuration:0, displayTransition:false,
};

export function positionAllocationTooltip(point:number[],size:number[],origin:{left:number;top:number},viewport:number[],dom:HTMLElement,pixelRatio=1){
 const position=tooltipPosition(point,size,origin,viewport);
 placeAllocationTooltip([position[0]+origin.left,position[1]+origin.top],size,viewport,dom,pixelRatio);
 return position;
}

export function placeAllocationTooltip(position:number[],size:number[],viewport:number[],dom:HTMLElement,pixelRatio:number){
 const ratio=Number.isFinite(pixelRatio)&&pixelRatio>0?pixelRatio:1;
 // Fixed positioning uses viewport coordinates, including when the page is scrolled.
 const snap=(value:number,extent:number,limit:number)=>{
  const min=Math.ceil(12*ratio),max=Math.max(min,Math.floor((limit-extent-12)*ratio));
  return Math.max(min,Math.min(Math.round(value*ratio),max))/ratio;
 };
 dom.style.setProperty('--allocation-tooltip-x',`${snap(position[0],size[0],viewport[0])}px`);
 dom.style.setProperty('--allocation-tooltip-y',`${snap(position[1],size[1],viewport[1])}px`);
}

/** ECharts HTML tooltip: escape imported labels and keep the denominator explicit. */
export function allocationTooltip(label:string,rows:Row[],base:string,gross:number,chartTotal:number):string{
 const included=rows.filter(h=>!h.excluded&&!h.hidden_by_default),sum=holdingTotal(included);
 const items=branches(included,h=>h.instrument_id||h.symbol);
 return `<div class="allocation-tooltip"><div class="allocation-tooltip-head"><strong>${escape(label)}</strong><span>${fmt(sum)} ${escape(base)}</span></div>`+
  `<p>占图表范围 ${chartTotal>0?fmt(sum/chartTotal*100,1):'—'}% · ${included.length} 项持仓</p>`+
  `<div class="allocation-tooltip-scroll"><table><thead><tr><th>标的 / 平台</th><th>市值 · ${escape(base)}</th><th>组内占比</th><th>占总资产</th></tr></thead><tbody>`+
  items.map(item=>{
   const h=item.rows[0],symbol=h.symbol,name=h.name===symbol?symbol:`${h.name} · ${symbol}`;
   const known=item.rows.some(valued);
   const share=(total:number)=>known&&total>0?fmt(item.value/total*100,1)+'%':'—';
   return `<tr><td><strong>${escape(name)}</strong><small>${escape([...new Set(item.rows.map(h=>platform(h.source)))].join(' / '))}</small></td>`+
    `<td>${known?fmt(item.value):'待估值'}${known&&item.pending?`<small>另有 ${item.pending} 项待估值</small>`:''}</td><td>${share(sum)}</td><td>${share(gross)}</td></tr>`;
  }).join('')+`</tbody></table></div><p>组内占比按本组已估值市值计算。占总资产按全部已估值资产计算，含列表隐藏的小额持仓。</p></div>`;
}
