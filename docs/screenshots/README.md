# 现版本文档配图与步骤图说明

[返回文档导航](../README.md)

本目录仅存放 Folio 持仓簿现版本（**v0.5.4**）正式文档与项目主页使用的界面截图、黄色序号步骤图及交互演示动图。

---

## 一、目录组成

| 子目录 | 内容与格式 | 用途 |
| --- | --- | --- |
| `demos/` | `ui-overview.gif`、`sync-tasks.gif`、`filter-holdings.gif`、`custom-tags.gif`、`cost-pnl.gif`、`csv-import-export.gif`、`backup-restore.gif` 及 `manifest.json`（`800×450` 实录循环动图） | 根目录 [README](../../README.md) 核心功能动态演示 |
| `v0.5.4/*.jpg` | 46 张 1440×1000 视口原始浏览器截图（JPEG，质量 90） | 无标注原图，供读者点击放大查看原始界面细节 |
| `v0.5.4/annotated/*.svg` | 与原图同名的 SVG 步骤图，完整内嵌原始 JPEG 字节并叠加黄色圆角方框（`#ffdf4d`）与深色数字圆章 | [用户操作指南](../user-guide.md) 及 `docs/guides/` 各专题教程的操作步骤指引 |

---

## 二、合成数据与隐私保护声明

1. **纯合成演示环境**：全部静态图与动态演示 GIF 均在一次性临时合成加密数据库中采集（静态图由 [tests/preview_abyss.py](../../tests/preview_abyss.py) 生成并带有“**新界面预览 · 合成数据**”标识；动态 GIF 源自隔离合成演示库的 1080p 界面实录），绝不含任何个人真实持仓。
2. **零真实平台与凭证接触**：拍摄期间后台定时调度全程关闭，不读取任何个人日常持仓数据库、真实邮箱、券商桌面客户端或交易所 API 密钥。向导预览、行情授权与成本沿用演示数据均来自本机测试夹具，仅用于展示界面操作步骤，不代表真实平台实时状态。
3. **无损可复核的 SVG 黄色序号标注**：所有步骤图由 [packaging/annotate_guide.py](../../packaging/annotate_guide.py) 生成，不篡改或重绘底层截图栅格像素，不嵌入任何脚本或外部图片引用，支持完全离线浏览。每张图片的 SHA-256、尺寸、标注框坐标及编号文案保存在 `v0.5.4/annotations.json` 与 `v0.5.4/annotated/ANNOTATIONS.json` 中。

---

## 三、重拍与只读校验命令

维护者在更新界面后如需重新采集整套配图或校验 SVG 标注完整性，可在构建前端后于仓库根目录执行：

```powershell
# 1. 构建最新前端静态资源
Set-Location frontend
npm run build
Set-Location ..

# 2. 自动启动隔离合成实例并采集全部 v0.5.4 原图与黄色序号步骤图
.venv\Scripts\python.exe -X utf8 .\tests\capture_new_ui_guide.py

# 3. 采集 README 两段循环演示 GIF
.venv\Scripts\python.exe -X utf8 .\tests\capture_readme_demos.py

# 4. 只读校验全部 SVG 内嵌原图字节、尺寸、标注坐标与清单摘要一致
.venv\Scripts\python.exe .\packaging\annotate_guide.py `
  --collection v0.5.4 `
  --output .\docs\screenshots\v0.5.4\annotated `
  --check
```

界面涉及的原创深海几何图形、开源字体与证券品牌图标版权归属详见 [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)。
