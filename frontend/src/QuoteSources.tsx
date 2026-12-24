type Choice = {id: string, name: string};
type MarketMeta = {id: string, label: string, kind?: string, currency?: string};
type Settings = {sources?: Record<string, string>, include_source_quotes?: boolean};
type Catalog = {paused_sources?: string[], markets?: Record<string, MarketMeta>, sources?: Record<string, Choice[]>, selected?: Record<string, string>};

const labels: Record<string, string> = {us_stock:'美股行情', cn_fund:'基金净值', crypto:'加密资产行情', fx:'参考汇率'};

export function QuoteSources<T extends Settings>({status, config, onChange, classic = false}: {
  status: Catalog, config: T, onChange: (next: T) => void, classic?: boolean
}) {
  const marketLabel = (market: string) => status.markets?.[market]?.label || labels[market] || market;
  function choose(market: string, id: string) {
    const sources = {...config.sources, [market]: id};
    onChange({...config, sources});
  }
  return <>
    {!!status.paused_sources?.length && <p role="status" className={classic ? 'help' : 'am-sub quote-source-note'}>
      {status.paused_sources.map(marketLabel).join('、')}的来源已变更或不可用，公开查询已暂停。请重新选择来源并保存。
    </p>}
    <div className={classic ? 'form-grid' : 'am-grid2'}>
      {Object.entries(status.sources ?? {}).map(([market, choices]) => {
        const label = marketLabel(market);
        const field = <select aria-label={label} value={config.sources?.[market] ?? status.selected?.[market] ?? 'off'}
          onChange={e => choose(market, e.target.value)}>
          {choices.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          <option value="off">关闭 · 保留上次价格</option>
        </select>;
        return classic ? <label key={market} className="field">{label}{field}</label>
          : <label key={market} className="fld"><span>{label}</span>{field}</label>;
      })}
      <label className={classic ? 'field' : 'fld'}>
        <span>同步时获取来源报价</span>
        <select aria-label="同步时获取来源报价" value={config.include_source_quotes === false ? 'off' : 'on'}
          onChange={e => onChange({...config, include_source_quotes: e.target.value === 'on'})}>
          <option value="on">开启 · 仅限已授权范围</option>
          <option value="off">关闭 · 跳过额外报价请求</option>
        </select>
      </label>
    </div>
    <p className={classic ? 'help' : 'am-sub quote-source-note'}>公开行情独立于账户同步，只查询获准标的和参考指数。切换来源后，下次更新使用新来源。仅提供现价的来源会保留已有风险记录。</p>
    <p className={classic ? 'help' : 'am-sub quote-source-note'}>来源报价单独控制所有账户同步中的额外询价。关闭后仍会核验数量，缺少价格的持仓显示为未知。已保存的价格和公开行情设置不受影响。</p>
  </>;
}
