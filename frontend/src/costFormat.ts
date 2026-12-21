export const money=(value:string|number|null,digits=2)=>value==null?'—':Number(value).toLocaleString('zh-CN',{maximumFractionDigits:digits,minimumFractionDigits:digits});
export const when=(stamp:number|string)=>new Date(stamp).toLocaleString('zh-CN',{hour12:false});
