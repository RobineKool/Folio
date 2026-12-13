export function ActivityPermissions({manifest,method,scopes}:{manifest:any;method?:string;scopes?:string[]}){
 const methods=method?[manifest.methods[method]]:Object.values(manifest.methods);
 return <>{methods.filter((definition:any)=>definition.proof?.activity&&(!scopes||definition.proof.activity.scopes.some((scope:string)=>scopes.includes(scope)))).map((definition:any,i:number)=>{
  const activity=definition.proof.activity;
  return <section className="notice" key={i}><div><strong>流水与费用核对</strong>
   <p>读取最近 {activity.lookback_days??89} 天的活动记录，用于{activity.scopes.map((scope:string)=>manifest.scopes[scope].label).join('、')}的合并成本核对。逐页检查并重复读取全部声明来源，核对账户和时间范围。</p>
   <p>缺少费用或成交金额时保留未知，不补为零。活动记录不会替你确认成本基线；首次本金和历史缺口仍需核对。</p>
   {activity.costs&&<p>成本池：{activity.costs.label} · {activity.quote_asset}。首次成本须单独确认；后续仅在账户、授权、凭证、完整流水和数量连续时续算。人工成本优先，未知费用、来源缺口或过期基线会暂停自动成本。</p>}
   {activity.costs?.temporal&&<p>流水截止点使用两次完整余额观察的宿主时间；共同历史必须一致。两次观察间只允许独立累计计数器能够核对的同产品零现金收益增长；买卖或划转等变化会停止本次读取，待账户活动稳定后重试。</p>}
   {activity.sources.some((source:any)=>definition.proof.operations?.[source.operation]?.for_each)&&<p>成交查询由本次已读取的持仓和完整交易目录派生，最多按声明上限逐个查询。目录中缺少对应交易对时保留查询缺口，不将缺口当作没有成交。</p>}
   {activity.sources.some((source:any)=>definition.proof.operations?.[source.operation]?.split_windows)&&<p>来源报告仍有记录时，会继续拆分时间范围并核对全部子区间；达到请求或时间上限会停止，本次不会保存部分结果。</p>}
   <ul>{activity.sources.map((source:any)=><li key={source.namespace}>{manifest.operations[source.operation].purpose} · {source.fees===null||source.fees===undefined?'费用未知':source.fees.length?'核对来源费用':'发布者声明此类活动无费用'}</li>)}</ul>
  </div></section>;
 })}</>;
}
