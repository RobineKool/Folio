export function PositionPermissions({manifest,method,scopes}:{manifest:any;method?:string;scopes?:string[]}){
 const methods=method?[manifest.methods[method]]:Object.values(manifest.methods);
 return <>{methods.flatMap((definition:any)=>Object.entries(definition.proof?.scopes||{}).filter(([scope,rule]:[string,any])=>rule.positions&&(!scopes||scopes.includes(scope))).map(([scope,rule]:[string,any])=>{
  const history=definition.proof.operations[rule.positions.operation];
  return <section className="notice" key={scope}><div><strong>{manifest.scopes[scope].label} · 从基线重建持仓</strong>
   <p>读取你确认的完整基线之后、此次查询开始之前的全部成交，每个时间窗最长 {history.windows.seconds/86400} 天，逐页核对并重复读取。以成交编号的最新修订重建数量，窗口边界重复项只计一次。</p>
   <p>发生后续成交的资产，剩余成本显示未知；没有后续成交的资产保留你确认的已知成本。拆股、转入转出等非成交变化仍需重新核对完整基线。读取失败或无法解释的负持仓会保留原有持仓。</p>
   {rule.positions.quote&&<p>持仓独立核对完成后，仅在行情设置中开启“同步时获取来源报价”时，本机才会按已核验的股票代码读取买卖报价，只发送代码，不发送数量或成本。以买卖中价估值，时间为读取时间。关闭询价或报价失败仍保留数量，价格和市值显示未知。公开行情由其他开关控制。</p>}
  </div></section>;
 }))}</>;
}
