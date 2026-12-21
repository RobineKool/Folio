type Choice = {id: string, name: string};
type Settings = {sources?: Record<string, string>, allow_yahoo: boolean};
type Catalog = {sources?: Record<string, Choice[]>, selected?: Record<string, string>};

const labels: Record<string, string> = {us_stock:'美股行情', cn_fund:'基金净值', crypto:'加密资产行情'};

export function QuoteSources<T extends Settings>({status, config, onChange, classic = false}: {
  status: Catalog, config: T, onChange: (next: T) => void, classic?: boolean
}) {
  function choose(market: string, id: string) {
    const sources = {...config.sources, [market]: id};
    onChange({...config, sources});
  }
  return <>
    <div className={classic ? 'form-grid' : 'am-grid2'}>
      {Object.entries(status.sources ?? {}).map(([market, choices]) => {
        const label = labels[market] || market;
        const field = <select aria-label={label} value={config.sources?.[market] ?? status.selected?.[market] ?? 'off'}
          onChange={e => choose(market, e.target.value)}>
          {choices.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          <option value="off">关闭 · 保留上次价格</option>
        </select>;
        return classic ? <label key={market} className="field">{label}{field}</label>
          : <label key={market} className="fld"><span>{label}</span>{field}</label>;
      })}
    </div>
    <p className={classic ? 'help' : 'am-sub'}>公开行情独立于账户同步，只查询获准标的和参考指数。切换来源后，下次更新使用新来源。仅提供现价的来源会保留已有风险记录。</p>
  </>;
}
