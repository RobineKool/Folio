# 币安 4.1.0（连接器协议 3）

4.1.0 要求 Folio 0.6.0，显式声明各范围的未知资产计价币种。LDO 为独立标的，LDU 仅在宿主核对数量和理财持仓后作为 U 的凭证处理。

4.0.1 由包内声明直接提供理财、资金、现货三个分区名。资金与真实美股可以独立选择，共用同一分区。主动换包时核对变更并重新确认授权，已选范围不自动扩大。

4.0.0 在现货中单独声明 LDU 对应理财活期 U，保留通用 LD 前缀至少两个后缀字符的限制，避免误认 LDO 等独立代码。新建普通 API 连接默认选中四个可独立授权的范围，已有连接不自动扩大授权。宿主 v0.6.0 使用通用账户分区筛选，分区由现有 identity_partition 声明确定。共享的余额响应由宿主核验，解析器只能看到获准范围内的明细。两个资金范围保留各自的存储和覆盖单元，跨钱包汇总仅用于展示。

`generate.py` 生成钱包、身份、权限、收益的十个合成回放及钱包和股票的核对规则。Wasm 使用这些规则读取钱包和股票。股票成交重建另有集成测试。

| 范围 | 本批行为 |
| --- | --- |
| Spot | free + locked；LD{币种} 通用关系保留原始份额，仅在同连接/身份/权限代次的新鲜正 Earn 活期分项可核验时排重，不限于固定名单；缺对应分项时保留待核对，份额不当作原币余额 |
| Funding | free + locked + freeze + withdrawing；只读 POST 查询。普通非股票范围排除 EQ_ 股票，保存到 funding_balance；股票须单独选择，不因选择非股票钱包而写入或覆盖股票持仓 |
| Simple Earn | 活期 totalAmount 与定期 amount；每页 100、最多 100 页，宿主总操作/时间/计算预算仍适用；必须恰好取完 total、无重复产品或持仓 ID |
| 真实美股（普通 API） | 单独勾选股票范围，从资金钱包读取 EQ_ 当前数量，无需基线；成功核验后尝试来源报价，独立报价失败保留数量与未知估值。未选股票范围保留原股票历史及当前头 |
| 股票成交重建（高级，已有连接） | 用户确认完整过去时点基线，再由 API 获取之后的成交；最多 366 天、7 天一窗，每页 100，完整双读。按 executionId 的最新 updatedAt 去重、按 executionAt 重建数量；不是要求用户手填当前持仓来替代 API，负持仓或无法解释变化需重核基线 |

每次读取固定同域公共时间、签名请求、首末 UID、权限完整结构和两轮全部所选钱包。当前及明确的较早权限结构分别声明，未声明字段或任何交易/划转/提现权限拒绝；FIX ReadOnly 是只读标志。错误 -1021 只允许一次受控恢复，不改系统时钟。身份变化、缺页、数量变化、错误类型或晚期失败保留全部已有钱包；空仓也须完整核验和确认。

2.0.1 声明 `http.accrual.v1`：两轮间仅允许同一活期产品的 totalAmount 增量与 cumulativeTotalRewards 增量精确相等、且两者均不减少。产品集合及其他投影字段必须一致，不能跨产品抵消、使用金额容差或省略原始双读。此即时来源核验本身不授予跨次成本；2.3.0 的独立成本方式还须完整活动、已确认基线及宿主同产品累计计数器检查点。

钱包价格沿用统一的用户授权服务，不假定 USDT = USD。股票数量核验成功、已授权且开启「同步时获取来源报价」时，宿主按已核验代码调用同域买卖报价，计算 USD 中价与市值。客体不能选择报价代码、提交价格或发送数量/成本。关闭来源报价、空响应、HTTP 失败、无效价差、单次超时或报价预算不足时保留数量和未知估值，不回退旧报价。已知剩余成本只保留未发生后续成交的基线资产，其余未知；不假定费用为零。

每个钱包有独立的覆盖单元，加密资产仍分别合计；非股票资金钱包保存在 funding_balance，普通股票和高级股票共同覆盖 equities，避免未选股票时意外覆盖旧股票。高级方式首轮成交行在客体中压缩为短指纹以控制状态/燃料，指纹不作为导入证据；宿主保留并精确比较两轮全部原始行。没有增加原 500,000,000 fuel、180 秒默认时间或 200 次源站请求上限。

LD 原始单位不要求等于原币数量，不能用其推算汇率或收益。拆股、非成交转入转出等仍需新完整基线；该历史接口不能证明它们没有发生。


未匹配代码按原码保留待核对，不自动查询行情。零余额非标准代码仍参与来源完整性检查，但不形成持仓；此规则避免旧解析器被无持仓代码格式阻止，不隐藏实际正余额。

```powershell
.venv/Scripts/python.exe backend/connector_v3/packages/binance/generate.py
./backend/connector_v3/build.ps1 -Project backend/connector_v3/packages/binance
.venv/Scripts/python.exe -m pytest tests/test_connector_v3_binance.py tests/test_connector_v3_binance_stocks.py tests/test_connector_v3_position_quotes.py -q --tb=short
```

API 语义依据：[Spot Account](https://developers.binance.com/en/docs/catalog/core-trading-spot-trading/api/rest-api/account)、[Wallet Account](https://developers.binance.com/en/docs/catalog/core-trading-wallet/api/rest-api/account)、[Wallet Asset](https://developers.binance.com/en/docs/catalog/core-trading-wallet/api/rest-api/asset)、[Simple Earn](https://developers.binance.com/en/docs/catalog/investment-and-services-simple-earn/api/rest-api/flexible-locked)、[Capital](https://developers.binance.com/en/docs/catalog/core-trading-wallet/api/rest-api/capital)、[Convert](https://developers.binance.com/en/docs/catalog/core-trading-convert/api/rest-api/trade)、[Stocks Trade](https://developers.binance.com/en/docs/catalog/advanced-trading-stocks-trading/api/rest-api/trade)、[Stock Market Data](https://developers.binance.com/en/docs/catalog/advanced-trading-stocks-trading/api/rest-api/market-data)。实际 API 和页面可能变化，文档/合成数据不替代真实只读验收。
