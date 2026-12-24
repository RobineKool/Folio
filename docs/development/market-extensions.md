# Folio 公开行情扩展

[返回连接器开发指南](connectors-v3.md)

行情扩展和平台包独立部署。无账户包的账本也可为手工持仓授权估值。在「账户与同步 → 行情与估值 → 设置」按市场选择来源或关闭查询。账户读取时的可选询价由任务自己的签名权限和全局询价设置共同控制。

## 增加来源

适用于与现有解码器格式相同的服务。源码和打包程序都在启动时读取 [providers 目录](../../market_extensions/providers/catalog.json)。使用源码版时，维护者在此目录创建 `demo-prices.json`。示例域名仅供模拟测试。

```json
{
  "id": "demo-prices",
  "market": "us_stock",
  "name": "模拟股票报价",
  "codec": "json-price.v1",
  "url": "https://feed.example.test/{symbol}",
  "currency": "USD",
  "fields": {
    "symbol": ["data", "symbol"],
    "currency": ["data", "unit"],
    "price": ["data", "last"]
  }
}
```

若服务返回 `{"data":{"symbol":"DEMO","unit":"USD","last":"123.45"}}`，该定义能为 DEMO 提供 123.45 USD 的报价。可选的 `timestamp` 字段路径应指向 Unix 秒。缺少它时会将时间标为获取时间。价格和币种须通过校验，标的代码必须与请求完全相同。单价源不会生成虚构的收益序列。

1. 在仓库根目录执行 `(Get-FileHash -Algorithm SHA256 -LiteralPath market_extensions/providers/demo-prices.json).Hash.ToLowerInvariant()`。
2. 在 `catalog.json` 的 `providers` 中添加键 `demo-prices`，值为上述 64 位小写摘要。目录格式为 1。`defaults` 只为新账本提供初始选择。按原始字节计算摘要，避免换行转换。
3. 重启后查看 `GET /api/market` 返回的来源列表。通过界面切换来源，使用模拟响应验证报价，检查请求只带获准的标的和公开参数。更新来源定义后重新校验摘要。无须重新编译程序或安装证券账户包。

### 历史报价与汇率示例

路径由对象键和非负数组索引组成，最多 12 级。若同一报价响应包含 `"history":[["2025-01-02","120.75"]]`，在报价定义中增加 `"series":{"rows":["history"],"date":[0],"value":[1]}` 和 `"basis":"每日收盘价"`。同一次读取提供现价和历史，历史按日期严格递增，最多 1000 行。日期使用 ISO 日历日期，不允许未来日期或重复日期。

`json-fx.v1` 支持从两条固定地址读取当日和历史汇率。下面的定义可读取 `{"base":"USD","rows":[{"date":"2025-01-02","rates":{"CNY":"7.2","HKD":"7.8","SGD":"1.3"}}]}`。

```json
{
  "id": "demo-fx",
  "market": "fx",
  "name": "模拟汇率",
  "codec": "json-fx.v1",
  "base": "USD",
  "url": "https://feed.example.test/latest",
  "history": "https://feed.example.test/history",
  "fields": {
    "base": ["base"],
    "rows": ["rows"],
    "date": ["date"],
    "rates": ["rates"]
  }
}
```

基准币种的汇率为 1。响应必须与定义中的基准一致，每个币种使用三位大写代码和正数汇率。最新一行须能换算 USD、CNY、HKD 和 SGD。其他币种只采用响应中的实际数据。

## 实际来源与变更确认

首次读取行情设置时，宿主将每个市场当前选择的来源 ID、来源定义摘要（`source_revisions`）与市场定义摘要（`market_revisions`）一并写入本地账本。其后修改目录默认值不会替换已有选择。显式关闭的市场保持关闭。定时估值和独立的参考汇率计划都遵守这份设置。

来源定义或市场定义缺失、内容改变或缺少已确认的摘要时，只暂停受影响市场。两套界面在行情设置中提示重新选择。用户重新保存前，保留旧观测并停止相应的公开查询。备份恢复也会核对当前目录，恢复后计划默认关闭。

> **升级提示**：如升级版本更新了随附行情定义（例如 `eastmoney.json`、`yahoo.json` 补充了显式来源标识与计价说明字段），既有账本对应的公开行情将按信任策略自动暂停，并在「行情与估值 → 设置」中提示重新确认保存后恢复。

交叉报价通过 `conversion` 提供 `base`、`quote`、`rate`。宿主优先用账本汇率换算成本。若需交叉换算，报价须与估值时间一致、币对匹配且不早于持仓快照。也可使用满足时间要求的独立结算资产报价。缺少依据时保留成本原币，换算结果为未知。读取持仓不会发起网络请求。

[公共标的目录](../../market_extensions/reference/instruments.json)独立保存基金资料、参考标的、稳定币列表和股票名称。目录只提供通用分类参考，手动指定的分类优先。损坏或缺失时使用原记录。平台私有代码映射与凭证关系属于签名适配包。

保存来源选择时，客户端提交 `GET /api/market` 返回的 `settings.revision`。仅更新计划或开关可以省略未修改字段。版本标记绑定当前设置和来源目录，过期的表单会收到 HTTP 409，重新打开后核对再保存。暂停的来源不会因修改其他选项恢复。请求完成前切换来源时，宿主会在写入前重新检查选择。

用户尚未批准公开报价时，已有的公开价格缓存也不能覆盖来源金额。私有代码以来源、市场命名空间、原始大小写和币种区分。成本的其他结算资产只有在已声明对应市场时才使用该市场的独立报价。

## 扩展自定义市场

内置默认市场为 `us_stock`、`cn_fund`、`crypto` 和 `fx`。如需在不修改主程序的情况下支持其他公开市场（例如港股 `hk_stock`、日股 `jp_stock` 或欧洲股票），可在 `catalog.json` 中增加 `markets` 字段（直接写受限定义对象，或写 64 位 SHA-256 指向同目录 `<market>.market.json`）：

```json
{
  "format": 1,
  "markets": {
    "hk_stock": {
      "label": "港股行情",
      "kind": "security",
      "currency": "HKD",
      "categories": ["stock", "etf"],
      "symbol_first": "0123456789",
      "symbol_alphabet": "0123456789.HK",
      "min_length": 4,
      "max_length": 10,
      "trading_days": 252,
      "trading_weekdays": [0, 1, 2, 3, 4],
      "stale_hours": 96,
      "supports_history": true,
      "risk_floor": "medium",
      "exposure": "HKD"
    }
  },
  "defaults": { "...": "..." },
  "providers": { "...": "..." }
}
```

宿主统一校验代码字符集、长度上限、币种、分类、交易日历、历史能力与风险下限；无效的市场定义会被隔离，不影响内置或其他有效市场。来源的显示名称（`name` / 可选 `quote_source`）、说明（`note`）和历史计价依据（`basis`）由行情定义文件声明，解码器不再写死特定服务商名称。

## 接口与约束

| 市场类型（`kind`） | 可用解码器 | 内容 |
| --- | --- | --- |
| `security`（如 `us_stock` 或自定义股票市场） | `chart.v1`、`json-price.v1` | 声明币种现价与可选历史序列 |
| `fund`（如 `cn_fund` 或自定义基金市场） | `nav-series.v1`、`json-price.v1` | 声明币种净值与可选历史序列 |
| `crypto` | `cross-candles.v1`、`json-price.v1` | 声明币种计价与可选历史序列 |
| `fx` | `fx-table.v1`、`json-fx.v1` | 当日与历史参考汇率 |

[注册器](../../backend/quote_sources.py)只读取目录列出的文件。缺失、损坏或定义无效的来源不可选，已选来源不可用时停止相应查询，保留最后有效记录。缓存按来源 ID 和定义摘要区分。单个来源损坏不会阻断其他来源。目录整体损坏时关闭全部公开行情。

[解码器](../../market_extensions/codecs.py)由维护者审核后随应用交付。新增格式需要实现受信任的解码器并重新构建。平台包不能注册 Python 代码、改动目录、传入任意 URL 或获得行情调用权限。[接口](../../backend/quote_api.py)提供受限的公开查询、分源缓存和核准代码。下载使用固定域名 HTTPS、超时、响应大小上限和禁用重定向的客户端。定义文件禁止携带密钥和用户资料。

SHA-256 摘要用于校对部署内容。目录与解码器本身依赖受信任的安装来源和本地文件权限。不要用未经审查的目录覆盖安装目录。扩展与平台包有不同的信任边界。

## 离线验收

在根目录执行 `python -m pytest -q tests/test_extension_isolation.py tests/test_protocol3_only.py tests/test_public_market_isolation.py tests/test_microkernel_boundaries.py tests/test_microkernel.py`。检查零平台包下的自定义行情源、代码不匹配、关停与切换、定义损坏、独立授权和无历史价格。构建自检还会核对所有目录条目及默认来源。
