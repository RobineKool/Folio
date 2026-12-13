# 离线股票图标库维护

[返回文档导航](../README.md) · [公开源码与签名资源维护](public-release.md) · [第三方许可声明](../../THIRD_PARTY_NOTICES.md)

为在不向外部图标服务泄露用户持仓代码的前提下提供清晰直观的视觉识别，Folio 持仓簿在前端本地内置了经离线审查的证券图标库。

---

## 一、收录范围与统计口径

代码清单基于标普 500、纳斯达克 100 的可复核快照及常见跨市场标的精选整理（快照来源、页面版本与哈希登记在 [universe.json](../../frontend/src/assets/icons/stocks/universe.json) 中，不会随外部指数调整在后台静默变化）：

| 收录范围 | 含本地图标的代码数 | 清单总代码数 |
| --- | ---: | ---: |
| 标普 500（S&P 500） | 493 | 503 |
| 纳斯达克 100（Nasdaq-100） | 100 | 101 |
| 两指数去重小计 | 508 | 518 |
| 精选跨市场补充标的 | 94 | 96 |
| **全部去重总计** | **602** | **614** |

- 统计按**证券代码**而非独立公司数计算（例如同一公司的 A/B 类股份可共用同一品牌图标）。
- **602 个代码**配备本地离线 SVG 或无损 WebP 图标；其余 **12 个代码**及未收录股票在界面中优雅回退为清晰的代码文字徽章。
- 各图标的具体来源、文件哈希与商标权属声明完整记录在 [manifest.json](../../frontend/src/assets/icons/stocks/manifest.json) 与 [NOTICE.md](../../frontend/src/assets/icons/stocks/NOTICE.md) 中。

### 额外补充的 96 个常见代码

涵盖台积电（`TSM`）、伯克希尔 A 股（`BRK.A`）、阿里巴巴（`BABA`）、诺和诺德（`NVO`）、SAP、汇丰（`HSBC`）、丰田（`TM`）、索尼（`SONY`）、雀巢（`NSRGY`）、LVMH（`LVMUY`）、壳牌（`SHEL`）、阿斯利康（`AZN`）等代表性标的：

```text
AEM ASTS ASX AZN B BABA BAM BBVA BCS BEKE BHP BIDU BMO BN BNS BP BRK.A BTI BUD CM CNI
CNQ CP DB DEO E ENB EQNR ERIC FIG FNV FUTU GDS GFL GRAB GSK HDB HMC HSBC IBN ING IREN
ITUB JD LI LVMUY MFC MFG MUFG NET NIO NOK NSRGY NTES NTR NU NVO NVS PBR PBR.A RACE RBLX
RELX RHHBY RIO RY SAN SAP SCCO SE SHEL SLF SMFG SNOW SNY SOFI SONY SPOT STLA STM SU
TCEHY TCOM TD TIGR TM TRP TSM TTE UBS UL UMC VALE WPM XPEV ZTO
```

---

## 二、前端匹配与隐私安全机制

1. **严格按资产类别隔离**：新界面与经典界面共用 `AssetBrand.tsx`。扩充股票图标库**仅对股票类别（`stock`）生效**，避免与同名加密资产或基金代码发生混淆；加密资产、稳定币、现金与基金继续使用各自专属的本地图标逻辑。
2. **常见券商代码格式兼容**：自动兼容币安美股 `EQ_` 前缀以及 `BRK-B` / `BRK/B`、`BF-B`、`PBR/A`、`TSMC` 等常见写法；对历史曾变更归属的代码（如 Barrick 使用 `B` 而非 `GOLD`）按准确公司身份映射。
3. **零外部请求与安全净化**：所有图标随前端构建打包为本机静态资源，浏览持仓时绝不向第三方图标网站发起请求。导入脚本对 SVG 严格拒绝 `<script>`、外部引用、事件属性、XML 实体与动画，并以 `<img>` 标签隔离渲染；位图统一转换为最大 128px 的无损 WebP。

---

## 三、离线校验与更新命令

图标维护脚本位于 [scripts/sync_stock_icons.py](../../scripts/sync_stock_icons.py)，特殊覆盖源配置在 [overrides.json](../../frontend/src/assets/icons/stocks/overrides.json) 中：

```powershell
# 1. 纯离线校验当前图标库、清单哈希与安全规则（不联网）
.venv\Scripts\python.exe .\scripts\sync_stock_icons.py --check

# 2. 从本地已核验缓存（tmp/stock-icons/downloads）重建静态资源
.venv\Scripts\python.exe .\scripts\sync_stock_icons.py

# 3. 联网刷新指数快照与图标素材（如需代理可通过 --proxy 传入，切勿将代理写入仓库）
.venv\Scripts\python.exe .\scripts\sync_stock_icons.py --refresh-universe --refresh-artwork
```

存在未解决的缺图或校验异常时，脚本会中止更新并保持现有目录不变；新增或更名证券代码后请人工复核图标与公司主体一致，并运行 `pytest tests/test_stock_icon_importer.py` 与前端测试套件确认无误。
