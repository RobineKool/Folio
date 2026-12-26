# Folio 持仓簿文档中心

[返回项目主页](../README.md)

欢迎来到 **Folio 持仓簿（v0.6.4）** 文档中心。本项目所有文档已按**日常使用、专题进阶、隐私安全、扩展开发与打包维护**重新梳理组织，配图基于 v0.5.4，邮箱、软件更新与币安总览以新版文字说明为准。

---

## 一、推荐阅读顺序（按角色选择）

### 路线 A：我是新用户，想快速上手管理个人资产

1. **[项目主页（README）](../README.md)** —— 3 分钟了解 Folio 能解决什么问题、运行环境要求与一键启动方式。
2. **[用户操作指南（核心主教程）](user-guide.md)** —— 跟随图文步骤完成首次 CSV 演练、浏览筛选持仓、贴书签标签、导出加密备份与自定义海浪动效。
3. **[平台连接与数据同步全攻略](guides/platform-connections.md)** —— 按你实际使用的平台（币安、Bybit、盈立 SG、微信理财通、场外现金）配置连接、投资邮箱与网络代理。
4. **[成本核算与盈亏分析指南](guides/cost-automation.md)** —— 区分持仓浮盈、平台来源收益与净资产曲线，了解加减仓便捷成本核对、[已实现盈亏记录](guides/cost-automation.md#realized)与资产证明成本沿用。

### 路线 B：我需要使用特定同步方式（邮箱 / 网页扫码 / 桌面客户端）

1. **[Outlook 个人邮箱授权指南](outlook-setup.md)** —— 注册个人 Microsoft Entra 应用并通过设备码完成只读结单邮件收取授权（应用内“投资资料邮箱”亦直接调用本文档）。
2. **[网页扫码与桌面客户端读取专题指南](guides/live-sync.md)** —— 了解理财通独立 Edge 扫码弱身份核对、盈立 SG 桌面客户端双任务拆分、4.6.13 清仓行自动识别及前台运行规范。
3. **[隐私与数据流说明](../PRIVACY.md)** & **[安全边界与问题反馈](../SECURITY.md)** —— 了解默认联网行为、完全离线模式开关、DPAPI/AES-GCM 本地加密范围及便携备份边界。

### 路线 C：我是开发者或项目维护者

1. **[连接器协议 3（SDK）开发与架构指南](development/connectors-v3.md)** —— 学习无系统导入 Wasm 状态机、受控能力驱动与四大独立金融证明模型，5 分钟用 CLI 模板构建自定义 `.folio-adapter` 适配包。
2. **[公开源码与签名资源维护指南](maintenance/public-release.md)** —— 掌握公开源码隐私检查脚本（`check-public-source.py`）、官方适配包签名核验与本地归档工具。
3. **[离线股票图标库维护](maintenance/stock-icons.md)** —— 查看 614 个离线证券代码的覆盖规则与校验更新脚本。
4. **[Windows 安装包构建与发版指南](maintenance/windows-installer.md)** & **[安装与升级验收指南](maintenance/installer-acceptance.md)** —— 从源码编译 Windows 安装程序、生成合成验收材料并执行五步标准安装升级验收。
5. [公开行情扩展](development/market-extensions.md)介绍如何添加行情定义、验证摘要并在不安装平台包时更新价格。

---

## 二、现版本文档目录全景结构

```text
Folio/
├── README.md                          # 项目主页：核心特性、快速开始、动态演示与平台一览
├── PRIVACY.md                         # 隐私与数据流：联网行为、各模块数据去向与本地加密边界
├── SECURITY.md                        # 安全边界与漏洞反馈：本地回环信任假设、沙箱边界与反馈规范
├── THIRD_PARTY_NOTICES.md             # 第三方开源组件、字体与证券图标许可声明
└── docs/
    ├── README.md                      # 文档中心导航与推荐阅读顺序（当前页面）
    ├── user-guide.md                  # 用户操作指南（完整图文主教程）
    ├── outlook-setup.md               # Outlook 个人邮箱只读设备码授权指南
    ├── guides/                        # 专题进阶指南
    │   ├── platform-connections.md    # 平台连接与同步全攻略（四大平台 + 共用邮箱 + 网络/TUN 代理 + 行情授权）
    │   ├── live-sync.md               # 网页扫码与桌面客户端读取专题（理财通 Edge 扫码 + 盈立 SG 桌面双任务）
    │   └── cost-automation.md         # 成本核算与盈亏分析指南（口径对比 + 加减仓便捷核对 + 结单/证明成本沿用）
    ├── development/                   # 开发与扩展文档
    │   ├── connectors-v3.md           # 连接器协议 3（SDK）开发与架构参考手册
    │   └── market-extensions.md       # 行情源接口与示例
    ├── maintenance/                   # 构建、验收与仓库维护文档
    │   ├── windows-installer.md       # Windows 安装包构建、离线自检与发版流程
    │   ├── installer-acceptance.md    # 合成验收材料生成与五步标准安装/升级验收指南
    │   ├── public-release.md          # 公开源码隐私自检、官方签名包发布与维护脚本说明
    │   └── stock-icons.md             # 本地离线股票图标库清单与更新校验说明
    └── screenshots/                   # v0.5.4 合成演示配图
        ├── README.md                  # 配图说明、合成数据声明与一键重拍/校验命令
        ├── demos/                     # README 交互演示动图（GIF）
        └── v0.5.4/                    # 46 张原始截图（*.jpg）与黄色序号方框步骤图（annotated/*.svg）
```
