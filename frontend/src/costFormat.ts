export const money=(value:string|number|null,digits=2)=>value==null?'—':Number(value).toLocaleString('zh-CN',{maximumFractionDigits:digits,minimumFractionDigits:digits});
export const when=(stamp:number|string)=>new Date(stamp).toLocaleString('zh-CN',{hour12:false});

type CostEvidence = {
  providers?: {statement: string[], carry: string[]},
  history?: {statement: boolean, carry: boolean},
  statement_known: number,
  carry: unknown[]
};

export function costFeatures(data: CostEvidence | null) {
  return {
    statement: !!(data?.providers?.statement.length || data?.history?.statement || data?.statement_known),
    carry: !!(data?.providers?.carry.length || data?.history?.carry || data?.carry.length)
  };
}
