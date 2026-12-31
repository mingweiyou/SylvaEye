import {test, expect} from "@playwright/test"

test("resource settings are visible at human review and the decision is traceable", async ({page}) => {
  await page.goto("/?sector=liangshan_4km")
  await expect(page.locator("#region")).toContainText("凉山")
  await page.locator("#manage").click()
  for(const [key,value] of Object.entries({vehicles:"2", personnel:"7", equipment:"4"})){
    await page.locator("#admin [name="+key+"]").fill(value)
  }
  await page.locator("#admin [name=cameraName]").fill("教学档案")
  await page.locator("#saveConfig").click()
  await expect(page.locator("#adminStatus")).toContainText("已保存")
  await page.locator("#admin .close").click()
  await page.locator("#tab1").click()
  await page.locator("#plan").click()
  await expect(page.locator("#flowState")).toContainText("已规划")
  await page.locator("#tab2").click()
  await page.locator("#assess").click()
  await expect(page.locator("#verdict")).toContainText("CONFIRMED_WILDFIRE")
  await page.locator("#review").click()
  await expect(page.locator("#evidenceReview")).toContainText("车辆 2 / 人员 7 / 装备 4")
  await page.locator("#actor").fill("教学复核员")
  await page.locator("#reason").fill("核对研判时登记的资源")
  await page.locator("#reject").click()
  await expect(page.locator("#history")).toContainText("审计已记录")
  await expect(page.locator("#history")).toContainText("验签通过")
})
