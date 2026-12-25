# Bybit 协议 3 可选包

2.3.1 修正 Bybit V5 业务错误码映射：将 `10024` 单独映射为通用合规限制（`API_COMPLIANCE`），补齐现货密钥过期码 `-2015`（`API_CREDENTIALS`），并配合 Folio 0.6.2 在 `10002` 缺少服务器时间时准确提示时间戳异常。

当前可选版本为 **2.3.1**，官方包 ID 为 `org.folio.bybit.accounts`。此包需要 Folio 0.6.2（提供 `http.response_errors.v1` 及 `API_COMPLIANCE`），四个范围均声明数量来源和标的映射，保留 `http.conditional_empty.v1` 核验。2.2.0 与 2.3.0 保持有效不强制退役；换包后需重新授权。

2.3.0 适配当前 Bybit V5 只读 API 权限指引与业务错误提示：启用宿主通用 `http.response_errors.v1` 能力，映射权限不足（`10005`）、密钥/签名/过期（`10003`/`10004`/`10007`/`33004`）、IP 白名单（`10010`）、地区限制（`10009`）、限流（`10006`）、时间窗超限（`10002`）、非只读密钥（`readOnly=0`）与不支持的账户模式；同时在范围与 API Key 描述中写明 Bybit V5 权限面板对应的勾选路径（`FUND` 需在 `Assets → Wallet` 下勾选 `Account Transfer`）。

2.2.0 在 FUND 范围明确识别 SOL，与其他三个范围使用相同的标的映射。

首次配置默认只选 FUND。UNIFIED 需核查合约、期权和借款，确认余额可作为纯现货统计。活期理财和链上质押分别授权，钱包内的流动性质押凭证按凭证份额保留。不得再按相同凭证折算一份本金。验收时分别覆盖只选 FUND、组合范围、空仓与拒绝入账的样本。

2.0.4 兼容逐仓钱包个别币种的 `accruedInterest` 空字符串。两轮读取都要求借款和仓位占用明确为零、逐币权益等于钱包余额，并核对完整合约目录和四类仓位。普通全仓仍要求数值零。包内新增了一份包含正持仓和空利息的合成回放。

2.0.2 减少大型目录在各步之间的深复制，保持宿主 5 亿 fuel 上限不变；两轮完整分页、全部原始观测、业务规则和独立证据核验均保留。1000 条合成目录及全范围组合纳入回归；已签出的 2.0.0 / 2.0.1 不覆盖。

2.0.3 配合宿主 `http.variable_fields.v1`，允许 UNIFIED 的 `totalEquity` / `totalWalletBalance` 美元估值在两轮间随行情变化；每轮仍分别核对相等关系，数量、借贷、保证金、身份及目录逐项保持。此能力只能声明已成对核对的标量元数据，不能忽略身份、分页、判断条件或持仓行；需要更新后的宿主，不能只换包到旧构建。2.0.2 已签归档也保持原摘要。

`manifest.json` 声明固定 HTTPS 操作、响应裁剪、HMAC 配方及独立证据规则；`proof.json` 的相同规则编入 Wasm。`connector.rs` 编排身份预检、所选范围的两轮分页读取、末次身份核对及数量候选。仅 FUND 默认勾选；额外范围由用户选择，宿主只授权对应证据操作。

`generate.py` 是构建时工具，校验 manifest.json 并从中生成与宿主一致的 proof.json，不被宿主或 Wasm 在运行时调用。修改本包后执行生成、`build.ps1`、自动回归及签名打包。已签出的 2.0.0 归档保持原摘要，不能用更新后的源码重签同版本。

```powershell
./.venv/Scripts/python.exe backend/connector_v3/packages/bybit/generate.py
./backend/connector_v3/build.ps1 -Project backend/connector_v3/packages/bybit
./.venv/Scripts/python.exe -m pytest tests/test_connector_v3_bybit.py tests/test_connector_v3_http.py tests/test_connector_v3_http_evidence.py tests/test_connector_v3_api_credentials.py tests/test_connector_v3_checkpoints.py -q
# 使用仓库外的现有发布私钥；输出文件必须尚不存在。
./.venv/Scripts/python.exe -m backend.connector_v3.cli pack backend/connector_v3/packages/bybit --key <私钥路径> --output <新归档路径>
```

第三方开发者可使用自己的 ID 与签名密钥；`org.folio.*` 命名空间只用于项目官方签名。自动测试验证第三方包的安装、配置、查询、独立核验和提交；这不替代阶段七冻结宿主后的四类独立接入实验。

覆盖边界：国际版 `https://api.bybit.com`；系统生成 HMAC、Read-Only 密钥；FUND、受限 UTA 2.0 普通全仓/逐仓纯现货、FlexibleSaving 本金和 Active 非 LST OnChain 本金。保留借贷、衍生品、冻结、未知产品和处理中产品的拒绝条件。数量之外的价格、市值、成本均未知；公开行情需用户另行同意，未知映射不查询。

宿主只在可信 HTTPS 时间错误响应满足签名声明时恢复一次运行内时钟，重签一次请求，不更改 Windows 时钟，不放宽只读或身份检查。分页/资产/时间/权限失败不提交任何范围。原始认证响应、API Key、Secret、签名和完整 URL 不交给 Wasm或写入日志。

真实只读账户、网络和界面验证步骤见[平台连接与同步指南](../../../../docs/guides/platform-connections.md)。
