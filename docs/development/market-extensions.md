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

## 实际来源与变更确认

首次读取行情设置时，宿主将每个市场当前选择的来源 ID 和定义摘要写入本地账本。其后修改目录默认值不会替换已有选择。显式关闭的市场保持关闭。定时估值和独立的参考汇率计划都遵守这份设置。

定义缺失、内容改变或缺少已确认的摘要时，只暂停受影响市场。两套界面在行情设置中提示重新选择。用户重新保存前，保留旧观测并停止相应的公开查询。备份恢复也会核对当前目录，恢复后计划默认关闭。

交叉报价通过 `conversion` 提供 `base`、`quote`、`rate`。宿主优先用账本汇率换算成本。若需交叉换算，报价须与估值时间一致、币对匹配且不早于持仓快照。也可使用满足时间要求的独立结算资产报价。缺少依据时保留成本原币，换算结果为未知。读取持仓不会发起网络请求。

[公共标的目录](../../market_extensions/reference/instruments.json)独立保存基金资料、参考标的、稳定币列表和股票名称。目录只提供通用分类参考，手动指定的分类优先。损坏或缺失时使用原记录。平台私有代码映射与凭证关系属于签名适配包。

## 接口与约束

| 市场 | 解码器 | 内容 |
| --- | --- | --- |
| `us_stock` | `chart.v1`、`json-price.v1` | 美元现价，前者另含日线 |
| `cn_fund` | `nav-series.v1`、`json-price.v1` | 人民币净值，前者另含增长率 |
| `crypto` | `cross-candles.v1`、`json-price.v1` | 美元计价，前者另含交叉汇率和日线 |
| `fx` | `fx-table.v1` | 当日与历史参考汇率 |

[注册器](../../backend/quote_sources.py)只读取目录列出的文件。缺失、损坏或定义无效的来源不可选，已选来源不可用时停止相应查询，保留最后有效记录。缓存按来源 ID 和定义摘要区分。单个来源损坏不会阻断其他来源。目录整体损坏时关闭全部公开行情。

[解码器](../../market_extensions/codecs.py)由维护者审核后随应用交付。新增格式需要实现受信任的解码器并重新构建。平台包不能注册 Python 代码、改动目录、传入任意 URL 或获得行情调用权限。[接口](../../backend/quote_api.py)提供受限的公开查询、分源缓存和核准代码。下载使用固定域名 HTTPS、超时、响应大小上限和禁用重定向的客户端。定义文件禁止携带密钥和用户资料。

SHA-256 摘要用于校对部署内容。目录与解码器本身依赖受信任的安装来源和本地文件权限。不要用未经审查的目录覆盖安装目录。扩展与平台包有不同的信任边界。

## 离线验收

在根目录执行 `python -m pytest -q tests/test_extension_isolation.py tests/test_protocol3_only.py tests/test_public_market_isolation.py tests/test_microkernel.py`。检查零平台包下的自定义行情源、代码不匹配、关停与切换、定义损坏、独立授权和无历史价格。构建自检还会核对所有目录条目及默认来源。
