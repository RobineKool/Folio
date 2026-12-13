# 独立 HTTPS 验收的合成来源

这份目录可作为一个 Cloudflare Worker 部署，同时提供假 API 和假资产网页。无需数据库、自有域名、交易所账户或真实密钥。所有账户和金额固定为合成数据，主程序不包含本目录。本批仅完成本地契约核对，尚未部署或通过最终宿主验收。

## 部署前需要什么

需要一个本人可登录的 Cloudflare 账户和 Workers Free 环境。2026-11-04 核对的[官方价格](https://developers.cloudflare.com/workers/platform/pricing/)列出 Free 每天 100,000 请求；[workers.dev](https://developers.cloudflare.com/workers/configuration/routing/workers-dev/)可为测试 Worker 提供子域名。本材料只返回少量固定数据，设计上无需付费产品。尚未验证该域名在本机网络和正式网络守卫下可达，也未测 Cloudflare 实际 CPU 限制。

不要把私人文件、Folio 数据目录或平台凭证上传到 Worker。部署内容只有 `worker.mjs` 和 `wrangler.jsonc`；唯一假 Key 是公开演练文字 `SYNTHETIC-API-KEY`，不是安全凭证。代码没有外部请求、存储绑定或公开状态修改入口，也不输出请求内容。

## 部署与最小预检

本材料没有执行下面的部署命令，也没有安装 Wrangler、登录云账户或创建远程资源。实际部署需由账户持有人选择此路线后进行。

已具备官方 [Wrangler](https://developers.cloudflare.com/workers/wrangler/install-and-update/) 环境时，在本目录执行：

```powershell
wrangler deploy --config wrangler.jsonc
```

首次认证由本人在官方登录页完成，授权令牌不放入材料包。若使用已有 Worker，先把 `wrangler.jsonc` 的 `name` 改成专用测试名，避免覆盖其他项目。默认配置无需 KV、D1、R2、Durable Objects 或其他付费绑定；不要求连接源码仓库。配置文件的 `main` 指向本目录单个 ES module，采用官方 [fetch handler](https://developers.cloudflare.com/workers/runtime-apis/handlers/fetch/)。

部署后的预检（HTTPS-SOURCE-00）：

- 测什么：正式公网地址能否返回正确的合成来源。
- 怎么测：浏览器访问部署所得 `https://实际域名/health`，再访问 `/assets`；不用输入任何真实登录信息。API 预检后续由 agent 以固定假 Key 完成。
- 验收标准：`/health` 为 `{"source":"synthetic-only","schema":1}`；`/assets` 显示“独立开发验收 · 合成网页”、两个假标的和 125.30 USD。证书/连接失败时记录错误，不改证书或网络守卫。

只反馈该专用公开域名和预检结果即可，不提供云账户密码或 API Token。以上通过仍只算来源预检；后续由 agent 在独立空库使用冻结主程序、正式网络检查和独立签名包验收。

## 可控的版本与身份

三项变量均为非秘密配置，可在配置文件修改后重新部署。也可按[官方变量说明](https://developers.cloudflare.com/workers/configuration/environment-variables/)在 Worker 设置中修改并发布；一次实验只使用一种配置方式，防止本地文件与云端不一致。

| 变量 | 默认 | 可选值 | 用途 |
| --- | --- | --- | --- |
| LAB_API_VERSION | v1 | v1 / v2 | API 路径、字段、起始页和分页大小改变 |
| LAB_WEB_VERSION | v1 | v1 / v2 | 网页 DOM 根、行和字段选择器改变 |
| LAB_IDENTITY | same | same / changed | 返回另一个固定合成账户身份 |

初始均使用 v1 / v1 / same。等 agent 记录基线后，才按具体步骤切换；不提前随意改动。切换后保留相同公开域名，用正式 `/health` 和对应来源响应核实发布生效，不把网络不可达当成格式拒绝。

API v1 为 `/v1/identity`、`/v1/holdings?page=1&limit=2`；v2 为 `/v2/session`、`/v2/inventory?index=0&batch=1`。API 需请求头 `X-Readonly-Key: SYNTHETIC-API-KEY`。三个假币数量精确保留 `1.2300 / 2 / 0.50`，分页空尾页也符合原来源契约。网页固定两个假标的，合计 125.30 USD。全部响应 `Cache-Control: no-store`。

本 Worker 移植的是原 `source_server.py` 的正常 v1/v2 与身份分支；原 Python 来源的计数型或截断等故障注入分支没有迁入，不得把它们记为已部署或已验证。本目录不改变原 Python 来源，也不替代独立包的权限、确认、更新、回退和持仓保护验收。

## 本地核对的复现

在仓库根目录，使用已有 Python 和 Node，无需安装新依赖：

```powershell
python -B tests/fixtures/connector_lab/https-worker/reference-cases.py --output ABS_TMP/reference-cases.json
node tests/fixtures/connector_lab/https-worker/verify-offline.mjs ABS_TMP/reference-cases.json
```

第一步以原 Python Handler 生成正常契约响应，不启动监听器；第二步在 Node 内存中对照 Worker 的状态码、JSON/HTML、MIME 和缓存头。96 个对照覆盖 API/web 两个版本的独立组合及两个假身份，另 4 项检查错误配置、缺少假 Key、写入方法和越界页码。本地结果不等同 Cloudflare runtime、TLS 或 Folio 端到端通过。

## 验收完成后的关闭

正式记录完成后，由账户持有人在 Workers & Pages 中关闭本专用 Worker 的 `workers.dev` 路由或删除该测试 Worker；不影响其他服务。若通过配置关闭，将 `workers_dev` 改为 `false` 并发布，避免以后重部署又开启。关闭不视为 Folio 正式发布操作。具体界面见[官方路由管理](https://developers.cloudflare.com/workers/configuration/routing/workers-dev/)。
