// Compare the hosted-source implementation with the existing origin contract.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import worker from "./worker.mjs";

let outboundRequests = 0;
globalThis.fetch = () => {
  outboundRequests += 1;
  throw new Error("Offline contract checks must not make network requests");
};

assert.equal(process.argv.length, 3, "Pass the reference-cases.json path");
const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
for (const item of cases) {
  const result = await worker.fetch(new Request(`https://synthetic.example.test${item.path}`, {
    headers: { "X-Readonly-Key": "SYNTHETIC-API-KEY" },
  }), item.env);
  assert.equal(result.status, item.status, item.path);
  assert.equal(result.headers.get("Content-Type"), `${item.mime}; charset=utf-8`);
  assert.equal(result.headers.get("Cache-Control"), "no-store");
  if (item.mime === "text/html") assert.equal(await result.text(), item.body);
  else assert.deepEqual(await result.json(), item.body);
}

const invalid = await worker.fetch(new Request("https://synthetic.example.test/health"), { LAB_API_VERSION: "invalid" });
assert.equal(invalid.status, 503);
const noKey = await worker.fetch(new Request("https://synthetic.example.test/v1/identity"));
assert.equal(noKey.status, 401);
const write = await worker.fetch(new Request("https://synthetic.example.test/health", { method: "POST", body: "synthetic" }));
assert.equal(write.status, 405);
const wrongPage = await worker.fetch(new Request("https://synthetic.example.test/v1/holdings?page=9&limit=2", {
  headers: { "X-Readonly-Key": "SYNTHETIC-API-KEY" },
}));
assert.equal(wrongPage.status, 400);
assert.equal(outboundRequests, 0);
console.log(JSON.stringify({ referenceCasesPassed: cases.length, additionalContractChecks: 4,
  outboundRequests, listenerHarness: "none", deployed: false, productionHostTested: false }));
