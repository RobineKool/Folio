import {BookOpenCheck, Calculator, CircleHelp, CircleMinus, CircleSlash, ClipboardCheck, History, ListFilter} from 'lucide-react';
import type {LucideIcon} from 'lucide-react';
import './sync-data-summary.css';
import type {SyncDataScope} from './syncData.ts';
export type {SyncDataScope} from './syncData.ts';
export {syncDataScopes} from './syncData.ts';
type Capability = {label: string; icon: LucideIcon; tone: string};
const unknown: Capability = {label: '未明确', icon: CircleHelp, tone: 'neutral'};
const capabilities = new Map<string, Capability>([
 ['source', {label: '可读取', icon: BookOpenCheck, tone: 'readable'}],
 ['partial', {label: '部分项目可读取', icon: ListFilter, tone: 'partial'}],
 ['calculated', {label: '有条件推算', icon: Calculator, tone: 'conditional'}],
 ['activity', {label: '有流水，需核对', icon: ClipboardCheck, tone: 'conditional'}],
 ['confirmed_baseline', {label: '仅沿用已确认基线', icon: History, tone: 'conditional'}],
 ['none', {label: '不提供', icon: CircleMinus, tone: 'neutral'}],
 ['not_applicable', {label: '不适用', icon: CircleSlash, tone: 'neutral'}],
]);

function CapabilityBadge({field, state}: {field: string; state: string}) {
 const {label, icon: Icon, tone} = capabilities.get(state) ?? unknown;
 return <span className={'sync-capability tone-' + tone}>
  <Icon size={14} aria-hidden="true"/>
  <span>{field}：{label}</span>
 </span>;
}
export function SyncDataSummary({items,compact=false}:{items:SyncDataScope[];compact?:boolean}){
 if(!items.length)return null;
 if(items.some(item=>item.cost==='restart_required'||item.pnl==='restart_required'))return <section className="sync-data-summary sync-data-refresh" role="status"><strong>同步能力信息待更新</strong><p>页面已更新，后台尚未加载能力信息。请从系统托盘退出持仓簿，再重新启动并刷新页面；网页进度小窗也需要新版后台。</p></section>;
 return <section className={'sync-data-summary'+(compact?' is-compact':'')} aria-label="本次可同步的数据">
  <strong>本次可同步的数据</strong>
  <ul>{items.map(item=><li key={item.scope}>
   <b>{item.label}</b>
   <CapabilityBadge field="成本" state={item.cost}/>
   <CapabilityBadge field="来源收益" state={item.pnl}/>
   {!compact&&item.notes.map(note=><small key={note}>{note}</small>)}
  </li>)}</ul>
  <p>持仓浮盈可由有效市值减去剩余成本计算；来源收益是平台直接报告的收益，口径可能不同。实际字段以预览为准，缺失保持未知。</p>
 </section>;
}
