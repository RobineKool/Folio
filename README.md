<div align="center">

# Folio 持仓簿

**同时在多个平台投资，不知道具体的仓位情况？Folio持仓簿就是为你准备的。**

**Folio 持仓簿可以把分散在不同账户里的资产，放进一张清晰的本地持仓簿。**

Windows 本地运行 · 多平台持仓汇总 · 资产配置与成本盈亏 · 密码加密备份

[快速开始](#quick-start) · [核心功能演示](#demo) · [支持的平台](#sources) · [完整图文教程](docs/user-guide.md) · [文档中心](docs/README.md)

</div>

![Folio 持仓簿：净资产、资产配置环形图、风险分布与待处理提醒](docs/screenshots/v0.5.4/overview.jpg)

**Folio 持仓簿**（当前版本 **0.6.4**）是一款面向个人投资者的本地资产对账与统计面板。你可以将分散在券商、基金平台、加密交易所与银行卡里的股票、基金、加密资产和场外现金汇总到一处，直观查看资产配置比例、逐项核对持仓成本与浮动盈亏，并清晰追溯每一笔数据的账户、来源与时间戳。

**无需安装平台适配包也可以使用六个页面。** 你可以手工记账、分析盈亏、管理标签、查询历史和恢复备份。导入签名包后，Folio 会列出该平台的账户选项、分区和同步任务。你决定授权哪些范围，主程序独立核对来源后再入账。行情可单独选择和关闭。开发者可从[协议及可运行示例](docs/development/connectors-v3.md#微内核的扩展约定)开始。

所有持仓快照与专用凭证均加密保存在你自己的电脑上（`Windows DPAPI + AES-256-GCM`），PDF 与 CSV 文件完全在本机隔离解析；平台同步和行情请求按授权联网。软件默认检查正式版更新，可在设置中关闭。**程序专注于记录与核对，不包含任何交易下单或提现转账功能。**

---

## 一眼看全全局，也能逐笔核对细节

| 你关心的日常问题 | Folio 持仓簿提供的能力 |
| --- | --- |
| **钱分散在哪些账户和资产里？** | 跨平台、多账户、多币种自动折算汇总（支持 `USD / CNY / HKD / SGD`），环形图悬停即看组内标的占比与风险分布 |
| **手里的仓位到底赚了多少？** | 严格区分持仓浮盈、平台来源收益与净资产曲线；支持加减仓**便捷成本核对**、结单自动成本与份额未变成本沿用，未知值绝不补零 |
| **卖出后赚了多少、亏了多少？** | 使用[已实现盈亏（实验）](docs/guides/cost-automation.md#realized)逐笔记录，或在减仓核对时一并记入。可按原币筛选，选择「全部」时各币种分别汇总 |
| **这笔数据是什么时候、从哪来的？** | 所有同步与文件导入均**先预览核对、确认后再入账**；完整保留导入历史与同步日志，误导入可一键回退上一份快照 |
| **怎么按自己的投资逻辑归类？** | 自定义多组彩色书签标签（如“长期储备”“观察仓”“备用金”），支持多标签组合筛选、小额碎股隐藏与列表/卡片双视图 |
| **换电脑或重装系统怎么办？** | 导出独立密码保护的 `.folio` 加密备份，恢复前先只读预览“将新增”与“已有保留”记录，核对无误再合并恢复 |
| **我用的平台还没内置怎么办？** | 开放 **连接器协议 3 SDK**，支持直接导入社区开发者签名的第三方 `.folio-adapter` 适配包；审阅发布者指纹与只读权限范围后一键扩展更多平台 |

---

<a id="quick-start"></a>
## 快速开始

### 方式一：Windows 安装包（推荐，免装环境）

面向 **64 位 Windows 10 / 11**，无需安装 Python 或 Node.js，采用当前用户级离线安装（无需管理员权限）：

1. 前往 [GitHub Releases](https://github.com/RobineKool/Folio/releases/latest) 下载 `Folio-0.6.4-windows-x64-setup.exe`（可对照同页 `SHA256SUMS.txt` 核对校验值）。
2. 双击运行安装程序；安装向导默认安装至 `%LOCALAPPDATA%\Programs\Folio`，可按需自定义安装路径（需当前用户有写入权限且独立于数据目录）并勾选 **创建桌面快捷方式**，安装完成页可直接勾选立即启动。
3. **日常启动**：从 **开始菜单 → Folio 持仓簿** 或 **桌面快捷方式** 直接打开即可（数据默认加密保存在 `%LOCALAPPDATA%\Folio\data`，覆盖升级与卸载均保留）。

> **软件更新**：在「06 备份与设置 → 软件更新」管理，经典界面位于「连接与同步 → 连接设置」。默认启动后及每 6 小时检查 GitHub 正式版，安装版后台下载并校验发布者签名，正常从托盘退出后自动覆盖原安装目录。关闭开关会取消待安装任务，仍可手动检查与下载。源码版只提示新版本。

> **SmartScreen 提示说明**：社区构建安装包未购买商业代码签名（Authenticode），首次运行若弹出 Windows SmartScreen 提示，核对 `SHA256SUMS.txt` 无误后点击 **“更多信息 → 仍要运行”** 即可（请勿为此关闭系统防护软件）。自行构建安装包请参阅 [Windows 安装包指南](docs/maintenance/windows-installer.md)。

### 方式二：从源码一键运行

若希望从源码自行审查并运行，请先在 **64 位 Windows 10 / 11** 上安装以下环境并确认命令行可正常调用：

- **Python 3.12+（64 位）**，包含 `pip`
- **Node.js 22.18+**，包含 `npm`

克隆或解压本仓库源码到本地目录后，直接双击项目根目录中的 **`启动持仓簿.cmd`**，或在 PowerShell 中运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

- **首次启动**：自动在本地创建 `.venv` 虚拟环境、按锁文件安装依赖并编译前端静态页面（需联网，约数分钟），准备就绪后自动在浏览器打开面板。
- **日常启动**：直接复用本机已准备好的环境秒开；仅当依赖锁文件或前端源码发生变化时，启动器才会按需增量更新。如需手动修复或重建环境，可执行：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
  ```
  （本机安装了多个 Python 版本时，可向 `start.ps1` 或 `setup.ps1` 传入 `-Python 'C:\Python314\python.exe'` 指定解释器路径。）

### 启动后三步上手

浏览器默认打开本机地址：<http://127.0.0.1:8765/>（可在 `06 备份与设置 → 界面` 随时切换新界面与经典界面，或调整海浪转场与涨退潮高亮动效）。

建议首次按以下顺序体验：

1. **先用合成数据试记一笔**：点击总览右上角 **+ 导入持仓**，按 [用户操作指南中的两行演练 CSV](docs/user-guide.md#practice) 体验预览与保存，无需任何真实密钥。
2. **按需接入常用平台**：进入 **05 平台与适配包** 审阅并安装对应平台包，通过五步向导配置账户、核对首次完整预览后保存。
3. **养成加密备份习惯**：进入 **06 备份与设置** 设置 12 位以上密码导出 `.folio` 加密备份，妥善保管备份文件与密码。

> **运行小贴士**：关闭浏览器标签页后，持仓簿仍会在 Windows 系统托盘后台运行以支持定时任务；如需完全退出程序，请使用系统托盘图标右键菜单中的 **退出**。若希望完全离线演练，可在 `04 账户与同步 → 行情与估值 → 设置` 中将价格更新频率也改为“仅手动”。

---

<a id="demo"></a>
## 核心功能演示

> 以下演示均基于纯合成演示数据实录（不含任何真实账户或凭证）。

### 1. 深海沉浸界面与六大功能页一览

总览、盈亏分析、分类与标签、账户与同步、平台与适配包、备份与设置六大模块清晰分区。新界面默认根据设备配置自动选择动效模式，也可在「备份与设置 → 界面」手动选择完整或精简动效、调整海浪转场或切换经典界面。

![界面演示：深海风格六大功能页海浪转场与模块切换](docs/screenshots/demos/ui-overview.gif)

### 2. 多平台账户配置与同步任务

按平台走通五步配置向导：选择或新建本地账户、勾选所需同步方式（API / 结单邮件 / PDF / 网页扫码 / 桌面读取）、审阅只读权限说明、**首次完整预览核对明细后再确认入账**。所有连接默认手动同步，支持为具备后台能力的来源按需设置定时计划。

![操作演示：通过五步向导配置平台同步任务、首次核对并设置计划](docs/screenshots/demos/sync-tasks.gif)

[查看平台连接与同步全攻略 →](docs/guides/platform-connections.md)

### 3. 全局资产配置与多维筛选

悬停或点击资产配置环形图即可查看组内标的占比并联动筛选；在持仓明细中支持按资产类型、所属平台、风险等级、币种、自定义标签与小额隐藏多条件组合过滤，并可随时输入代码或名称快速定位标的。

![操作演示：环形图联动筛选、多条件过滤器与标的代码搜索](docs/screenshots/demos/filter-holdings.gif)

[查看日常浏览与整理教程 →](docs/user-guide.md#daily)

### 4. 自定义彩色书签标签整理资产

按自己的投资逻辑建立多组彩色书签标签（例如「持有策略：长期持有 / 短期交易」「资金用途：逢低加仓 / 可抄底子弹」「AI 相关性」），支持列表与卡片双视图自由切换，给标的打标后即可在筛选栏一键汇总对应仓位。

![操作演示：切换卡片视图、为标的添加自定义书签标签并按标签筛选](docs/screenshots/demos/custom-tags.gif)

### 5. 持仓成本核对与盈亏分析

针对部分不自带买入成本的同步来源，可在「盈亏分析」或持仓详情中随时补充总成本或单位成本价，实时重算浮动盈亏、收益率与成本覆盖率；配合多日净资产趋势曲线与加减仓「便捷成本核对」，未知成本绝不静默补零。

![操作演示：在盈亏分析页补充持仓成本并实时更新浮动盈亏](docs/screenshots/demos/cost-pnl.gif)

[查看成本核算与盈亏分析指南 →](docs/guides/cost-automation.md)

### 6. 标准 CSV 随时导入与导出

除平台直连外，随时可以通过标准 UTF-8 CSV 批量导入其他平台的持仓快照（同样坚持**先预览核对、确认后再入账**），也可一键将整理好的当前持仓导出为 CSV 明细，方便二次复盘或归档。

![操作演示：通过 CSV 导入新组合预览入账，并一键导出持仓明细](docs/screenshots/demos/csv-import-export.gif)

### 7. 加密备份与跨设备恢复

本版只接入协议 3 平台包，并只恢复格式 3 的便携备份。发现旧平台账本时会停止加载。请保留旧数据目录，使用 `FOLIO_DATA_DIR` 指向独立空目录即可新建账本。

更换电脑或重装系统时，设置 12 位以上独立密码即可导出 `.folio` 加密备份；在新设备恢复前会先只读预览将新增与已有保留记录，确认无误再合并恢复（恢复后按需同步一次汇率与行情即可刷新最新估值）。备份文件不包含 API 密钥、邮箱授权码、PDF 密码或浏览器会话。

![操作演示：设置独立密码导出 .folio 加密备份并在新环境预览恢复](docs/screenshots/demos/backup-restore.gif)

<a id="community-adapters"></a>
### 8. 通过社区适配包，安全扩展更多平台

除内置的 **盈立 SG、微信理财通、币安** 官方包与 **Bybit** 官方可选包外，Folio 开放了完整的 **[连接器协议 3（SDK）](docs/development/connectors-v3.md)**：

- **无需修改主程序即可支持新平台**：社区开发者可使用官方脚手架（支持只读 HTTP API、结单文件/邮件、受控浏览器与桌面 UIA 等模板）为任意券商、基金平台或交易所开发并签名独立的 `.folio-adapter` 适配包。
- **沙箱隔离与透明审阅**：所有第三方与社区适配包均编译为**无系统/网络导入的 WebAssembly 沙箱**，密钥与会话仅由主程序加密保管，解析结果须通过宿主独立金融证明复核。
- **一键导入、先核对再安装**：在「05 平台与适配包 → 导入适配包」中选择本地 `.folio-adapter` 文件或 HTTPS 地址，逐项审阅**发布者 Ed25519 指纹、声明的只读端点与数据访问范围**后再确认安装。

<table>
<tr>
<td width="50%"><img src="docs/screenshots/v0.5.4/adapter-import.jpg" alt="导入适配包：支持本地 .folio-adapter 文件与 HTTPS 地址导入" /></td>
<td width="50%"><img src="docs/screenshots/v0.5.4/adapter-install.jpg" alt="确认安装：逐项审阅发布者身份、只读接口地址与数据访问范围" /></td>
</tr>
<tr>
<td><b>一键导入官方可选包或社区适配包</b><br/>支持本地 <code>.folio-adapter</code> 文件与 HTTPS 地址导入，导入前自动校验数字签名与版本兼容性。</td>
<td><b>先审阅权限清单，再确认安装</b><br/>清晰列出所有声明的只读接口域名、认证方式与访问边界；包字节或权限变更时须重新确认。</td>
</tr>
</table>

[连接器协议 3（SDK）开发指南](docs/development/connectors-v3.md) · [独立行情扩展指南](docs/development/market-extensions.md)

---

<a id="sources"></a>
## 支持的平台与导入方式

| 平台 / 来源 | 支持的导入与同步方式 | 详细说明入口 |
| --- | --- | --- |
| **盈立证券 SG** | 美股与碎股、独立美元现金桌面读取（已验证 4.6.14.10126），日结单 PDF 文件 / 邮件 | [平台连接攻略](docs/guides/platform-connections.md) · [桌面读取专题](docs/guides/live-sync.md#desktop) |
| **微信理财通** | 多页资产证明 PDF 文件 / 邮件、独立 Edge 网页扫码读取 | [平台连接攻略](docs/guides/platform-connections.md) · [网页扫码专题](docs/guides/live-sync.md#web) |
| **币安 Binance** | 只读 API：现货钱包、非股票资金钱包、Simple Earn、资金钱包真实美股当前数量。另可选择股票成交重建 | [平台连接攻略](docs/guides/platform-connections.md) |
| **Bybit 国际版** | [官方签名可选适配包（2.3.1）](packaging/optional/bybit-accounts-2.3.1.folio-adapter)：`FUND` 资金账户、UTA 2.0 全仓/逐仓纯现货、活期理财与非 LST 链上质押本金 | [平台连接攻略](docs/guides/platform-connections.md) |
| **社区适配包 / 其他平台** | 导入社区开发的第三方 `.folio-adapter` 适配包扩展任意新平台；也支持标准 UTF-8 CSV 批量导入与手动录入 | [社区适配包介绍](#community-adapters) · [协议 3 开发指南](docs/development/connectors-v3.md) · [三分钟演练](docs/user-guide.md#practice) |
| **场外现金** | 独立记录银行卡活期、备用金等尚未被平台统计的现金余额 | [场外现金说明](docs/user-guide.md#connection-schedules) |

> 盈立 SG、微信理财通与币安官方包随程序内置供审阅安装；Bybit 用户可在“平台与适配包 → 导入适配包”中选择仓库内随附的 [`bybit-accounts-2.3.1.folio-adapter`](packaging/optional/bybit-accounts-2.3.1.folio-adapter) 安装（签名清单与版本摘要见 [`packaging/connector-release.json`](packaging/connector-release.json)）。

---

## 文档导航

完整的角色推荐阅读路线与目录结构图请参阅 **[文档中心（`docs/README.md`）](docs/README.md)**：

- **日常使用与进阶专题**：[用户操作指南](docs/user-guide.md) · [平台连接与同步全攻略](docs/guides/platform-connections.md) · [网页扫码与桌面读取专题](docs/guides/live-sync.md) · [成本核算与盈亏分析指南](docs/guides/cost-automation.md) · [Outlook 个人邮箱授权](docs/outlook-setup.md)
- **隐私、安全与配图说明**：[隐私与数据流说明](PRIVACY.md) · [安全边界与问题反馈](SECURITY.md) · [现版本配图说明](docs/screenshots/README.md)
- **扩展开发与打包维护**：[连接器协议 3 开发指南](docs/development/connectors-v3.md) · [Windows 安装包构建](docs/maintenance/windows-installer.md) · [安装与升级验收](docs/maintenance/installer-acceptance.md) · [公开源码与签名维护](docs/maintenance/public-release.md) · [离线股票图标库](docs/maintenance/stock-icons.md)

---

[MIT 开源许可证](LICENSE) · [第三方开源组件与素材声明](THIRD_PARTY_NOTICES.md)
