// Verify the local review server from an independent loopback browser origin.
import { createRequire } from "node:module";
import { createServer } from "node:http";
const require = createRequire(new URL("../frontend/package.json", import.meta.url));
const {chromium} = require("@playwright/test");
const browser = await chromium.launch({channel: "chrome", headless:true});
const origin = createServer((req, res) => {
  res.writeHead(200, {"Content-Type":"text/html"});
  res.end("<title>Local cross-origin test</title>");
});
try {
  await new Promise(resolve => origin.listen(0,"127.0.0.1",resolve));
  const page = await browser.newPage();
  await page.goto("http://127.0.0.1:" + origin.address().port);
  const result = await page.evaluate(async () => {
    const base = "http://127.0.0.1:8000";
    const api = await (await fetch(base + "/openapi.json")).json();
    const get = Object.keys(api.paths).find(path => api.paths[path].get && api.paths[path].post && !path.includes("{"));
    if (get !== "/api/v1/patrol/plan") throw Error("Expected the public planning catalog");
    const post = get;
    const health = await fetch(base + "/api/v1/health");
    const listing = await fetch(base + get);
    const snapshots = await listing.json();
    if (!Array.isArray(snapshots) || !snapshots.length || snapshots.some(s=>!s.snapshot_id || !s.verified_source))
      throw Error("No verified planning snapshots");
    const invalid = await fetch(base + post, {
      method:"POST",headers:{"Content-Type":"application/json"},body:"{}",
    });
    return {get, status:listing.status, count:snapshots.length, health:health.status, post,
            rejected:invalid.status, reason:(await invalid.json()).error.code};
  });
  console.log(result);
  if (result.health !== 200 || result.status !== 200 || result.rejected !== 422 || result.reason !== "VALIDATION_ERROR") {
    throw Error("Cross-origin checks failed");
  }
  await page.goto("http://127.0.0.1:8000/");
  await page.locator("#terrain canvas").waitFor({timeout:8000});
  console.log("Default snapshot",await page.locator(".source-line").textContent());
  await page.locator("#diagnose").click();
  await page.locator("#checks").getByText(/本地跨端口.*422.*POST/).first().waitFor({timeout:8000});
  const records = await page.evaluate(async () => (await (await fetch("/review/status")).json()).records);
  const checks = records.filter(r=>r.source==="本地跨端口" && r.method!=="OPTIONS").slice(-4);
  if (![200,200,200,422].every((s,i)=>checks[i]?.status===s)) throw Error("Unexpected history");
  if (checks[2].rows !== result.count || !checks[3].empty_object || checks[3].code !== result.reason)
    throw Error("Local diagnostic fields do not match the actual responses");
  if (await page.locator("#externalResult").evaluate(el=>el.classList.contains("matched")) &&
      !records.some(r=>r.source==="外部页面")) throw Error("Self-check counted as external");
  const {writeFile} = await import("node:fs/promises");
  await writeFile("spec/browser-check.json",JSON.stringify({test:"independent loopback Chrome, not platform",result,checks},null,2));
  console.log("Local diagnostics verified",checks);
} finally {
  origin.close();
  await browser.close();
}
