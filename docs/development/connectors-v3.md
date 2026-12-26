# 连接器协议 3（SDK）开发与架构指南

[返回文档导航](../README.md) · [平台连接全攻略](../guides/platform-connections.md) · [公开源码与签名资源维护](../maintenance/public-release.md)

Folio 持仓簿（v0.6.4）采用 **连接器协议 3（包格式 2 / `protocol_version: 3`）** 作为统一的平台扩展架构。无论是内置随附的盈立 SG、微信理财通、币安，可选分发的 Bybit，还是第三方开发者自建的平台适配包，均运行在同一套 **无系统导入 WebAssembly 状态机 + 宿主受控能力驱动 + 独立金融证明复核** 机制之上。

> 平台接入只支持包格式 2、协议 3。签名有效的早期协议包同样会被拒绝。宿主无原生平台读取器、旧策略入口或迁移分派。

---

## 一、架构设计总览

协议 3 的核心安全思想是 **“客体（Wasm）负责编排与解析，宿主（Host）掌握密钥与独立复核权”**：

```mermaid
flowchart LR
    U["用户审阅清单与授权范围"] --> H["Folio 宿主服务 (ConnectorService)"]
    H <-->|"JSON 状态机步进<br/>step(context, event, state)"| W["隔离进程无导入 Wasm"]
    H <-->|"注入加密凭证 / 会话 / 密码<br/>执行文件、邮件、HTTP、Edge 或 UIA"| D["受控能力驱动 (Drivers)"]
    D -->|"原始观测回执 (Observations)"| E["独立获取证明复核器 (Evidence Verifier)"]
    E -->|"与 Wasm 候选逐项比对一致"| P["生成临时预览 → 用户确认原子入账"]
```

- **零特权 Wasm 沙箱**：连接器编译为 `wasm32-unknown-unknown`，严禁任何 WASI、网络、文件系统或宿主函数导入。一次运行在专属隔离进程中编译一次模块。每步均创建新的 Store 和实例，跨步状态仅通过显式 JSON `state` 传递，计算燃料按整次运行累计扣减。
- **密钥与原文隔离**：API Key / Secret、OAuth 令牌、IMAP 授权码、PDF 密码与浏览器 Cookie 仅由宿主加密保管并在请求出口注入，绝不传入 Wasm 内存或写入日志。
- **双重读取与独立证据（Proof）**：Wasm 返回的持仓或现金仅是“候选结果（Candidate）”；宿主会根据签名清单中的 `proof` 规则，在独立受限进程中从自己采集的原始观测回执重新重建账户身份、分页完整性、汇总对平与持仓明细，只有与 Wasm 候选逐项严格一致才允许生成预览。

---

### 适配包与主程序的职责边界

**适配包只向用户提供平台账户配置和预设同步任务。** 官方包、可选包和第三方包遵循同一份协议。

| 职责 | 适配包声明或执行 | Folio 主程序负责 |
| --- | --- | --- |
| 账户配置 | 名称、配置字段、凭证种类、范围、兼容条件 | 统一表单、凭证存储、授权、账户绑定和撤销 |
| 预设同步任务 | 同步方式、所需操作、数据范围、解析与核验规则、候选结果 | 人工触发或调度、访问来源、独立核验、预览和提交 |
| 分区和去重 | 声明覆盖单元、身份分区及凭证对应关系 | 判定覆盖、排重、按账户合并、展示和导出 |
| 成本与盈亏 | 提供有来源依据的金额、结单活动和原始证据 | 按全局规则核对成本、沿用和盈亏，保留手动设置 |

1. 安装只登记平台、包和可用的配置模板。未授权时不得创建持仓、启用定时同步或访问外部来源。停用或卸载后停止执行，保留的历史数据继续按通用规则展示。
2. 禁止注入页面、脚本、样式、菜单或专属操作栏。总览、分析、筛选、删除和导出不得按平台 ID、品牌或某包的私有范围名编写分支。需要新交互时，先设计所有包都可使用的协议能力。显示名称来自平台目录和签名清单，名称不参与权限、身份或合并判定。
3. 使用 `scopes` 表示可独立授权的同步范围，`identity_partition` 表示所属的逻辑分区，`storage_partition` 表示实际存储位置，`covers` 表示会替代的资产单元。同一分区可以有多个独立授权的范围。分区筛选只影响查看范围，不能清除未选范围或扩大已有授权。
4. 数量型持仓先按覆盖规则和凭证证据排重。只有同平台、同账户、相同身份命名空间及稳定指纹、相同标的与计价币种的不同分区，才能在总览合计。保留原始行、快照、成本和操作目标。编辑合计行时先选择具体分区。通过 `representations` 或 `representation_prefixes` 声明凭证，未核实的凭证留待核对。
5. 共享接口返回多个范围时，宿主保留完整回执核验，按已选范围的 `include_markets` / `exclude_markets` 裁剪传入 Wasm 的明细。纯零仓位核验由宿主完成，解析器只获得继续流程所需的分页信息与状态。非零、缺页或核验失败时停止导入。额外查询用途、授权范围与桌面导航须在确认前展示。
6. 安装、启用、回退、恢复都要检查协议和发布者信任策略。已发布包的字节与版本号必须一一对应。严禁为兼容旧平台扩大权限或按平台名、任务名过滤可用任务。

**合入前验收**需覆盖空库安装、停用和卸载、同协议连接重新授权、单选与组合范围、混合响应裁剪、同名跨账户、分区合计、重复凭证、编辑与导出。使用合成数据检查传入 Wasm 的观测及最终入账结果。通用功能应使用不同平台 ID 和不同范围名测试。执行 `python -m pytest tests/test_adapter_boundaries.py` 和前端 `npm test`，并核验当前签名包和离线回放。

### 微内核的扩展约定

六个页面、手工台账、成本与标签、估值、备份和调度由宿主管理。空目录、未安装任何包、全部停用或卸载时，这些能力仍可使用。安装包只登记清单、签名、账户表单和任务模板。只有用户选定账户、任务、范围并授权后，设备才可以访问该来源。首次成功核对前不自动执行。文件与桌面任务保持手动，其他任务还要满足身份和能力约束。

- 每个平台在签名清单里提供 `id`、`name`、`credentials`、`scopes`、`methods`、`operations` 及 `proof`。Wasm 根据授权内的事件选择下一步，由宿主执行请求或本地读取。清单不接收页面、脚本、样式和数据库路径。
- `identity_partition` 指向逻辑分区的根范围。分区显示根范围完整的 `label`，包括括号、币种、中点和后缀。子范围可单独授权。标题不参与合计和去重，历史表保留提交时的分区名。`storage_partition` 控制快照归属。`covers` 说明一份完整表可以替换哪些资产。不同账户即使同名也永不合并。
- 平台私有码由包的 `instruments`、`instrument_prefixes` 和凭证声明解释。宿主不根据前缀猜测持仓性质。未验证的凭证保留核对入口，缺价、缺成本或来源未知时保留未知值。手工账与已确认的历史来源分开处理。
- 目录来自 [connector-release.json](../../packaging/connector-release.json)。`bundled` 表示随附，`optional` 表示单独分发。构建校验签名、发布者、版本、内容与权限摘要、许可文件和源码字节。目录条目不授予系统权限。普通签名文件可直接导入，协议保留命名空间另需官方签名。新增平台不修改页面、调度和账本代码。
- 协议 3 包的旧签名和原有授权继续绑定原始摘要。替换包必须递增包版本，不能用同版本替换内容。仅查看升级不会修改计划。确认换包时暂停旧计划并保存待恢复配置。重新授权并核验前不可执行，不能借用旧的完整账户权限扩展同步范围。停用中止执行，卸载撤销授权并清理相应凭证和包体，保留历史。

#### 标准资产表与写入边界

客体返回 `Result`，包含 `identity`、每个选中范围唯一的当前 `batches` 和可选的更早 `history`。宿主根据完整回执独立重建，校验范围、分页、币种、精度、账户、空仓和核对金额，再由 [inventory.py](../../backend/connector_v3/inventory.py) 构造待确认的 `Snapshot`。下表定义宿主持久化的第一版标准资产表。

| 信息 | 字段与约束 |
| --- | --- |
| 所有者 | `platform_id`、`account_id`、`connection_id`、`partition_id`。`summary` 保留 `identity_namespace`、`identity_kind` 与 `account_fingerprint`。明文凭证不进入表。 |
| 内容 | `holdings` 的市场、代码、数量、市值、成本和计价币种，另有 `liabilities`。金额保持十进制精度。`summary.kind` 区分数量、市值、数量及市值。 |
| 范围与时间 | `summary.connector_scope`、`summary.asset_table.coverage`、`as_of`、`summary.timestamp_kind` 与 `summary.acquired_at`。较早的来源快照可以补历史，不会替换较新的有效头。 |
| 完整性 | `summary.asset_table.version=1`、`mode=full`、`complete=true`。每个提交单位必须完整。`acquisition=inventory` 表示完整清单，`baseline_and_activity` 表示从已确认基线和经核验的增量活动重建完整清单。协议 3 拒绝直接写入增量补丁。 |
| 证据 | `adapter` 保存包版本及摘要。`source_hash` 绑定核验后的业务内容及身份命名空间、覆盖单元、成本策略/交易日历、调整行角色和映射关系，确保规则升级可重新入账而普通文案或版本号调整保持幂等。`summary.asset_table.method` 和 `evidence` 记录本次读取中用于身份及持仓的操作和回执编号。编号仅用于来源追溯，不构成可离线重建的原始回执。 |
| 行类型 | 宿主将已对平的结单差额写入 `summary.asset_table.adjustments`。无差额时写空数组。持仓接口返回 `row_kind=asset` 或 `adjustment`。包不能提交该角色，普通标的的代码前缀也不能改变其角色。 |
| 空仓 | 显式空仓必须提供有效的 `empty_evidence` 并通过该读取方式的完整性核验，才会写入 `empty_confirmed=true` 和 `empty_ref`。超时、拒绝、缺页和读取失败不能推导出零余额。 |

提交再次检查包摘要、连接与账户版本、当前持仓与覆盖单元。任一冲突使整次提交回滚。相同内容和时间重复提交不重复入账。不同时间重新核实的余额可以形成多个历史观察点，总览只统计各覆盖单元的有效持仓。便携备份包含快照、账户和计划等信息，不包含可运行的包体或登录凭证。恢复到其他设备后需要重新安装和授权。

#### 范围、分区与授权

每个范围都要说明读取的数据、所需权限和失败条件。不同读取方式覆盖相同资产时，声明相同的 `covers` 单元。共用展示分区时使用 `identity_partition`。共用分区不会自动授权其他读取范围，也不会改变写入和编辑所指向的原始持仓。

`GET /api/accounts` 的 `scope_status`、`GET /api/connectors/connections`、`GET /api/adapters`、调度器、成本分析和执行层统一调用宿主唯一状态判定模块（[state.py](../../backend/connector_v3/state.py)），明确区分已安装（`installed`）、已启用（`enabled`）、已授权（`authorized`）、已就绪（`ready`）、已核验（`verified`）和当前可执行（`executable`）。已授权要求当前包已安装、已启用、未退役、兼容且包摘要、发布者、权限、任务、范围和操作集合一致；已就绪进一步核对 API 密钥、必需持仓基线或共享邮箱凭据等运行前置条件（未配置凭据时 `authorized=true` 但 `ready=false`、`executable=false`）。停用、退役、缺包或卸载后统一不再显示有效授权或已核验，也不读取凭据或触发调度，同时历史持仓继续保留并可正常查看和备份。

权限摘要由宿主根据声明操作的实际能力动态生成（[permissions.py](../../backend/connector_v3/permissions.py)），区分本地文件、邮件附件、邮箱访问、桌面窗口读取与受控操作、独立浏览器域名、远程只读 API、仅主程序空仓核验、可选来源报价与本地基线读取，准确标注读取方、接收方和启用条件。

同一个 `identity_partition` 只决定分区标题和筛选。宿主在核验完整批次时为每行固定覆盖单元，后续通过该单元定位编辑目标。共用展示分区的不同单元分别记账。其他读取方式覆盖同一单元、同一标的和币种时，编辑目标保持一致。没有声明覆盖的行以物理分区为准。数量、来源市值和量价齐全的快照都能按分区筛选。总览只将同账户、同稳定身份、同口径的可相加数量合并展示，排除凭证行和调整行，编辑时仍指向保存该项的快照。

宿主只为所选范围的身份核验、库存及允许的可选询价申请凭证。面向其他范围的独立密钥不应显示，也不能随请求一并保存。每个凭证的绑定还包含整个方法的用途摘要，方法中的端点、签名或参数约定改变后要重新确认。

#### 平台准入与数据边界

- 签名归档、SDK 导出的 Schema 与备份恢复都要求清单显式写出 `format_version` 为 2、`protocol_version` 为 3。SDK 构造模板时可以补全版本号，加载归档时缺任一字段均拒绝。官方和第三方都必须满足同一规则。
- 升级和回退撤销旧授权并暂停计划。任务消失、更名、改变类型或缩小到无法覆盖原选择时，连接列表以 `task_removed` 标记受影响的记录。保留历史和断开入口，禁止自动改绑、访问该任务的凭证、恢复计划或执行任务。用户须按新清单重新配置。其他平台的任务、权限、计划和预览保持独立。
- 目录只按平台汇总一次，依据记录 ID 统计凭证，不解密凭证或已装包的归档。删除前另行检查完整数据范围和修订号。历史卡片读取入账时保存的任务标签和凭证分区。凭证核对结果的 `matched_quantity` 只表示通过复核的对应份额。
- 持仓必须有账户和物理分区 ID。连接的 `partition_map` 与选择的范围一一对应，历史观察必须带 `snapshot_ids`。凭证缺少代次时重新填写。结单成本只在同平台、同本地账户、同一持仓范围内连续计算，要求相同身份命名空间和稳定指纹。任一期变化或证据缺失时停止沿用。手动沿用还要核验上期数量、币种和用户确认。
- 每个发布者和包 ID 对应的最低可用版本保存在[信任配置](../../backend/adapters/bundled/trust.json)的 `minimum_versions` 中。受保护命名空间仍需官方签名。退役版本禁止导入、加载、启用、回退、执行和访问平台凭据，但不阻断历史资产查看、账本打开和便携备份/恢复（恢复后仅保留未安装、未启用的只读元数据，无任何执行或凭据权限）；单个损坏的包元数据记录亦不会阻断整份账本导出。发布清单只决定随附目录，不能提升权限。预检只读取同 ID 的装包记录，禁止访问密码、历史持仓、网络或外部应用。
- 宿主按签名清单列出全部同步方式，包括需要完整基线和成交核对的方式。新增范围由用户确认。凭证、任务、范围和账户绑定须通过独立核验。通用网络设置保存在 `settings/api_network`，邮箱登录只读取 `config/mail_connection`，授权码绑定当前服务器、账号、端口和加密方式。
- [账本检查](../../backend/ledger_format.py)在创建调度器前完成。未标记账本只接受当前结构。遇到旧来源、旧配置、迁移记录或不支持的协议时停止加载并保留原账本。便携备份只接受内部格式 3。恢复后的历史不授予执行能力，需要重新安装、配置并核验。
- 验收时增加同名但含义不同的第三方资产和分区，检查分类、成本、盈亏、标签、历史恢复和两版界面。模拟新增可选范围、篡改旧覆盖、撤销授权和中途失败，检查没有越权或部分写入。

#### 包声明与宿主核验

| 声明 | 包负责 | 宿主负责 |
| --- | --- | --- |
| `portfolio.security_rules.v1` | 为 `desktop_positions` 和 `text_portfolio` 填写 `security`，规定首字符、字符集、长度上限、分类、例外代码、风险和数量、价格、金额小数位。结单另给 `adjustment_symbol`；使用自定义 `equations` 时所有入账的证券、现金、负债与独立汇总字段均须形成完整对账等式 | 按原始证据重新识别代码、精度与分类，核对完整资产负债汇总及调整行 |
| `portfolio.cost_policy.v1` | 在文件或邮件任务中声明 `cost_policy.mode`。`confirmed_equal_quantity.v1` 允许申请同份额人工沿用并可附加 `confirmation_note` 作为来源补充说明，`statement_activity.v1` 另给交易周 `weekdays`（周一为 0）和休市日期 `closures` | 要求已核验来源时间、对应文件凭据和稳定身份；人工沿用的复选框确认声明由宿主固定掌握，不交由包替换；自动核算还要检查交易连续性、费用和期初数量 |
| `browser.read_order.v1` | 通过 `browser_portfolio.read_order` 选择 `summary_first` 或 `inventory_first` | 验证顺序、身份双读、来源、行数及汇总一致性 |
| `http_portfolio` | 每个范围都声明 `unknown_currency` 与 `unknown_market`。按需给出完整代码映射、前缀和结算资产所属市场 `activity.settlement_market` | 拒绝已退役字段，即使填入空值。优先匹配精确代码，未知标的保留来源身份。没有结算市场依据就不从代码推断换汇途径 |

其他方式在两张结单之间写入同一覆盖单元的观测时，即使它是空仓、缺成交或储存在另一分区，也会打断自动成本沿用。无关单元不打断。来源身份、覆盖范围或交易日历变化同样中断。签名只是对声明的确认，单独声明不构成交易、空仓或成本依据。

发布构建严格校验全部条目。运行时对歧义 ID、错误路径、缺失文件和不匹配的权限摘要逐项隔离，`issues` 只报告目录问题。已安装的其他包和账本功能不依赖故障条目。升级不自动扩大授权。新增行为用[隔离回归](../../tests/test_microkernel_boundaries.py)和[正式签名回放](../../tests/check_signed_methods.py)验收。

#### 独立行情接口

公开行情使用[独立扩展目录和受信任的解码器](market-extensions.md)。新增符合已有解码器的数据源，只需放置定义并更新目录摘要。账户包没有注册行情代码、修改用户选择或任意指定查询地址的权限。

`/api/market` 返回当前可选源与有效选择，`/api/market/settings` 按市场保存来源 ID 及定义摘要，或显式保存 `off`。缺少来源或摘要变化时该市场暂停查询，`paused_sources` 会列出受影响的市场。参考汇率和账户同步各自有独立计划。

账户同步中的可选询价由 `include_source_quotes` 单独控制，默认开启。它仅允许宿主按已核验的持仓代码调用当前任务已经获准的报价操作。关闭后，宿主跳过额外询价，保持核验数量和来源已经提供的数据。公开行情的各市场开关与此设置相互独立。插件不能把可选询价改成自行执行的网络操作。新建示例可参照 [SDK 行为检查](../../tests/test_microkernel.py) 与[范围测试](../../tests/test_adapter_boundaries.py)。

#### 合入验收与可运行示例

在仓库根目录运行以下命令。SDK 示例复用已编译的合成 API 客体，建立新 ID、独立账户表单、分区、任务和一次性签名，不需要重新编译 Folio。示例域名用于测试，安装后连接真实网络不会获得资产。自动化集成用例注入合成响应，实际执行签名检查、隔离 Wasm、宿主核验、预览和提交。

```powershell
python -m backend.connector_v3.examples.standalone harbor.folio-adapter --id dev.example.harbor
python -m pytest tests/test_extension_isolation.py tests/test_protocol3_only.py tests/test_microkernel.py tests/test_adapter_boundaries.py tests/test_binance_wallet_followup.py
python packaging/connector_release.py
python -m pytest -s -q tests/check_signed_methods.py
python -m tests.check_microkernel_ui
```

最后一项需要已构建的前端、Chrome 与 Playwright。验收覆盖零包和卸载后六页、手动持仓及现金、标签和成本、历史与备份、定时与手动执行、跨平台代码和分区名、缺页及空仓、真实签名包回放、跨账户合计、原分区编辑、新旧界面和 CSV 导出。发布前还要在隔离临时库中运行安装包自检并复核更新签名。

## 二、五分钟创建并打包一个连接器项目

### 1. 环境准备

- 已按根目录 [README](../../README.md) 准备好项目的 Python 虚拟环境（`.venv`）。
- 本机安装 Rust 工具链（含 MSVC 链接器）并添加 WebAssembly 编译目标：
  ```powershell
  rustup target add wasm32-unknown-unknown
  ```

### 2. 使用脚手架初始化模板项目

在仓库根目录执行 `init` 命令（目标目录必须尚不存在；第三方包请使用你自己的反向域名 ID，`org.folio.*` 命名空间仅接受官方发布公钥）：

```powershell
.\.venv\Scripts\python.exe -m backend.connector_v3.cli init ..\my-statement `
  --template statement `
  --id dev.mycompany.statement `
  --name "示例结单连接器" `
  --author "My Company"
```

SDK 内置四种可安装的脚手架模板，每个生成的项目均自带 Rust 源码、项目内 `.folio-sdk`、锁定依赖（`Cargo.lock`）、合成回放测试样本与 MIT 许可证：

| `--template` | 适用读取方式 | 内置宿主独立证明模型 |
| --- | --- | --- |
| `statement` | 本地文件 / 邮箱附件 | `json_statement`：宿主重读声明路径，核验账户身份、截止时间、完整标志与币种汇总 |
| `api` | 只读 HTTP API（含分页） | `http_portfolio`：首末稳定账户身份与只读标志核验、完整两轮有界分页双读比对 |
| `browser` | 独立 Edge 网页读取 | `browser_portfolio`：固定 DOM 选择器，两轮共八次 `[身份, 汇总, 明细, 身份]` 稳定间隔核验 |
| `desktop` | Windows 桌面 UIA | `desktop_balances`：前后稳定账户编号、双次余额读取及 `可用+冻结 = 净资产−证券市值` 交叉核验 |

### 3. 编译 Wasm、生成签名密钥与打包验证

```powershell
# 1. 编译无导入 Wasm 模块（也可使用仓库脚本 ./backend/connector_v3/build.ps1 -Project ..\my-statement）
Set-Location ..\my-statement
cargo build --locked --target wasm32-unknown-unknown --release
Copy-Item -LiteralPath target\wasm32-unknown-unknown\release\folio_connector_example.wasm -Destination connector.wasm
Set-Location ..\Folio

# 2. 在项目目录之外生成开发者 Ed25519 私钥（请妥善保管，切勿放入包目录或提交 Git）
.\.venv\Scripts\python.exe -m backend.connector_v3.cli keygen ..\my-developer.key

# 3. 打包签名（打包前会自动跑通 manifest.tests 中的全部合成回放样本，任一失败均拒绝生成归档）
.\.venv\Scripts\python.exe -m backend.connector_v3.cli pack ..\my-statement `
  --key ..\my-developer.key `
  --output ..\my-statement-0.1.0.folio-adapter

# 4. 离线校验包结构、宿主版本兼容性并重跑测试样本
.\.venv\Scripts\python.exe -m backend.connector_v3.cli validate ..\my-statement-0.1.0.folio-adapter --host-version 0.5.4
.\.venv\Scripts\python.exe -m backend.connector_v3.cli test ..\my-statement-0.1.0.folio-adapter

# 5. 导出全部协议 JSON Schema 供编辑器智能提示参考
.\.venv\Scripts\python.exe -m backend.connector_v3.cli schemas .\tmp\connector-schemas
```

> **开发与测试铁律**：`manifest.tests` 中的所有回放样本必须使用**纯合成数据**，严禁放入真实账户号、API 原始响应、邮件原文或个人结单。离线回放通过仅验证状态机与证明逻辑，最终仍须在隔离合成库中通过 UI 导入、授权、预览与入账完整验证。

---

## 三、包归档结构、清单与授权绑定

### 1. `.folio-adapter` 归档约束

归档为受限 ZIP 文件（不解压到磁盘临时目录，拒绝符号链接、路径穿越、加密条目或重复文件；归档上限 16 MiB，展开上限 32 MiB，最多 100 个文件），包含：

- `manifest.json`：声明平台元数据、`min_app`、`required_host_capabilities`、凭证定义、配置字段、资产范围（`scopes`）、同步方式（`methods`）、受控操作（`operations`）、独立证明（`proof`）、软件兼容说明（`software`）及测试样本列表。
- `connector.wasm`：编译后的客体模块。
- `tests/*.json`：格式为 `{context, transcript, expected}` 或 `{context, transcript, error}` 的确定性回放样本。
- `LICENSE` 与 `THIRD_PARTY_LICENSES.txt`：包自身及 Rust 依赖许可证。
- `signature.json`：逐文件 SHA-256 清单、发布者 Ed25519 公钥与签名。

### 2. 配置、凭证与运行授权（Authorization Grant）

- **非敏感配置（`config`）vs 加密凭证（`credentials`）**：`methods.<id>.config` 仅用于填写发件人、主题等普通字符串/整数/布尔/枚举参数，严禁用来传递密码或密钥；敏感密钥统一通过 `credentials` 声明，由主程序表单加密存入本机 Vault。
- **细粒度授权摘要绑定**：用户点击确认范围时，主程序生成的授权同时绑定 `归档摘要 + 发布者指纹 + 权限摘要 + 本地连接 ID + 本地账户 ID + 同步方式 + 所选范围集合 + 必要操作集合`（若包含桌面切换/滚动或浏览器点击/滚动，还须用户额外勾选独立的导航/控件同意框）。包字节或权限发生任何变化时，旧运行授权自动失效，要求用户重新审阅确认。

---

## 四、Wasm ABI、状态机协议与资源配额

### 1. 导出接口与单步输入输出

模块须导出线性内存 `memory`、分配函数 `alloc(i32) -> i32` 与步进函数 `step(ptr: i32, len: i32) -> i64`（返回值高 32 位为输出指针，低 32 位为 UTF-8 JSON 字节长度；直接使用 `backend/connector_v3/sdk/lib.rs` 中的 `export_connector!` 宏即可自动实现）。

每次 `step` 接收 `{context, event, state}`：
- 首次启动时 `event` 为 `{"kind": "start"}`；
- 宿主完成一次声明操作后回交 `{"kind": "observation", "receipt": "r1", "data": ...}`（启用 `workflow.observation_time.v1` 时附带毫秒时间戳 `observed_at`）。

`step` 必须返回更新后的 `state`、可选的静态进度文案 ID `progress`（引用 `methods.<id>.progress` 预设键，禁止拼接动态隐私文本），以及以下三者之一：

| 返回分支 | 结构说明 |
| --- | --- |
| `request` | `{"operation": "<已授权操作名>", "arguments": {...}}`：请求宿主执行一次清单中已声明的操作 |
| `result` | 候选账户身份 `identity`（`stable` 或 `weak` + 证据引用）、当前批次 `batches` 及可选历史批次 `history` |
| `error` | 仅限五个标准客体错误码：`IDENTITY`、`INCOMPLETE`、`LOGIN_REQUIRED`、`SOURCE_CHANGED`、`START_PAGE` |

### 2. 运行时硬性资源预算

| 限制维度 | 配额上限 | 超限处理 |
| --- | --- | --- |
| 计算燃料（Wasmtime Fuel） | 整次运行累计 `500,000,000` fuel | 立即中断并回收隔离子进程 |
| 步数与墙钟时限 | 最多 `1,000` 步；单步 `10s`，单次宿主操作默认 `30s`（上限 `60s`），整次运行默认 `180s`（上限 `300s`） | 立即终止并释放锁/浏览器/窗口租约 |
| 内存与数据体积 | Wasm 线性内存 `128 MiB`，子进程内存 `768 MiB`；跨步 `state` 上限 `8 MiB`，累计观测响应上限 `16 MiB` | 拒绝继续执行，原持仓不变 |

### 3. 候选批次模型与覆盖分区（Coverage & Partitions）

`result.batches` 中所有金额与数量均须为**规范十进制字符串**（严禁浮点数、科学计数法或将未知值补零），支持三种批次形态：
- `quantity`：仅提供精确数量（单价、市值、成本保持空，后续交由行情与成本模块处理）；
- `value`：仅提供来源市值（如理财通网页基金，份额、单价、成本保持空）；
- `quantity_value`：同时提供数量与来源市值（单价与成本可为空）。

当批次声明 `valuation: "source"` 时，保留平台原始市值而不使用外部公开行情重估，且可携带经独立证明复核的 `reported_returns`（平台原始收益标签与数值）及页头 `reported_totals`。前端会将此类“平台来源收益”与按剩余成本计算的“持仓浮盈”明确区分展示。

通过 `Manifest.coverage`（及 `portfolio.scoped_coverage.v1`、`portfolio.storage_partitions.v1`），一个账户下的多个同步方式（如日结单 PDF 与桌面美股/现金读取）可精确声明各自覆盖的资产单元与共用的 `identity_partition`，主程序在提交与展示时自动按覆盖单元选取最新快照，防止跨方式误清空或重复计入。

---

## 五、四大受控能力域与独立金融证明

### 1. 文件与邮件能力（`file.read_text` / `mail.attachments`）

- **能力边界**：`file.read_text` 仅读取用户当次传入的文件字节或同次邮件查询取得的附件句柄（单文件上限 12 MiB，PDF 最多 30 页，密码仅留宿主解密），不接受任意磁盘路径。`mail.attachments` 复用宿主管理的 IMAP（只读 `PEEK` 扫描最近候选邮件头并在本机解码匹配 `From` 与主题）或 Microsoft Graph 接口，Wasm 仅收到匹配的附件句柄与摘要。
- **三类独立证明器**：
  - `json_statement`：点分隔路径提取身份、时间、持仓与汇总；
  - `text_portfolio`：证券日结单全文提取（支持普通股、碎股、现金、负债、最多 `0.01` 舍入差额、`cost_activity` 成交与显式费用证据，以及通过 `summary`、`holdings_total_field`、`cash_fields`、`liability_fields` 和受上限约束的 `equations` 声明自定义汇总字段与线性恒等式）；
  - `paged_portfolio`（需 `file.paged_portfolio.v1`）：多页资产证明逐页页码、同文档编号、连续行号、份额精度与总额严格对平核验，并可配合宿主的 `confirmed_equal_quantity.v1` 在相邻证明份额未变时向用户提供人工确认沿用上期成本的入口。

文本证明可用 `adjustment_symbol` 声明单独的对账差额代码。若覆盖规则给出唯一符合条件的代码前缀，则与币种组合，否则使用通用代码。只有宿主从原文独立重算、绝对值不超过 0.01 的差额才写入 `asset_table.adjustments`。普通标的与手工持仓不会因命名相同获得此身份。

### 2. HTTP API 能力与高级对账扩展（`http_portfolio`）

数量范围必须使用 `sources` 明确操作、代码字段和数量字段，成交重建使用互斥的 `positions`。已知标的用 `instruments` 或 `instrument_prefixes` 指定市场、代码、类别和币种。未知资产保留原代码，使用独立的 `unknown_market` 与 `unknown_currency`，禁止替换成猜测的可交易代码。旧式单来源字段和非空 `assets` 映射会被拒绝。当前签名归档中无意义的空占位字段不会产生任何读取行为。

[可运行示例](../../backend/connector_v3/examples/standalone.py)复用 [API 示例](../../backend/connector_v3/examples/api/manifest.json) 的合成余额，下面是同一范围的核心声明。启用映射时还需声明 `http.instruments.v1`，同步更新 Wasm 的候选结果和正反样本。

```json
{
  "evidence": ["inventory"],
  "sources": [{"operation": "inventory", "symbol": "symbol", "quantities": ["quantity"]}],
  "market": "unmapped_synthetic",
  "category": "crypto",
  "unknown_market": "unmapped_synthetic",
  "unknown_currency": "USD"
}
```

声明流水时必须指定 `lookback_days`（1 到 89 天）和 `quote_asset`。声明合并成本时必须指定 `costs.reward_group`。宿主验证窗口上限、授权范围和完整性，奖励组名称由包提供。

- **网络与鉴权隔离**：所有请求须指向签名清单声明的精确公网 HTTPS `origin`（拒绝内网/保留地址与任何 HTTP 重定向，DNS 解析校验公网 IP 后固定连接并验证 TLS 证书，单次运行最多 200 次请求且保持最小 100ms 节流间隔）。支持 HMAC 查询签名、Header / Bearer 注入，以及同源公开时间端点的单次时钟偏差校准重试；启用 `http.response_errors.v1` 后，还可在 `HttpSpec.response_errors` 中将 HTTP 200 JSON 业务错误字段（如权限不足、凭证无效、IP/地区/合规限制、限流、时间窗超限、非只读密钥或不支持的账户模式）映射为宿主固定诊断码，绝不向界面暴露原始远端响应文本。
- **连接复用**：同一次采集的 HTTP 操作在独立于 Wasm 的受限进程中按原顺序执行。相同 HTTPS 主机、代理与解析方式可在 30 秒内复用已核验的公网 IP 和连接。切换目标或网络路径、超过时限后重新解析和校验，每次请求仍独立鉴权，响应 Cookie 不带入下一次请求。取消、超时或运行结束时回收进程。
- 宿主完成持仓核验后，逐个标的获取可选报价。某个标的询价失败时，其数量保留，价格与估值留空。若该请求导致进程退出，下一个标的可按需启动新进程，沿用本次运行剩余的请求次数、节流间隔和截止时间。取消任务或必需核验失败仍会中止同步。
- **两轮双读与扩展能力按需声明**：
  - **分页核验**：支持游标分页（`cursor`）与严格页码分页（`http.numbered_pages.v1`），首末核验稳定账户身份与 `readOnly` 标志，并连续完整读取两轮确保期间无变动。
  - **多源求和与混合标的映射**：`http.quantity_sources.v1` 支持多字段相加（如 `free + locked`）或多子来源聚合；`http.instruments.v1` 与 `http.inventory_filters.v1` 支持按精确代码或前缀规则（如 `EQ_`）在同一钱包中安全区分加密资产、稳定币与美股标的。
  - **计息增长与变动元数据豁免**：`http.accrual.v1` 精确核验两轮读取间理财余额增量等于累计收益计数器增量；`http.variable_fields.v1` 允许已成对校验的行情估值元数据在两轮间随市价微动；`http.conditional_empty.v1` 支持特定账户模式下空字符串与零值条件断言（如 Bybit 逐仓无借款币种的 `accruedInterest`）。
  - **理财凭证去重**：`portfolio.representations.v1` 与 `portfolio.representation_prefixes.v1` 支持在同账户、同连接同时读取底层本金时，自动排除对应凭证份额（如 `LD*` 或自定义前缀）的重复估值并保留对账留痕；前缀规则支持声明受限 `suffix_first`、`suffix_characters` 与 `exclude_symbols` 例外名单。
  - **基线重建、报价与流水成本能力**：提供 `portfolio.baseline.v1`、`http.position_reconstruction.v1`、`http.position_quotes.v1` / `http.quantity_quotes.v1`、`http.activity.v1`（含 `activity_pages`、`activity_split`、`activity_transforms`）及 `portfolio.pooled_costs.v1`（含 `http.pooled_temporal.v1`）供复杂历史成交重建与多钱包合并成本核验使用；支持 `checkpoint.v1` 存储受 DPAPI/AES-GCM 保护的小型绑定游标。

### 3. 受控浏览器 DOM 能力（`browser.v1` / `browser_portfolio`）

- **沙箱子框架与白名单网络**：宿主在独立临时 Edge 上下文中将来源页面置于跨源同站沙箱子框架内（附加 `sandbox allow-scripts allow-same-origin allow-forms`，拦截顶层外部协议跳转、弹窗、下载与文件上传），仅放行清单声明的精确域名、路径与 MIME 类型。
- **隔离世界读取与八次账本核验**：DOM 选择器仅支持受限 CSS 子集，在 Chromium 隔离世界中只读提取可见文本，严禁读取输入框或回显会话令牌。`browser_portfolio` 强制核验同一文档代次下间隔不少于 `settle_ms`（500–2,000 ms）的连续两轮 `[身份, 汇总, 明细, 身份]` 共八次观测完全一致且明细市值之和严格等于页头总额。手动确认时用户可选择是否由宿主加密保存登录状态（`save_browser_session`）。

### 4. Windows 桌面 UIA 能力（`desktop` / `desktop_balances` / `desktop_positions`）

- **窗口与前台安全守卫**：绑定目标进程可执行文件名、完整窗口标题与起始页面（`start_page`），仅暴露不透明控件句柄与受限元数据（完整跳过密码框与可编辑输入子树），无键盘输入或任意坐标鼠标点击接口。读取期间逐步核验目标窗口处于前台且系统未锁屏，一旦失焦立即中止。
- 首次读取带路由声明、无守卫的完整窗口时，若整个窗口只有文档外壳与无名容器，宿主最多重新读取两次。文档内外的表格、按钮和文本均视为页面内容，直接交给适配包判断。后续读取、守卫检查和控件操作不会触发这项重试。
- **股票与现金独立证明**：
  - `desktop_positions`：核验表头、分组计数（支持受限声明式 `count_modes` 校验任意分组汇总与逐组对应关系）、刷新后连续两次完整表格读取一致及账户前后一致；启用 `desktop.closed_positions.v1` 时，允许在验证完整原始行数后自动排除连续两次数量和市值均为 `0` 的已清仓证券行。
  - `desktop_balances`：前后核验同一稳定账户号，连续两次读取美元现金组成项并交叉核验总额恒等关系。

---

## 六、版本对比、排错诊断与参考实现

### 1. 升级打包前对比权限差异（`cli diff`）

在发布新版本适配包前，可使用 `diff` 子命令离线对比新旧两个签名包的版本、Wasm 变化及触发重新授权的权限顶层字段（不打印敏感样本内容）：

```powershell
.\.venv\Scripts\python.exe -m backend.connector_v3.cli diff old-1.0.0.folio-adapter new-1.1.0.folio-adapter --host-version 0.5.4
```

### 2. 回放失败时的结构化诊断码

当 `init`、`pack` 或 `test` 失败时，CLI 会在标准错误输出一行有界 JSON 诊断信息（如 `{"diagnostic":{"completed_operations":1,"reason":"result","stage":"replay_compare","test_index":1}}`）：

- `project_*` 阶段：检查目标目录是否已存在、清单字段约束或本地模板文件完整性；
- `replay_fixture` / `replay_run` 阶段：按 `test_index`（从 1 起算，对应 `manifest.tests` 顺序）检查第 `completed_operations + 1` 个模拟请求的操作名、参数是否与 `transcript` 严格一致；
- `replay_expected` / `replay_compare` 阶段：检查是否有未消费的多余 `transcript` 观测，或 Wasm 输出候选与宿主独立证明重建结果存在差异。

### 3. 仓库内置完整参考实现

开发真实连接器时，可直接对照仓库内四个经过完整签发验证的生产级协议 3 包源码：

- **盈立 SG（桌面 UIA + 日结单 PDF/邮件）**：[`backend/connector_v3/packages/usmart/`](../../backend/connector_v3/packages/usmart/README.md)
- **微信理财通（多页资产证明 PDF/邮件 + 网页扫码）**：[`backend/connector_v3/packages/licaitong/`](../../backend/connector_v3/packages/licaitong/README.md)
- **币安（多钱包 API + 混合标的映射 + 理财凭证去重）**：[`backend/connector_v3/packages/binance/`](../../backend/connector_v3/packages/binance/README.md)
- **Bybit 国际版（多范围可选 API + 逐仓纯现货边界校验）**：[`backend/connector_v3/packages/bybit/`](../../backend/connector_v3/packages/bybit/README.md)
