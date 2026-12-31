import { expect, test } from "@playwright/test";

test("long incident reports scroll independently of the map and elevation chart", async ({ page }, info) => {
  await page.setViewportSize({ width: 1680, height: 936 });
  await page.goto("/?sector=liangshan_4km");
  await expect(page.locator("#region")).toContainText("凉山");
  await expect(page.locator("#chart canvas")).toBeVisible();
  await page.screenshot({ path: info.outputPath("overview.png") });
  await page.locator("#tab2").click();
  await page.locator("#assess").click();
  await expect(page.locator("#verdict")).toContainText("CONFIRMED_WILDFIRE");
  const map = page.locator("#terrain canvas");
  const report = page.locator("aside");
  for (const [width, height] of [[1680,936], [1280,720], [1024,768]]) {
    await page.setViewportSize({ width, height });
    await report.evaluate(el => el.scrollTop = 0);
    const pos = await map.boundingBox();
    expect(pos!.width).toBeCloseTo(pos!.height, 0);
    expect(pos!.y + pos!.height).toBeLessThanOrEqual(height);
    await expect(page.locator("#analysis")).toBeVisible();
    if (width >= 1200) await expect(page.locator("#chart")).toBeInViewport();
    await page.screenshot({ path: info.outputPath(`report-${width}.png`) });
    await page.locator("#verdict table").scrollIntoViewIfNeeded();
    expect(await report.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
    expect(await map.boundingBox()).toEqual(pos);
    await expect(page.locator("#verdict table")).toBeInViewport();
    await expect(page.locator("#tab2")).toBeInViewport();
    await page.screenshot({ path: info.outputPath(`resources-${width}.png`) });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
  await page.locator("#tab3").click();
  await expect(page.locator("#pane3 h2")).toBeInViewport();
  await page.setViewportSize({width:390,height:844});
  await page.locator("#tab2").click();
  await page.locator("#verdict table").scrollIntoViewIfNeeded();
  await expect(page.locator("#verdict table")).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
