import {test,expect} from "@playwright/test";

test("regional weather leaves the station, snapshot, risk and existing flight intact",async({page})=>{
  const changes:string[]=[];
  page.on("request",r=>{
    if(r.method()!=="GET" && r.url().includes("/api/")) changes.push(r.url());
  });
  let count=0;
  await page.route("**/sectors/*/weather?*",route=>{
    const url=new URL(route.request().url());
    count++;
    if(count===2) return route.fulfill({status:503,json:{error:{message:"地区气象暂时无法连接"}}});
    return route.fulfill({json:{
      sector_id:url.pathname.split("/").at(-2),snapshot_id:url.searchParams.get("snapshot_id"),
      source:"Open-Meteo",model_time:new Date().toISOString(),fetched_at:new Date().toISOString(),
      expires_at:new Date(Date.now()+1800000).toISOString(),interval_seconds:900,
      temperature_c:28.5,relative_humidity_pct:32,wind_speed_mps:5,wind_direction_deg:0,
      gust_mps:null,precipitation_mm:0
    }});
  });
  await page.goto("/");
  await expect(page.locator("#stationInfo")).toContainText("102.26028, 27.82593");
  await page.locator("#tab1").click();
  await page.locator("#plan").click();
  await expect(page.locator("#routeBar")).toBeVisible();
  await page.locator("#tab0").click();
  const state=()=>page.locator("#stamp,#stationInfo,#riskState,#stats,#result,#routeBar,#badge").allTextContents();
  const before=await state();
  changes.length=0;
  expect(count).toBe(0);
  const toggle=page.locator("#showRegionalWeather"), panel=page.locator("#regionalWeather");
  await toggle.click();
  await expect(panel).toContainText("28.5 °C");
  await expect(panel).toContainText("缺失");
  await expect(panel).toContainText("0.00 mm");
  expect(await state()).toEqual(before);
  await panel.getByRole("button",{name:"刷新气象"}).click();
  await expect(panel).toContainText("暂时无法连接");
  await expect(panel).not.toContainText("28.5 °C");
  await toggle.click();
  await expect(panel).toBeHidden();
  expect(await state()).toEqual(before);
  await page.locator("#tab1").click();
  await expect(page.locator("#routeBar")).toBeVisible();
  expect(changes).toEqual([]);
});

test("switching regions closes the old weather panel and binds the next query to the new snapshot",async({page})=>{
  const areas:string[]=[];
  await page.route("**/sectors/*/weather?*",route=>{
    const url=new URL(route.request().url());
    areas.push(url.searchParams.get("snapshot_id")||"");
    return route.fulfill({status:503,json:{error:{message:"模拟断网"}}});
  });
  await page.goto("/");
  await page.locator("#showRegionalWeather").click();
  await expect(page.locator("#regionalWeather")).toContainText("模拟断网");
  await page.locator("#sector").selectOption("tianmushan_4km");
  await expect(page.locator("#region")).toContainText("天目山");
  await expect(page.locator("#regionalWeather")).toBeHidden();
  await page.locator("#showRegionalWeather").click();
  await expect(page.locator("#regionalWeather")).toContainText("模拟断网");
  expect(areas).toEqual([expect.stringMatching(/^liangshan_4km_/),expect.stringMatching(/^tianmushan_4km_/)]);
});
