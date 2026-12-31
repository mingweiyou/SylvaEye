import {test, expect} from "@playwright/test";

test("simulated alert carries the exact flight location and mission into manual review",async ({page})=>{
  await page.goto("/");
  await expect(page.locator("#region")).toContainText("凉山");
  await page.locator("#tab1").click();
  await page.locator("#exercise").selectOption("smoke");
  const plan = page.waitForResponse(r=>r.url().endsWith("/patrol/plan"));
  await page.locator("#plan").click();
  const mission = await (await plan).json();
  expect(mission.metrics.exercise.simulated).toBe(true);
  await expect(page.locator("#exercisePosition")).toHaveValue("random");
  // The alert can be the last patrol waypoint in the replay.
  await page.locator("#assessAlert").waitFor({state:"visible"});
  await expect(page.locator("#alertText")).toContainText("92 °C");
  await page.screenshot({path:"test-results/alert.png",fullPage:true});
  const assessed = page.waitForRequest(r=>r.url().endsWith("/incidents/assess"));
  await page.locator("#assessAlert").click();
  const body = (await assessed).postDataJSON();
  expect(body.mission_id).toBe(mission.mission_id);
  expect(body.location[0]).toBeCloseTo(mission.metrics.exercise.location[0],7);
  expect(body.location[1]).toBeCloseTo(mission.metrics.exercise.location[1],7);
  await expect(page.locator("#verdict")).toContainText("CONFIRMED_WILDFIRE");
  await page.locator("#review").click();
  await expect(page.locator("#confirmed")).not.toBeChecked();
  await expect(page.locator("#approve")).toBeDisabled();
  await page.locator("#toolbox summary").click();
  await page.locator("#mcp").click();
  await expect(page.locator("#mcpResult")).toContainText("compare_triage",{timeout:20000});
  await expect(page.locator("#confirmed")).not.toBeChecked();
});

test("forest observation changes the plan until the operator rules it out",async ({page})=>{
  await page.goto("/?sector=liangshan-teaching");
  await expect(page.locator("#mark")).toBeEnabled();
  await page.locator("#tab1").click();
  await page.locator("#mission-mode").selectOption("forest_health");
  await page.locator("#season").fill("2026-03");
  await page.locator("#evidence").fill("教学样例树冠褪色");
  await page.locator("#mark").click();
  await expect(page.locator("#marks")).toContainText("教学样例树冠褪色");
  await page.locator("#plan").click();
  await expect(page.locator("#marks")).toContainText("已排入航线");
  await page.locator("#reviewer").fill("模拟核验员");
  await page.locator("#marks article").filter({hasText:"教学样例树冠褪色"}).getByText("排除",{exact:true}).click();
  await expect(page.locator("#marks")).toContainText("已排除");
  await expect(page.locator("#replay")).toBeHidden();
  await page.locator("#plan").click();
  await expect(page.locator(".revisit")).toContainText("暂无有效疑点");
});

test("interactive ablation exports all five groups and leaves the mission empty",async({page})=>{
  await page.goto("/");
  await expect(page.locator("#region")).toContainText("凉山");
  await page.locator("#tab1").click();
  await page.locator("#experiment summary").click();
  await page.locator("#ablate").click();
  await expect(page.locator("#trials tbody tr")).toHaveCount(5);
  await expect(page.locator("#trials")).toContainText("个百分点");
  const download = page.waitForEvent("download");
  await page.locator("#downloadTrials").click();
  expect((await download).suggestedFilename()).toContain("ablation-liangshan");
  await expect(page.locator("#replay")).toBeHidden();
});

test("two monthly observations of the same cell show priority change and missing evidence", async ({page}) => {
  await page.goto("/?sector=liangshan-teaching");
  await expect(page.locator("#mark")).toBeEnabled();
  await page.locator("#tab1").click();
  await page.locator("#mission-mode").selectOption("forest_health");
  for (const [month, severity] of [["2026-05","low"],["2026-11","high"]]) {
    await page.locator("#season").fill(month);
    await page.locator("#severity").selectOption(severity);
    await page.locator("#evidence").fill("教学季次对照 " + month);
    await page.locator("#mark").click();
    await expect(page.locator("#marks")).toContainText("教学季次对照 " + month);
  }
  await expect(page.locator("#seasons")).toContainText("优先级上升");
  await page.locator("#seasons button").first().click();
  await page.locator("#reviewer").fill("模拟核验员");
  await page.locator("#marks article").filter({hasText:"教学季次对照 2026-11"}).getByText("排除",{exact:true}).click();
  await expect(page.locator("#seasons")).toContainText("本季无有效记录");
});
