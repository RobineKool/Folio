// Read-only names for pre-connector records. Active connectors use their signed
// scope titles and the platform catalog, never an adapter dispatch table.
export const historicalNames:Record<string,string> = {usmart: '盈立 SG', licaitong: '微信理财通', binance_costs: '币安 · 成本核对', binance_spot: '币安 · 现货', binance_earn: '币安 · Earn', binance_funding: '币安 · 资金钱包', binance_stocks: '币安 · 真实美股', manual: '其他平台', cash: '场外现金', usmart_desktop: '盈立 SG · 美股账户同步', usmart_desktop_cash: '盈立 SG · 现金账户同步', usmart_mail: '盈立 · 邮箱', licaitong_mail: '理财通 · 资产证明邮箱', licaitong_web: '理财通 · 网页市值', fx: 'ECB 汇率'};
const historicalPartitions:Record<string,string> = {fund:'资金账户',unified:'统一交易账户',earn_flexible:'活期理财',earn_onchain:'链上质押',desktop_us_stocks:'旧版桌面读取',desktop_us_equities:'桌面美股',desktop_usd_cash:'桌面美元现金'};
export const archivedCostLabels = {binance_ledger:'已核对历史流水'};
export const archivedBackupLabels = {cost_binance_basis:'历史成本基线'};
export type HistoricalConnection = 'binance'|'licaitong_web'|'usmart_desktop_cash';
export const historicalProvider=(source:string,method:string)=>source==='licaitong'&&method==='web'?'理财通':'来源';
export const historicalPlatform=(source:string)=>source==='binance'||source.startsWith('binance_')?'币安':
  ['usmart','licaitong','cash','manual'].includes(source)?historicalNames[source]:'其他平台';
export const historicalPlatformId=(id:string)=>['org.folio.binance','org.folio.usmart','org.folio.licaitong'].includes(id)?id.slice(10):id;

export function archivedPartition(row: {partition_id?: string; protocol?: number; platform_id?: string; source: string}) {
  const key = row.partition_id;
  if (!key) return '';
  const archived = row.protocol === 1 || row.protocol === 2;
  const platform = row.platform_id || row.source.replace(/^custom\./, '');
  const trading = archived && platform === 'org.folio.bybit.accounts' && ['fund','unified','earn_flexible','earn_onchain'].includes(key);
  const desktop = ((archived && platform === 'org.folio.usmart') || (!row.protocol && row.source === 'usmart')) && key.startsWith('desktop_');
  return ((trading || desktop) && historicalPartitions[key]) || key;
}
