export function ActivityPreview({activity}:{activity:any}){
 const missingFees=activity.events.filter((event:any)=>event.fees===null).length;
 const missingAmounts=activity.events.filter((event:any)=>['buy','sell'].includes(event.kind)&&event.amount===null).length;
 const unavailable=[...new Set<string>(activity.sources.flatMap((source:any)=>(source.queries?.unavailable||[]).map((item:any)=>item.asset)))];
 return <section className="notice"><div><strong>历史流水核对</strong>
  <p>已读取并核对 {activity.events.length} 条活动，范围：{new Date(activity.window.start).toLocaleString()} 至 {new Date(activity.window.end).toLocaleString()}。这些记录用于后续成本核对，保存持仓不会替你确认本金。</p>
  {!!missingFees&&<p>其中 {missingFees} 条活动的费用未知，不能按零费用续算。</p>}
  {!!missingAmounts&&<p>其中 {missingAmounts} 条成交的结算金额未知。</p>}
  {!!unavailable.length&&<p>缺少对应交易对，仍需核对的资产：{unavailable.join('、')}。不能将查询缺口当作没有成交。</p>}
 </div></section>;
}
