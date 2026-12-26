# 公开源码与签名资源维护指南

[返回文档导航](../README.md) · [Windows 安装包构建与发版指南](windows-installer.md) · [连接器协议 3 开发指南](../development/connectors-v3.md)

本文汇总 Folio 持仓簿（当前版本 **0.6.4**）公开源码仓库的隐私审查规范、官方签名适配包维护流程以及本地历史构建归档工具说明。

---

## 一、公开源码范围与隐私自检

公开仓库仅包含经审查的应用源代码、合成自动化测试、项目文档、开源许可证与官方签名适配包。运行数据库（`data/`）、DPAPI 密钥、发布私钥、个人真实结单与邮件、浏览器临时目录、未脱敏截图及构建输出（`outputs/`、`tmp/`）均通过根目录 `.gitignore` 白名单机制严格隔离在仓库之外。

### 发布与提交前必做检查

1. **运行公开源码与文档链接检查脚本**：
   在仓库根目录执行以下命令，脚本会扫描 Git 跟踪与未忽略的全部文件，确认不存在敏感后缀、私有目录、当前 Windows 用户目录路径、Wasm 内嵌构建机绝对路径，并逐一校验所有 Markdown 文档的本地相对链接与配图均真实存在且已纳入源码分发范围：
   ```powershell
   .venv\Scripts\python.exe .\scripts\check-public-source.py
   ```
   正常通过时输出 `"errors": []`。新增文档或经审查的合成截图时，需同步在根目录 `.gitignore` 中显式放行对应路径。
2. **Git 提交身份与密钥扫描**：
   - 检查 `git status --short`、`git diff --cached` 与提交者姓名/邮箱（项目初始匿名身份为 `Folio Contributors <noreply@example.invalid>`，新克隆仓库需贡献者自行确认本地 Git 身份）。
   - 使用秘密扫描工具（如 Gitleaks）扫描工作树与完整 Git 历史；请逐项复核测试夹具中的合成占位字符串，切勿粗暴排除整个 `tests/` 目录。
3. **纯净源码归档分发**：
   - 导出源码压缩包时始终使用 `git archive --format=zip --output=../folio-source.zip HEAD` 或 GitHub 自动生成的 Tag 源码归档，**严禁直接压缩正在日常运行的整个工作文件夹**。

---

## 二、官方签名适配包与版本清单维护

当前主程序版本与官方协议 3 适配包清单定义在 [packaging/connector-release.json](../../packaging/connector-release.json) 中：

| 适配包名称 | 包 ID | 当前版本 | 分发渠道 | 归档路径 |
| --- | --- | --- | --- | --- |
| 盈立 SG | `org.folio.usmart` | `2.1.1` | 内置随附（`bundled`） | `backend/adapters/bundled/org.folio.usmart.folio-adapter` |
| 微信理财通 | `org.folio.licaitong` | `2.1.0` | 内置随附（`bundled`） | `backend/adapters/bundled/org.folio.licaitong.folio-adapter` |
| 币安 | `org.folio.binance` | `4.1.0` | 内置随附（`bundled`） | `backend/adapters/bundled/org.folio.binance.folio-adapter` |
| Bybit 国际版 · 可选账户 | `org.folio.bybit.accounts` | `2.3.1` | 可选附件（`optional`） | `packaging/optional/bybit-accounts-2.3.1.folio-adapter` |

主程序 v0.6.3 随附的盈立 SG `2.1.1` 新增 v4.6.14 桌面兼容记录，沿用原有读取范围。Bybit 可选包为 `2.3.1`（要求 Folio 0.6.2 的 `http.response_errors.v1` 与 `API_COMPLIANCE` 能力；最低可用版本保持 `2.2.0`，已安装的 2.2.0 / 2.3.0 仍可继续使用）。更换版本后需要重新授权和核验计划。

`backend/adapters/bundled/trust.json` 保存官方 Ed25519 公钥、指纹和按发布者与包 ID 约束的最低版本。签名私钥独立保存在仓库外。已发布适配包的内容不可变，规则、清单或样本变更都须递增包版本并重新签发。早期协议包只作为拒绝接入的测试样本。构建时核对[行情扩展目录](../development/market-extensions.md)中每项定义的摘要。

### 1. 只读核对当前签名资源

检查前后端版本号一致性、三个随附包与一个可选包的文件位置、数字签名、SHA-256、权限哈希、宿主能力要求及离线样本回放：

```powershell
.venv\Scripts\python.exe .\packaging\connector_release.py
```

### 2. 编译与签发新版随附适配包

普通运行源码不需要安装 Rust；仅当修改 `backend/connector_v3/packages/<平台>/` 下的连接器 Rust 源码或清单时，使用固定 `Cargo.lock` 编译 Wasm 并以仓库外私钥打包（版本号必须递增，输出路径不可覆盖已有文件）：

```powershell
./backend/connector_v3/build.ps1 -Project backend/connector_v3/packages/usmart
.venv\Scripts\python.exe -m backend.connector_v3.cli pack backend/connector_v3/packages/usmart `
  --key <仓库外的发布私钥路径> `
  --output outputs/usmart-<新版本>.folio-adapter
.venv\Scripts\python.exe -m backend.connector_v3.cli test outputs/usmart-<新版本>.folio-adapter
```

验证通过后更新对应随附归档与 `packaging/connector-release.json`，再次运行 `packaging/connector_release.py` 复核。

### 3. 编译与签发新版 Bybit 可选包

Bybit 可选包可通过专用封装脚本校验包 ID、发布者、主程序兼容性与内置样本后生成：

```powershell
.venv\Scripts\python.exe .\packaging\build_bybit.py `
  --key <仓库外的发布私钥路径> `
  --output outputs/bybit-accounts-<新版本>.folio-adapter
```

---

## 三、本地维护脚本速查

仓库 `scripts/` 目录提供以下经审查的维护工具（私人归档计划文件不进入仓库）：

| 脚本路径 | 用途说明 |
| --- | --- |
| `scripts/source-environment.ps1` | 源码启动器底层环境指纹计算与按需增量准备（供 `start.ps1` / `setup.ps1` 调用） |
| `scripts/check-public-source.py` | 发布前检查公开源码范围、敏感路径泄露与全仓库 Markdown 本地链接有效性 |
| `scripts/sync_stock_icons.py` | 离线股票图标库的完整性校验与更新（详见 [离线股票图标库维护](stock-icons.md)） |
| `scripts/get-maintenance-tools.ps1` | 查询本机 Python、Node、Rust、Inno Setup 等维护工具路径（支持 `FOLIO_TOOLS_ROOT`） |
| `scripts/archive-refactor-artifacts.py` · `cleanup-refactor-artifacts.ps1` | 将本地 `tmp/` 或 `outputs/` 中的历史构建产物打包至仓库外目录并做逐文件 SHA-256 校验后再清理 |
