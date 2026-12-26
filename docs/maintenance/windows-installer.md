# Windows 安装包构建与发版指南

[返回文档导航](../README.md) · [安装与升级验收指南](installer-acceptance.md) · [公开源码与签名资源维护](public-release.md)

本文面向构建和发布 Folio 持仓簿 Windows 安装包（当前版本 **0.6.3**）的维护者。普通用户从源码直接运行无需构建安装器，请参阅根目录 [README](../../README.md) 或 [用户操作指南](../user-guide.md)。

---

## 一、分发内容与安装目录结构

Windows 安装包面向 **Windows 10 / 11 x64**，采用当前用户级安装，无需管理员（UAC）权限，安装过程完全离线：

- **内置组件**：Python 运行时、全部锁定的后端依赖、预编译的生产前端资源、Playwright 浏览器驱动、Tcl/Tk 与 UI Automation 组件，以及三个已签名的官方随附适配包（盈立 SG、微信理财通、币安）。
- **外部按需依赖**：使用理财通网页扫码仍需系统安装 Microsoft Edge；使用盈立桌面读取仍需用户自行安装并登录盈立 SG 桌面客户端。Bybit 可选包作为独立 `.folio-adapter` 附件按需导入。

| 安装内容 | 默认本机路径 | 说明 |
| --- | --- | --- |
| 主程序、读取助手与运行依赖 | `%LOCALAPPDATA%\Programs\Folio`（安装时可自定义） | 卸载时移除程序文件；升级默认沿用上次安装路径，须具备当前用户写入权限且独立于数据目录 |
| 加密数据库、主密钥与连接配置 | `%LOCALAPPDATA%\Folio\data` | 覆盖升级与卸载均保留数据目录 |
| 安装说明与第三方开源许可证 | `<安装目录>\_internal\READ-ME.txt` 及 `_internal\licenses\` | 完整保留 Python、JS 与 Rust 依赖许可 |

> **端口与数据目录隔离说明**：
> - 显式设置环境变量 `FOLIO_DATA_DIR` 时优先使用指定路径；源码版默认使用仓库下的 `data/`。
> - 安装程序不会自动扫描、迁移或打包机器上的旧源码数据目录。
> - 安装版与源码版默认共用本机回环端口 `127.0.0.1:8765`，同一时刻请只运行其中一个后台实例。
> - 安装版的独立读取助手通过匿名管道与主程序通信，不在命令行参数中传递会话或账户内容。

---

## 二、构建环境准备

请仅在已完成隐私审查的干净公开仓库工作树中执行构建，准备以下工具：

1. **Git**（用于校验仓库已提交与受控文件清单）
2. **Node.js 22.18+**（含 `npm`）
3. **Python 3.14 x64**（最低 3.14.10，建议使用最新安全修补版本，如 [Python 3.14.11](https://www.python.org/downloads/release/python-31411/)，使用前核对官方 SHA-256 与 PSF 签名）
4. **Inno Setup 7**（官方编译器 `ISCC.exe`，下载地址：<https://jrsoftware.org/isdl.php>）

可用环境变量 `FOLIO_TOOLS_ROOT` 指向本机维护工具根目录，运行 `scripts/get-maintenance-tools.ps1` 检查本机工具路径。应用运行依赖锁定于 `requirements.lock.txt` 与 `frontend/package-lock.json`；打包工具依赖固定于 `packaging/build-requirements.txt`。主版本号读取自 `frontend/package.json`（Windows PE 文件版本第四位在正式版中为 `0`，如 `0.6.3.0`）。

---

覆盖安装仅清理[历史静态资源清单](../../packaging/retired-assets.txt)中的旧文件。构建脚本按文件名和扩展名校验，排除本次仍在使用的资源，在临时目录生成安装器的清理指令。清单只接受带内容摘要的前端资源文件名，禁止路径和通配符。

## 三、执行安装包构建

在仓库根目录打开 PowerShell，将示例中的 Python 与 Inno Setup 路径替换为本机实际安装位置：

```powershell
powershell -NoProfile -File .\packaging\build.ps1 `
  -Python 'C:\Python314\python.exe' `
  -Iscc 'C:\Tools\Inno Setup 7\ISCC.exe'
```

- 可选参数：`-WorkDir` 指定全新的绝对工作目录（脚本拒绝覆盖已有非空目录），`-OutputDir` 指定产物输出位置。
- 默认构建产物输出在已被 Git 忽略的 `outputs/release/` 目录中：
  - `Folio-0.6.3-windows-x64-setup.exe`
  - `Folio-0.6.3-windows-x64-setup.exe.sig`（指定更新签名密钥时生成）
  - `SHA256SUMS.txt`

### 构建流水线内部步骤

```mermaid
flowchart LR
    A["核对适配包签名清单"] --> B["安装锁定依赖与构建前端"]
    B --> C["白名单暂存代码与许可证"]
    C --> D["PyInstaller 打包主程序与助手"]
    D --> E["Folio-worker --self-test 离线自检"]
    E --> F["Inno Setup 编译安装器与生成 SHA256"]
```

1. **白名单暂存（`packaging/prepare.py`）**：仅按明确清单复制后端源码、随附签名包、前端 `dist/` 构建产物、`docs/outlook-setup.md` 及完整第三方许可证（参见 [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)），绝不递归打包整个仓库目录或本地 `data/`、`tmp/`。构建目录内会生成 `staging-inventory.json` 供复核散列。
2. **打包离线自检（`Folio-worker.exe --self-test`）**：在全新的临时合成数据库中自动检验前端静态资源、本地 API、Windows DPAPI 加解密、三个官方随附包的协议 3 Wasm 离线回放、Playwright 驱动以及 Tcl/Tk 与 UI Automation 组件。自检完全离线，不读取用户数据，也不连接真实外部平台。

---

## 四、发版前核查与代码签名说明

1. **发版前五项核查**：
   - 后端 `pytest`、前端 `npm test` 与生产构建全部通过，且在不含系统全局 Python / Node `PATH` 的环境中通过打包程序离线自检。
   - 执行 `python scripts/check-public-source.py` 校验公开源码清单、本地文档链接与 Wasm 无本机构建路径泄露。
   - 按 [安装与升级验收指南](installer-acceptance.md) 在独立干净的 Windows 账户或虚拟机完成全新安装、合成数据导入、备份恢复、覆盖升级与卸载重装测试。
   - 按 [网页扫码与桌面读取专题](../guides/live-sync.md#acceptance) 复查浏览器与桌面读取边界。
   - 复核暂存清单、安装后目录与最终归档中不含个人路径、真实账单、凭证或发布私钥，并记录最终安装包 `SHA256SUMS.txt`。
2. **代码签名与 Release 附件**：
   - 当前社区构建默认未附加 Authenticode 代码签名证书，Windows 首次运行时可能弹出未知发布者或 SmartScreen 提示；发行说明应如实告知，**切勿引导用户关闭系统防护软件**。如后续接入受控代码签名流程，须分别签署主程序、读取助手与安装器，签名后重新执行验收并更新最终 SHA-256，证书与私钥严禁进入仓库。
   - GitHub 正式版需附带安装器 `Folio-<版本>-windows-x64-setup.exe`、同名更新签名 `.exe.sig` 和 `SHA256SUMS.txt`，可另附 `bybit-accounts-<版本>.folio-adapter`。切勿上传 PyInstaller 中间构建目录、验收日志或正在使用的运行目录。

## 正式版自动更新

发布时给 `packaging/build.ps1` 传 `-UpdateSigningKey <仓库外官方签名密钥路径>`。若还要签 Authenticode，请在最后一次改动安装文件之后执行 `python packaging/sign_update.py <安装文件> --key <仓库外官方签名密钥路径>` 并刷新 SHA256SUMS.txt。把安装文件、同名追加 `.sig` 的文件和 SHA256SUMS.txt 一起上传至 GitHub 的 vX.Y.Z 正式版，核对后标为 latest。草稿、预发布、回退版本和未通过签名校验的文件不会自动安装。

客户端固定检查官方仓库，先验证包含安装文件名、版本和 SHA-256 的 Ed25519 签名，再核对下载内容与退出时的文件。此签名独立于 Windows Authenticode。安装版需从托盘正常退出，安装器等待原进程退出并保留自定义目录。源码运行仅提示版本，不会更新工作树。早于 0.5.5 的用户需先手动升级一次。
