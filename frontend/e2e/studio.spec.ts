import { test, expect } from "@playwright/test";
test("verified DEM, replay, assessment, decision and signed audit", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") console.log(m.text());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/?sector=liangshan_4km");
  await expect(page.locator("#region")).toContainText("凉山");
  await expect(page.locator("#terrain canvas")).toBeVisible();
  await page.locator("#tab1").click();
  await page.locator("#relay").uncheck();
  await page.locator("#plan").click();
  await expect(page.locator("#result")).toContainText("可用");
  await expect(page.locator("#probe")).toContainText("GSD");
  await page.locator("#compare").click();
  await expect(page.locator("#patrol-comparison")).toContainText("高危覆盖");
  await page.waitForTimeout(650);
  await page.screenshot({path:"test-results/02-flight.png", fullPage:true});
  await page.locator("#tab2").click();
  await page.locator("#assess").click();
  await expect(page.locator("#verdict")).toContainText("CONFIRMED_WILDFIRE");
  await page.locator("#minute").selectOption("30");
  await page.screenshot({path:"test-results/03-fire.png", fullPage:true});
  await page.locator("#review").click();
  await expect(page.locator("#approve")).toBeDisabled();
  await page.locator("#actor").fill("教学复核员");
  await page.locator("#reason").fill("自动化教学流程验证");
  await page.locator("#reject").click();
  await expect(page.locator("#history")).toContainText("验签通过");
  await page.screenshot({path:"test-results/04-audit.png", fullPage:true});
  await page.locator("#sector").selectOption("daxinganling_4km");
  await expect(page.locator("#region")).toContainText("大兴安岭");
  await expect(page.locator("#lookup")).toHaveValue("");
  await page.locator("#sector").selectOption("tianmushan_4km");
  await expect(page.locator("#region")).toContainText("天目山");
  await page.locator("#tab2").click();
  await page.locator("#triage").click();
  await expect(page.locator("#samples")).toContainText("REGISTERED_BURN_MATCH");
  expect(errors).toEqual([]);
});

test("3D terrain and seasonal annotation persist across refresh", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/?sector=liangshan_4km");
  await expect(page.locator("#terrain canvas")).toBeVisible();
  await page.screenshot({ path: "test-results/overview.png", fullPage: true });
  await page.locator("#three").click();
  await expect(page.locator("#terrain .dem-terrain-canvas")).toBeVisible();
  await page.waitForTimeout(650);
  await page.screenshot({ path: "test-results/terrain.png", fullPage: true });
  await page.locator("#three").click();
  await page.locator("#tab1").click();
  await page.locator("#mission-mode").selectOption("forest_health");
  await page.locator("#season").fill("2026-12");
  await page.locator("#evidence").fill("教学标注 · 待复核异色斑块");
  await page.locator("#mark").click();
  await expect(page.locator("#marks")).toContainText("待复核异色斑块");
  await page.reload();
  await expect(page.locator("#region")).toContainText("凉山");
  await page.locator("#tab1").click();
  await page.locator("#mission-mode").selectOption("forest_health");
  await page.locator("#list").click();
  await expect(page.locator("#marks")).toContainText("2026-12");
  expect(errors).toEqual([]);
});
