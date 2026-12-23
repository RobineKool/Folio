# 理财通协议 3 开发源

当前随附包 2.1.0 要求 Folio 0.6.0。资产证明声明同份额成本人工沿用，网页声明先读取汇总。

PDF 和邮件核验资产证明的身份、份额与市值。网页读取市值和来源收益，昵称不足以唯一识别账户，继续只允许手动核对。证明与网页覆盖同一批基金，不能当成两笔资产相加。发行回放使用合成样本，不能证明本次已经登录官网。

历史版本 **2.0.2 随附包**，包含网页/PDF/邮件共同清单、实际 Wasm、依赖锁定及十四份合成回放。2.0.1 的 PDF、邮件和手动网页正常路径有历史验收记录。2.0.2 只补充同一官网 `.www.tencentwm.com` 域 Cookie 的保存声明，Wasm、财务证明及网络请求规则不变。2026-11-04 原编译宿主加此签名包经用户重新授权、扫码保存后，下一次立即同步免扫码完整预览及取消通过；定点回归和元数据读回另列，官网仍可使会话过期。

该声明使用通用 `paged_portfolio` 证明和 `file.paged_portfolio.v1` 能力，保留旧资产证明解析的逐页页码/编号、完整截止时分秒、账户、连续行号、份额精度及人民币汇总检查。份额和查询市值来自原文，净值、净值日期、成本及已交收份额保持未知；风险待分类。

`connector.rs` 在无导入的 Wasm 中分派包内解析与工作流：文件逐页核对；邮件按用户确认的 From/主题查询，按文件摘要去重，核对全部不同附件的同一来源账户，按完整截止时间保存最新与历史。两个不同文件具有相同截止时间时拒绝任意择一。`web.rs` 编排打开来源、限次等待扫码、两轮八份身份/汇总/明细观察及稳定等待，并解析七行基金。附件密码、邮箱凭证、浏览器会话和磁盘路径由宿主管理，不进入客体。

平台标签、正则、时区、分类和说明均在包内，宿主不根据理财通 ID 分派解析。`certificate-proof.json` 是独立核验的可读声明，与生成清单中的副本一致。`positions_match: first` 与旧解析器的区段选择一致；`headers` 允许续页重复表头，逐页编号和连续行号仍必须通过。文档编号标签保持原有大小写兼容。

十四份回放覆盖原八种证书/邮件场景，以及网页、总额不符、空表、未知产品、身份变化与第二轮变化。财务期望为固定合成输入，并对照未修改的旧解析器，不从 Wasm 输出反填。测试包含实际加密 PDF、真实 Wasm/受限 Edge/独立证明/通用服务，以及网页和证书 1000 行原计算预算；浏览器来源均为合成数据，不包含实际登录或私人文档。

从仓库根目录执行：

```powershell
.venv/Scripts/python.exe backend/connector_v3/packages/licaitong/web_source.py
.venv/Scripts/python.exe backend/connector_v3/packages/licaitong/web_network.py
.venv/Scripts/python.exe backend/connector_v3/packages/licaitong/generate.py
./backend/connector_v3/build.ps1 -Project backend/connector_v3/packages/licaitong
$env:RUN_CONNECTOR_BROWSER_TESTS='1' # Windows：包括实际合成 Edge/受限作业实验
.venv/Scripts/python.exe -m pytest tests/test_connector_v3_licaitong.py tests/test_connector_v3_licaitong_web.py tests/test_connector_v3_licaitong_web_source.py -q
```

构建需本机可用 Rust 链接工具及 wasm32-unknown-unknown 目标。本机验证使用独立 Rust 1.85.0 MSVC 环境，不修改全局工具链。`generate.py` 只生成本目录的清单和合成回放；Wasm 构建依赖 `Cargo.lock` 和既有 SDK。`org.folio.*` 保留给官方发布者，第三方开发应改用自己的包 ID 和密钥；主程序执行相同通用能力及核验。

财务规则有合成网页/PDF/邮件与冻结旧解析器对照，真实来源正常路径另按本轮台账记录。成本沿用建议需人工确认两份立即相邻证明间没有成本活动，不会自动复制成本；演练成本不代表来源实际成本。旧副本迁移等历史验收按用户修订范围保留，不把未测写成通过。网页昵称仍是弱身份，不能用证书账户编号替代，也不能开启自动计划。

网页组件源码另见 `web_source.py`、`web-layout.json` 和 `web-proof.json`。它们将官方资产页的固定选择器、七行基金结构、支持区段、原始收益标签、未知标记及明细/汇总核对放入包目录；合成 DOM 至独立证明与冻结旧解析器对照通过，仍只产生 weak 昵称身份，未知份额、净值及成本保持空。1000 行上限在隔离核验进程内通过，1001 行、重复/未知产品、缺行和客体变造拒绝。页头收益保留原值，不用明细之和替换。

实现与使用说明见[网页扫码与桌面读取专题](../../../../docs/guides/live-sync.md)。
