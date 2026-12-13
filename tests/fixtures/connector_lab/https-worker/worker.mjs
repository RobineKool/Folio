// Standalone synthetic source. No bindings, storage, outbound requests or real keys.
const API_KEY = "SYNTHETIC-API-KEY";
const ROWS = Object.freeze([
  Object.freeze({ asset: "SYNTHA", quantity: "1.2300" }),
  Object.freeze({ asset: "SYNTHB", quantity: "2" }),
  Object.freeze({ asset: "SYNTHC", quantity: "0.50" }),
]);

function configuration(env) {
  const api = env.LAB_API_VERSION ?? "v1";
  const web = env.LAB_WEB_VERSION ?? "v1";
  const identity = env.LAB_IDENTITY ?? "same";
  if (!["v1", "v2"].includes(api) || !["v1", "v2"].includes(web) ||
      !["same", "changed"].includes(identity)) {
    throw new Error("Invalid synthetic configuration");
  }
  return { api, web, identity };
}

function response(status, body, mime = "application/json") {
  return new Response(typeof body === "string" ? body : JSON.stringify(body), {
    status,
    headers: { "Content-Type": `${mime}; charset=utf-8`, "Cache-Control": "no-store" },
  });
}

function webPage(config) {
  const second = config.web === "v2";
  const subject = config.identity === "same" ? "SYNTHETIC-WEB-ACCOUNT-001" : "SYNTHETIC-WEB-OTHER-002";
  const ids = second ? ["holder", "totals", "positions"] : ["identity", "summary", "assets"];
  const classes = second ? ["holder-id", "nav-total", "row-count", "asset", "code", "label", "amount"] :
    ["subject", "total", "count", "row", "symbol", "name", "value"];
  const rows = [["SYNTHA", "合成甲", "100.10"], ["SYNTHB", "合成乙", "25.20"]]
    .map(([code, name, value]) => `<div class="${classes[3]}"><span class="${classes[4]}">${code}</span><span class="${classes[5]}">${name}</span><span class="${classes[6]}">${value}</span></div>`).join("");
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Synthetic Portfolio Web</title>
<style>body{font:18px sans-serif;margin:3rem;max-width:42rem;background:#eef4fa;color:#123}section{margin:1.5rem 0;padding:1rem;background:white}span{display:inline-block;margin-right:1rem}</style>
<h1>独立开发验收 · 合成网页</h1><p>全部账户与金额都是测试数据，来源版本 ${config.web}。</p><p id="loaded">loaded</p>
<section id="${ids[0]}">Account <span class="${classes[0]}">${subject}</span></section>
<section id="${ids[1]}">USD <span class="${classes[1]}">125.30</span> / rows <span class="${classes[2]}">2</span></section>
<section id="${ids[2]}">${rows}</section></html>`;
}

export default {
  async fetch(request, env = {}) {
    let config;
    try { config = configuration(env); }
    catch { return response(503, { error: "synthetic state unavailable" }); }
    if (request.method !== "GET") return response(405, { error: "read-only source" });

    const url = new URL(request.url);
    if (url.pathname === "/health") return response(200, { source: "synthetic-only", schema: 1 });
    if (url.pathname === "/assets" && !url.search) return response(200, webPage(config), "text/html");
    if (!["/v1/identity", "/v1/holdings", "/v2/session", "/v2/inventory"].includes(url.pathname)) {
      return response(404, { error: "not found" });
    }
    if (request.headers.get("X-Readonly-Key") !== API_KEY) {
      return response(401, { error: "synthetic key required" });
    }
    const second = url.pathname.startsWith("/v2/");
    if ((config.api === "v2") !== second) return response(410, { error: "synthetic source version changed" });
    const subject = config.identity === "same" ? "SYNTHETIC-API-ACCOUNT-001" : "SYNTHETIC-API-OTHER-002"; // gitleaks:allow -- fixed public synthetic account IDs, not credentials
    if (["/v1/identity", "/v2/session"].includes(url.pathname)) {
      if (url.search) return response(400, { error: "invalid query" });
      return response(200, second ? { ok: true, owner: subject, readonly: true } :
        { success: true, accountId: subject, readOnly: true });
    }

    const indexKey = second ? "index" : "page";
    const sizeKey = second ? "batch" : "limit";
    const size = second ? 1 : 2;
    const first = second ? 0 : 1;
    const keys = [...url.searchParams.keys()];
    if (keys.length !== 2 || !keys.includes(indexKey) || !keys.includes(sizeKey)) {
      return response(400, { error: "invalid query" });
    }
    const value = url.searchParams.get(indexKey);
    if (!/^[0-9]+$/.test(value) || url.searchParams.get(sizeKey) !== String(size)) {
      return response(400, { error: "invalid page" });
    }
    const page = Number(value);
    if (!Number.isSafeInteger(page) || page < first || page >= first + 4) {
      return response(400, { error: "page outside contract" });
    }
    const begin = (page - first) * size;
    const items = ROWS.slice(begin, begin + size);
    return response(200, second ? {
      ok: true, owner: subject, index: page, count: ROWS.length,
      positions: items.map(row => ({ code: row.asset, units: row.quantity })),
    } : { success: true, accountId: subject, page, total: ROWS.length, items });
  },
};
