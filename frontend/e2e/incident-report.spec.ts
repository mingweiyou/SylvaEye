import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";

test("flight evidence, report export, map horizon and manual rock reassessment",async({page},info)=>{
  await page.goto("/");
  await expect(page.locator("#region")).toContainText("凉山");
  await page.locator("#tab1").click();
  await page.locator("#exercise").selectOption("smoke");
  // This scenario specifically exercises the reproducible station-to-fire route.
  await page.locator("#exercisePosition").selectOption("preset");
  await page.locator("#plan").click();
  await expect(page.locator("#alertText")).toContainText("92 °C");
  const assessment=page.waitForResponse(r=>r.url().endsWith("/incidents/assess"));
  await page.locator("#assessAlert").click();
  const event=await (await assessment).json();
  const report=page.locator("#verdict");
  await expect(report).toContainText("随航模拟遥测");
  await expect(report).toContainText("疑似明火");
  await expect(report.locator(".fireTimes strong")).toHaveCount(3);
  await expect(report.locator("tbody tr")).toHaveCount(3);
  await expect(report).toContainText("OSM 林道与水源");
  const full=event.routing.fire_path;
  expect(full.geometry.coordinates.at(-1)).toEqual(event.triage.inputs.location);
  expect(full.geometry.coordinates[0]).toEqual(event.routing.station.location);
  await expect(report).toContainText("林道交接点 → 火源点");
  await expect(page.locator("#fireLegend")).toContainText("紫色虚线");
  await page.locator("#pane2").screenshot({path:info.outputPath("report.png")});
  for (const m of ["15","30","60"]) {
    await page.locator(`[data-horizon="${m}"]`).click();
    await expect(page.locator("#minute")).toHaveValue(m);
  }
  if(event.routing.route && event.routing.screen_minutes===30) {
    await expect(page.locator("#fireLegend")).toContainText("已隐藏");
  }
  const save=page.waitForEvent("download");
  await page.locator("#downloadFire").click();
  const html=await readFile(await (await save).path(),"utf8");
  expect(html).toContain(event.incident_id);
  expect(html).toContain("模拟全程");
  expect(html).toContain("data:image/png;base64,");
  if(event.routing.confirmation_token) expect(html).not.toContain(event.routing.confirmation_token);
  await expect(page.locator("#minute")).toHaveValue("60");
  await page.locator("#manageFire").click();
  for(const key of ["vehicles","personnel","equipment"]) {
    await page.locator("#admin [name="+key+"]").fill("20");
  }
  await page.locator("#saveConfig").click();
  await expect(page.locator("#adminStatus")).toContainText("已保存");
  await page.locator("#admin .close").click();
  await expect(page.locator("#fireInputNote")).toContainText("资源已更新");
  await page.locator("#useSignal").click();
  await expect(report).toContainText("模拟编组待复核");
  await page.locator("#terrain").screenshot({path:info.outputPath("route.png")});
  await page.locator("#case").selectOption("19,.04");
  await expect(page.locator("#reportActions")).toBeHidden();
  await page.locator("#assess").click();
  await expect(report).toContainText("手动演练输入");
  await expect(report).toContainText("倾向裸岩受热误报");
  await expect(page.locator("#fireLegend")).toContainText("假设起火对照");
  await expect(page.locator("#locateRoute")).toBeHidden();
  await expect(page.locator("#approve")).toBeDisabled();
});


test("east-side fire source is the end of the full station path",async({page},info)=>{
  await page.setViewportSize({width:1700,height:1080});
  await page.goto("/?sector=liangshan_4km");
  await expect(page.locator("#region")).toContainText("凉山");
  await page.locator("#tab2").click();
  const map=page.locator("#terrain canvas");
  const box=await map.boundingBox();
  await map.click({position:{x:box!.width*.970,y:box!.height*.684}});
  const report=page.waitForResponse(r=>r.url().endsWith("/incidents/assess"));
  await page.locator("#assess").click();
  const event=await (await report).json();
  const line=event.routing.fire_path;
  expect(line.geometry.coordinates.at(-1)).toEqual(event.triage.inputs.location);
  expect(line.properties.terrain_m).toBeGreaterThan(1000);
  await expect(page.locator("#fireLegend")).toContainText("紫色虚线");
  await expect(page.locator("#verdict")).toContainText("模拟全程");
  await map.screenshot({path:info.outputPath("station-to-fire.png")});
});

test("random map exercise changes only the input position and leaves manual assessment available",async({page})=>{
  await page.goto("/?sector=liangshan_4km");
  await expect(page.locator("#region")).toContainText("凉山");
  await page.locator("#tab2").click();
  async function assess(id:string) {
    const pending=page.waitForResponse(r=>r.url().endsWith("/incidents/assess"));
    await page.locator(id).click();
    const response=await pending;
    expect(response.status()).toBe(200);
    const event=await response.json();
    expect(event.triage.input_origin).toBe("scenario_input");
    expect(event.triage.telemetry).toBeFalsy();
    expect(event.triage.inputs.location).toEqual(response.request().postDataJSON().location);
    await expect(page.locator("#verdict")).toContainText("手动演练输入");
    return event;
  }
  const first=await assess("#randomFire");
  expect(first.triage.verdict).toBe("CONFIRMED_WILDFIRE");
  expect(first.triage.inputs.location).not.toEqual(first.routing.station.location);
  await expect(page.locator("#verdict .fireTimes strong")).toHaveCount(3);
  await page.locator("#case").selectOption("19,.04");
  const second=await assess("#randomFire");
  expect(second.triage.inputs.location).not.toEqual(first.triage.inputs.location);
  expect(second.triage.verdict).toBe("FALSE_ALARM_SOLAR_ROCK");
  await expect(page.locator("#visualGate")).toBeVisible();
  const same=await assess("#assess");
  expect(same.triage.inputs.location).toEqual(second.triage.inputs.location);
  await expect(page.locator("#approve")).toBeDisabled();
});
