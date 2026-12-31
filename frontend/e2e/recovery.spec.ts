import { test, expect } from "@playwright/test";

test("real two-aircraft stream survives 2 s offline with exact ordered positions", async ({page, context}) => {
  await page.addInitScript(() => {
    const records: any[] = [];
    (window as any).received = records;
    const Original = window.EventSource;
    window.EventSource = class extends Original {
      constructor(url: string | URL, options?: EventSourceInit) {
        super(url, options);
        for (const t of ["telemetry","complete","ping"]) this.addEventListener(t, (ev: MessageEvent) => {
          records.push({type:t, id:Number(ev.lastEventId), data:JSON.parse(ev.data)});
        });
      }
    };
  });
  await page.goto("/");
  await expect(page.locator("#region")).toContainText("凉山");
  await expect(page.locator("#sector")).toHaveValue("liangshan_4km");
  await page.locator("#tab1").click();
  const response = page.waitForResponse(r => r.url().endsWith("/patrol/plan"));
  await page.locator("#plan").click();
  const {telemetry} = await (await response).json();
  expect(new Set(telemetry.map((t:any) => t.uav_id)).size).toBe(2);
  await expect(page.locator(".aircraft")).toHaveCount(2);
  await expect.poll(() => page.locator("#timeline").evaluate((p:HTMLProgressElement) => p.value)).toBeGreaterThan(8);
  try {
    await context.setOffline(true);
    await expect(page.locator("#stream")).toContainText("重连", {timeout:3000});
    const paused = await page.locator("#timeline").getAttribute("value");
    await page.waitForTimeout(2000);
    expect(await page.locator("#timeline").getAttribute("value")).toBe(paused);
  } finally {
    await context.setOffline(false);
  }
  await expect(page.locator("#stream")).toContainText("回放完成", {timeout:20000});
  const records = await page.evaluate(() => (window as any).received);
  expect(records.filter((e:any)=>e.type==="complete")).toHaveLength(1);
  expect(records.some((e:any)=>e.type==="ping")).toBeTruthy();
  expect(records.every((e:any)=>e.data.simulated===true)).toBeTruthy();
  expect(records.at(-1).data.event_id).toBe(telemetry.length+1);
  const frames = records.filter((e:any)=>e.type==="telemetry");
  const ordered = telemetry.sort((a:any,b:any)=>a.sequence-b.sequence || a.uav_id.localeCompare(b.uav_id));
  expect(frames.map((e:any)=>[e.id,e.data.uav_id,e.data.sequence,e.data.position]))
    .toEqual(ordered.map((e:any,i:number)=>[i+1,e.uav_id,e.sequence,e.xyz]));
  await page.locator("#gaps summary").click();
  const before = await page.locator("#point").textContent();
  await page.locator("#gaps button").first().click();
  await expect(page.locator("#point")).not.toHaveText(before!);
  await page.locator("#again").click();
  await expect(page.locator(".aircraft")).toHaveCount(2);
  await page.locator("#sector").selectOption("daxinganling_4km");
  await expect(page.locator("#replay")).toBeHidden();
  await expect(page.locator(".aircraft")).toHaveCount(0);
});

test("missing sector cannot silently substitute a different snapshot", async ({page}) => {
  await page.goto("/?sector=tianmushan");
  await expect(page.locator("#error")).toContainText("SECTOR_NOT_READY");
  await expect(page.locator("#plan")).toBeDisabled();
  await expect(page.locator("#terrain canvas")).toHaveCount(0);
  await page.locator("#sector").selectOption("tianmushan_4km");
  await expect(page.locator("#region")).toContainText("天目山");
  await page.locator("#tab1").click();
  await page.locator("#planner").selectOption("risk_weighted_multi");
  await page.locator("#planner-uav-count").selectOption("2");
  await page.locator("#plan").click();
  await expect(page.locator("#flowState")).toContainText("需复核中继");
  await expect(page.locator("#result")).toContainText("COMM_OCCLUDED");
  await expect(page.locator("#probe")).toContainText("通信盲点");
  await expect(page.locator("#blind")).toBeVisible();
  await expect(page.locator("#replay")).toBeHidden();
  await page.locator("#study").click();
  await expect(page.locator('[data-height="100"]')).toBeDisabled();
  await page.locator('[data-height="150"]').click();
  await expect(page.locator("#agl")).toHaveValue("150");
  const linked = page.waitForRequest(req=>req.url().includes("/patrol/plan") && req.method()==="POST");
  await expect(page.locator("#replay")).toBeHidden();
  await page.locator("#plan").click();
  await expect(page.locator("#result")).toContainText("仿真航线可用");
  expect((await linked).postDataJSON().replan_of).toBeTruthy();
  await expect(page.locator("#flowState")).toContainText("复核原任务");
  await expect(page.locator("#replay")).toBeVisible();
});

test("planning catalog returns real public versions and rejects empty plan on the same URL",async ({page})=>{
  await page.goto("/")
  await expect(page.locator("#region")).toContainText("凉山")
  await page.locator("#diagnose").click()
  await expect(page.locator("#publicPlans")).toContainText("天目山")
  const path = await page.locator(".probePath code").innerText()
  expect(path).toBe("/api/v1/patrol/plan")
  const response = await page.request.get(path)
  expect(response.status()).toBe(200)
  const rows = await response.json()
  expect(rows.length).toBe(3)
  expect(rows.every((r:any)=>r.verified_source && r.snapshot_id)).toBeTruthy()
  const rejected = await page.request.post(path,{data:{}})
  expect(rejected.status()).toBe(422)
  expect((await rejected.json()).error.code).toBe("VALIDATION_ERROR")
})

test("diagnostics separate new external evidence from earlier requests (isolated UI fixture)",async({page})=>{
  const records:any[]=[]
  const pair=(seq:number)=>{
    const base={source:"外部页面",group:"ui-fixture",path:"/api/v1/patrol/plan",time:new Date().toISOString()}
    records.push({...base,seq,method:"GET",status:200,rows:3},
                 {...base,seq:seq+1,method:"POST",status:422,empty_object:true,code:"VALIDATION_ERROR"})
  }
  pair(1)
  await page.route("**/review/status",route=>route.fulfill({json:{pid:1,started:"2026-12-17T10:00:00Z",records}}))
  await page.goto("/")
  await expect(page.locator("#region")).toContainText("凉山")
  await page.locator("#diagnose").click()
  await expect(page.locator("#externalResult")).toContainText("两项请求")
  await page.locator("#watchProbe").click()
  await expect(page.locator("#exportChecks")).toBeDisabled()
  await expect(page.locator("#catalogCheck")).toHaveText("等待 GET")
  pair(3)
  await expect(page.locator("#catalogCheck")).toHaveText("200 · 3 条")
  await expect(page.locator("#validationCheck")).toContainText("422")
  const pending=page.waitForEvent("download")
  await page.locator("#exportChecks").click()
  const file=await pending
  const {readFile}=await import("node:fs/promises")
  const body=JSON.parse(await readFile(await file.path(),"utf8"))
  expect(body.records.map((r:any)=>r.seq)).toEqual([3,4])
})
