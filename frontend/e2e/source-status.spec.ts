import {test,expect} from "@playwright/test";

for (const source of ["dem","weather","firms","osm"]) {
  test("visible missing data and operational limits · "+source+" (injected response)",async({page})=>{
    await page.route("**/api/v1/sectors/ingest",async route=>{
      if (source==="dem" || source==="weather")
        return route.fulfill({status:422,json:{error:{code:source.toUpperCase()+"_UNAVAILABLE",message:"来源缺失"}}});
      const result=await (await route.fetch()).json();
      result.source_freshness[source]={source_mode:"none",status:"unavailable",fallback_reason:"snapshot_source_missing"};
      await route.fulfill({json:result});
    });
    await page.goto("/");
    if (source==="dem" || source==="weather") {
      await expect(page.locator("#sourceHealth")).toContainText("停止规划");
      await expect(page.locator("#sources")).toContainText(source.toUpperCase()+"_UNAVAILABLE");
      await expect(page.locator("#plan")).toBeDisabled();
      await expect(page.locator("#next")).toBeDisabled();
      await expect(page.locator("#terrain canvas")).toHaveCount(0);
    } else {
      const card=page.locator(`[data-source="${source}"]`);
      await expect(card).toContainText("无有效来源时间");
      await expect(card).toContainText("快照缺少该来源");
      await expect(card).toContainText("不可判定");
      await expect(page.locator("#stats")).toContainText("不可判定");
      if (source==="firms") {
        await expect(page.locator("#heat")).toBeDisabled();
        await page.locator("#tab1").click();
        await page.locator("#planner").selectOption("risk_weighted_multi");
        await expect(page.locator("#plan")).toBeDisabled();
        await page.locator("#planner").selectOption("uniform_single");
        await expect(page.locator("#plan")).toBeEnabled();
      }
    }
    if (source==="firms") await page.locator("#tab0").click();
    await page.locator("#pane0").screenshot({path:`test-results/injected-${source}.png`});
  });
}
test("fallback origin and teaching boundaries visible (injected outage)",async({page})=>{
  await page.route("**/api/v1/sectors/ingest",async route=>{
    const result=await (await route.fetch()).json();
    Object.assign(result.source_freshness.weather,{status:"degraded",source_mode:"snapshot",fallback_reason:"timeout"});
    await route.fulfill({json:result});
  });
  await page.goto("/");
  const weather=page.locator('[data-source="weather"]');
  await expect(weather).toContainText("回退到历史快照");
  await expect(weather).toContainText("请求超时");
  await expect(weather).toContainText(/来源时间\s+\d{4}-/);
  await page.locator("#pane0").screenshot({path:"test-results/injected-timeout.png"});
  await expect(page.locator("#pane0")).toContainText("未采用标准 FWI");
  await page.locator("#tab2").click();
  await expect(page.locator("#ruleScope")).toContainText("未接入传感器");
  await page.locator("#assess").click();
  await expect(page.locator("#verdict")).toContainText("教学近似");
  await expect(page.locator("#verdict")).toContainText("需人工复核");
});
