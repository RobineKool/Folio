# 阶段七的独立合成来源

2026-11-04：新增[可部署的 Worker 合成来源材料](https-worker/README.md)，正常 API/网页版本和身份契约已做离线对照，尚未部署。后续网络验收使用用户选定的公网托管环境；下文临时隧道是原阶段七的历史复现背景，不按其说明重新开启旧隧道。本轮不改网络守卫，也不把本地材料核对记为最终 HTTPS 验收通过。

本目录是开发验收工具，不是宿主能力或适配包内容。所有账户、Key、资产和金额都是合成数据；不得把用户凭证或旧数据库复制到这里。这些工具本身通过不等于四类端到端验收通过。

## 来源

- `source_server.py`：仅绑定回环地址的独立 HTTP 来源，无 Vault/宿主导入，无文件服务或配置写入路由。`/health` 和 `/assets` 公开；API 只接受固定假 Key `SYNTHETIC-API-KEY`，不记录请求头和响应内容。
- `SyntheticPortfolio`：独立 WPF 测试程序，窗口 `Synthetic Portfolio SDK`，只显示假账户 `12345678`。现金为 `25.50 + 2.50 = 128.00 - 100.00 = 28.00 USD`，无交易或网络功能。默认读取 exe 同目录的 `source-state.json`，也支持 `--state ABS_PATH`；状态无效时显示错误，不显示旧数据。
- 结单是独立 JSON 文件：`statement-v1.json` 使用 `account/as_of/complete/kind/holdings/totals`，`statement-v2.json` 使用 `owner/cutoff/closed/shape/positions/summaries`。测试时复制到本次临时目录，不放在生产数据目录。

状态文件最多 4096 字节，仅允许 `api/web/desktop` 的 `v1/v2`、`identity` 的 `same/changed` 以及代码列出的故障枚举。默认全 v1、身份相同、无故障。网页总额 `125.30 USD`，两行 `100.10 + 25.20`；API 是三个假币，数量字符串 `1.2300 / 2 / 0.50`。网页、API 和桌面身份互不混用。

```powershell
Copy-Item -LiteralPath tests/fixtures/connector_lab/state-v1.json -Destination ABS_STATE_JSON
.venv/Scripts/python.exe tests/fixtures/connector_lab/source_server.py --state ABS_STATE_JSON --port 18896
dotnet build tests/fixtures/connector_lab/SyntheticPortfolio/SyntheticPortfolio.csproj --configfile tests/fixtures/connector_lab/nuget.config -p:BaseIntermediateOutputPath=ABS_TMP_OBJ/ --output ABS_TMP_DESKTOP -c Release
Copy-Item -LiteralPath ABS_STATE_JSON -Destination ABS_TMP_DESKTOP/source-state.json
```

桌面程序用原生窗口启动，读取使用正式 UIA 驱动。`nuget.config` 清空外部源；需要本机已安装 .NET 10 SDK/WindowsDesktop 引用包。中间文件保留在指定临时目录，目录内已有 obj/bin 已忽略，不要求删除。

API/网页使用临时公开 HTTPS 地址转发到这个合成来源，正式网络守卫、证书验证和 DNS 检查始终开启；不能改 hosts、代理、防护或放行私有 IP。隧道只能指向 18896 的合成服务，不能指向宿主或用户服务。临时域名失效后新建隧道并用新域名重新生成包；不要把旧域名视为持续可用服务。来源的 v1/v2 改变通过本地状态文件控制，无公开控制接口。

## 四个独立开发项目

```powershell
.venv/Scripts/python.exe tests/fixtures/connector_lab/prepare_packages.py --repo ABS_REPO --work ABS_NEW_TMP_WORK --origin https://EXACT_PUBLIC_ORIGIN
```

命令实际调用 `cli init/keygen/pack/validate/test` 和离线锁定的 Cargo MSVC 编译器。四个新 ID 是 `dev.independent.stage7.file/api/web/desktop`，私钥分别保存在工作目录的 `keys/`，项目和归档分开保存。新项目包含自己的 SDK 源，不复制预编译 Wasm。最终 `PACKAGES.json` 只记录公钥、摘要和路径；没有官方签名例外。重复执行只接受同一来源、具有匹配 OWNER 标记的本次目录，已有归档仍检查签名、ID/版本和非官方发布者。

当前机器的 Rust 路径约定为 `tmp/connector-toolchain/{cargo,rustup}`、工具链 `1.85.0-x86_64-pc-windows-msvc`，不同机器先准备对应工具链。私钥、编译目标、签名包和运行日志不提交。

## 冻结与隔离宿主

```powershell
.venv/Scripts/python.exe tests/fixtures/connector_lab/freeze_host.py create --repo ABS_REPO --output ABS_NEW_HOST
.venv/Scripts/python.exe tests/fixtures/connector_lab/freeze_host.py verify ABS_HOST --manifest-sha256 EXPECTED_SHA256
.venv/Scripts/python.exe tests/fixtures/connector_lab/run_host.py --host ABS_HOST --manifest-sha256 EXPECTED_SHA256 --data ABS_NEW_SYNTHETIC_DATA --port 8796
```

这是源码开发构建，不是正式安装包。创建前要求宿主源码已提交、前端已构建；复制宿主/前端资源并记录逐文件摘要、通用能力、Python 依赖/解释器和 Edge 二进制，排除用户数据和测试。独立登记 manifest 摘要；启动和实验前后使用该摘要核验，不能重新签认中途变更的 manifest。runner 与 verifier 本身也在摘要保护内。

数据目录必须新建，或显式 `--resume` 同一带有完全匹配标记的合成目录。禁止 8794/8765，自动行情关闭，不导入旧库。实际 ConnectorService、网络、BrowserWorker、UIA、计划和事务保持原实现。中途需改宿主时停止该批实验，记录失败并重新冻结后重跑，不能记成“仅换包”。

基础设施测试：

```powershell
.venv/Scripts/python.exe -m pytest tests/test_connector_lab_sources.py tests/test_connector_lab_freeze.py -q --tb=short
```

这些测试验证来源契约和摘要篡改检测，不替代原生浏览器/桌面、五步界面、更新或恶意包的独立实验。关闭时仅停止本次登记且进程身份仍匹配的进程；用户端口、浏览器标签和其他程序保持。

## 运行中宿主的真实接口实验

`exercise_http.py` 不导入后端，不打开 Vault，不替换 Wasm、网络、驱动、调度器或事务。仅连接 8796，核验合成实例标签、带对应 manifest 摘要的数据目录标记以及新包 ID。HTTP 会话 Token 仅在内存中使用，不打印或写入报告。只使用固定假 API Key，不读取真实密钥文件。

```powershell
$stage7Common=@('--repo','ABS_REPO','--work','ABS_OWNED_PROJECT_WORK','--data','ABS_SYNTHETIC_DATA','--state','ABS_TMP/stage7-source-20261025/state.json','--manifest-sha256','EXPECTED_SHA256')
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_http.py @stage7Common --phase baseline
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_http.py @stage7Common --phase faults
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_http.py @stage7Common --phase schedule --kind api
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_http.py @stage7Common --phase schedule --kind web
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_http.py @stage7Common --phase schedule --kind desktop
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_http.py @stage7Common --phase lifecycle --only --kind file
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_http.py @stage7Common --phase observe --kind web --label before-ui-confirm --rows 0 --imports 0
```

这是本次具体实验的驱动，不是面向用户数据的通用 CLI。故障状态文件只允许当前登记的 `stage7-source-20261025/state.json` 路径形状；传入前先核对它属于本次来源。baseline 安装/配置文件和 API 两类，检查确认前、重复、取消及文件仅手动；faults 改本次合成来源，异常也在 finally 恢复正常状态。不要与同一连接的界面修改并发。

五步界面另外通过真实浏览器操作。网页/桌面先完成首次确认，才能执行各自的 schedule；桌面任务期间须让独立合成窗口可见且处于前台，自动任务不会抢前台。schedule 设置下一 UTC 整分钟的 daily 计划，等实际调度器的导入记录，最多 250 秒，最后关闭计划。人工直接调用 preview/commit 不计为自动任务成功。

lifecycle 通过正式接口卸载和重装，仅作用于四个合成包；核对原持仓/历史保留、授权和计划撤销、旧 API 凭证不可复用、重新授权后才能读取。`--only --kind` 可逐类执行，省略则顺序执行四类；桌面段之前恢复合成窗口前台。observe 只读记录界面确认前后的行数、导入计数、公开授权状态和纯合成金额。

每个步骤实时保存 `HTTP-*.json`，成功标记、终态和日志须一起检查。失败报告不能记为通过；复测前把已有报告和日志留为独立 attempt 文件，不能覆盖失败证据。接口实验可补足运行、调度和生命周期依据，不能替代五步界面、原生来源或更新包实验。

## 只更新包的来源格式实验

`prepare_updates.py` 从独立 v1 项目复制源和项目内 SDK，保留原项目、归档及密钥，生成 v2 项目并实际离线编译、pack/validate/test/diff。文件修改字段声明及项目内 SDK 的取值；API 改路径、响应字段、从 0 开始的页码和每页一项的有界算法；网页只改 DOM 声明，Wasm 不变；桌面改标签和包内独立证明。样本的 receipt 随拆页重排，正常、空仓、精确大数和原有反例仍须回放通过。

```powershell
.venv/Scripts/python.exe tests/fixtures/connector_lab/prepare_updates.py --repo ABS_REPO --work ABS_WORK
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_updates.py @stage7Common --phase formats --only --kind file
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_updates.py @stage7Common --phase formats --only --kind api
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_updates.py @stage7Common --phase formats --only --kind web
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_updates.py @stage7Common --phase formats --only --kind desktop
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_updates.py @stage7Common --phase rollback --only --kind file
```

每个 formats 先记录当前合成持仓/导入计数，再切来源为 v2，要求旧包返回对应格式错误；TIMEOUT、前台未就绪或登录错误不能冒充格式拒绝。旧权限摘要安装新版须拒绝且状态不变；正确确认后旧 grant/verified 撤销、计划关闭。重新授权和首次确认后，来源数值、未知字段、身份及包摘要须一致；API 的旧请求用途绑定失效，必须重新填写假 Key。

rollback 经正式 action 接口预览已有旧版本，再确认旧权限摘要。回退不能自动恢复授权或计划；改回 v1 来源、重新核对后读取旧格式，再升级并读取 v2，前后当前持仓值一致。四类逐一运行，桌面段保持本次合成窗口前台。

临时隧道进程停止后域名会失效。恢复同一冻结宿主和带标记的合成库前先重新 verify，普通托管会话启动来源/隧道，生产网络守卫核验新 HTTPS。不要把网络失效算成来源格式变化。此时先签发仅更新来源域名的网络包 **0.1.1**，明确再次授权并从 v1 来源成功读取；文件/桌面不受域名影响。之后网络格式包使用 **0.2.1**，不重签已存在的 0.1.0/0.2.0 版本。

```powershell
.venv/Scripts/python.exe tests/fixtures/connector_lab/rebase_origin.py --repo ABS_REPO --work ABS_WORK --origin https://NEW_PUBLIC_ORIGIN
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_updates.py @stage7Common --phase rebase --base-index PACKAGES-REBASE.json
.venv/Scripts/python.exe tests/fixtures/connector_lab/prepare_updates.py --repo ABS_REPO --work ABS_WORK --base-index PACKAGES-REBASE.json --version 0.2.1 --output-index UPDATES-REBASE.json --network-only
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_updates.py @stage7Common --phase formats --only --kind api --base-index PACKAGES-REBASE.json --update-index UPDATES-REBASE.json
```

`--network-only` 保留原文件/桌面 0.2.0 元数据；对网页使用相同两个 index 参数。回退时也使用对应新 index，避免回退到已失效的开发域名。`OWNER` 与 `UPDATE_OWNER` 标记核对本次目录；已有归档的签名/ID/版本/发布者必须一致，不覆盖原签名包。

`prepare_authority.py` 另从 API v2 构建 **0.3.0**（两项 HTTPS 响应上限由 64 KiB 扩到 128 KiB）及 **0.4.0**（同操作声明、另一个新开发发布者和 author）；实际 CLI diff 分别显示 operations 变化和发布者/author 变化，Wasm 保持。author 也被生产权限摘要绑定，所以 0.4.0 的摘要同时变化，不能称为摘要不变。`exercise_updates.py --phase authority` 要求增权时旧摘要拒绝、换发布者时即便使用正确新摘要、未 renew_trust 仍拒绝；失败时原包/凭证/持仓不变，确认后旧授权撤销。仅提高响应上限不改变发布者或请求用途，假 Key 仍可保留，但必须重新授权后才能使用；换发布者会清除旧专用凭证，重新授权仍须新填假 Key 才能读取。两类候选均不添加主程序策略或能力。

```powershell
.venv/Scripts/python.exe tests/fixtures/connector_lab/prepare_authority.py --repo ABS_REPO --work ABS_WORK --index UPDATES-REBASE.json
.venv/Scripts/python.exe tests/fixtures/connector_lab/exercise_updates.py @stage7Common --phase authority --base-index PACKAGES-REBASE.json --update-index UPDATES-REBASE.json
```

以上是复现方式；是否通过必须检查对应 `HTTP-formats/rollback/authority*.json` 的 complete、case、实际日志及宿主实验前后 verify。执行工具不会把部分成功改写为完成，也不会因为宿主需要修复而自行重新登记冻结摘要。
