import {categories} from './portfolioGrouping';

const markets:Record<string,string>={us_stock:'美股',crypto:'加密市场',cn_fund:'中国基金',cash:'现金'};
export const instrumentLabel=(instrument:any)=>`${categories[instrument.category]||instrument.category||'其他资产'} · ${markets[instrument.market]||'来源专用标的'} · ${instrument.currency||'USD'}`;

export function InstrumentPermissions({manifest,method,scopes}:{manifest:any;method?:string;scopes?:string[]}){
 const methods=Object.entries(manifest.methods).filter(([id,m]:[string,any])=>(!method||id===method)&&m.proof?.kind==='http_portfolio');
 return <>{methods.flatMap(([id,m]:[string,any])=>(scopes||m.scopes).filter((scope:string)=>m.scopes.includes(scope)).map((scope:string)=>{
  const rule=m.proof.scopes[scope],exact=Object.entries(rule.instruments||{}),prefixes=rule.instrument_prefixes||[];
  if(!exact.length&&!prefixes.length)return null;
  return <section className="notice" key={`${id}:${scope}`}><div style={{minWidth:0,width:'100%',overflowWrap:'anywhere'}}><strong>标的识别：{manifest.scopes[scope].label}</strong>
   <p>按发布者提供的规则识别代码及资产类型，优先精确代码，再按最长前缀匹配。保留来源代码和数量，不会换算数量或推算价格、收益及成本。专用前缀格式不符时保留待核对，不转用更宽泛的规则。</p>
   {!!rule.include_markets?.length&&<p>本范围仅同步：{rule.include_markets.map((v:string)=>markets[v]||v).join('、')}。其他资产由 Folio 在本机核对。适配包只会收到本次所选范围的余额明细。</p>}
   {!!rule.exclude_markets?.length&&<p>本范围不含：{rule.exclude_markets.map((v:string)=>markets[v]||v).join('、')}。未选范围的余额明细不会交给适配包，已有持仓将保留。</p>}
   {rule.quote&&<p>数量独立核验后，仅在行情设置中开启“同步时获取来源报价”时，本机才会按已核验的{rule.quote.market==='us_stock'?'股票':'标的'}代码读取来源买卖报价，只发送代码，不发送数量或成本。以买卖中价估值，时间为读取时间。关闭询价或报价失败仍保留数量，价格和市值显示未知。公开行情由其他开关控制。</p>}
   {!!exact.length&&<details><summary>查看 {exact.length} 项精确代码映射（优先匹配）</summary><ul>{exact.map(([code,instrument]:[string,any])=><li key={code}>{code} → {instrument.symbol||code} · {instrumentLabel(instrument)}</li>)}</ul></details>}
   {prefixes.map((p:any,i:number)=><div key={i}><p>{p.prefix?`前缀“${p.prefix}”`:'符合下列条件的代码'} → {instrumentLabel(p)}；{p.strip_prefix?'移除前缀后作为标的代码。':'保留完整代码。'}</p><details><summary>查看匹配条件</summary><p>代码长度：{p.min_length??1}–{p.max_length??80}；首字符：{p.first_characters}；全部允许字符：{p.characters}。</p></details></div>)}
  </div></section>;
 }))}</>;
}
