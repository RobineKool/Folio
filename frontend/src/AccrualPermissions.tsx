export function AccrualPermissions({manifest,method,scopes}:{manifest:any;method?:string;scopes?:string[]}){
 return <>{Object.entries(manifest.methods).filter(([id,m]:[string,any])=>(!method||id===method)&&m.proof?.kind==='http_portfolio').flatMap(([id,m]:[string,any])=>{
  const required=new Set((scopes||m.scopes).filter((s:string)=>m.scopes.includes(s)).flatMap((s:string)=>m.proof.scopes[s].evidence));
  return Object.entries(m.proof.operations||{}).filter(([name,rule]:[string,any])=>required.has(name)&&rule.accruals?.length).map(([name,rule]:[string,any])=><section className="notice" key={`${id}:${name}`}><div>
   <strong>累计收益与持仓增长核对</strong><p>允许同一产品的来源数量随累计收益增长；两项增量必须精确相等，其他内容和产品集合保持一致。数量或计数器减少、产品变化或无法对平时停止。此规则不推算成本。</p>
   <details><summary>查看发布者声明的来源字段</summary><ul>{rule.accruals.map((pair:any,i:number)=><li key={i}>{pair.quantity} 的增长 = {pair.counter} 的增长</li>)}</ul></details>
  </div></section>);
 })}</>;
}
