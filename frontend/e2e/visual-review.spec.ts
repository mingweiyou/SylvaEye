import {test,expect} from "@playwright/test";

test("base, human frame review, recheck and simulator approval are distinct",async({page},info)=>{
  await page.goto("/");
  await expect(page.locator("#stationInfo")).toContainText("2251");
  await page.locator("#tab1").click();
  await page.locator("#exercise").selectOption("recheck");
  // This scenario specifically exercises the reproducible station-to-fire route.
  await page.locator("#exercisePosition").selectOption("preset");
  await page.locator("#plan").click();
  await page.locator("#assessAlert").click();
  await expect(page.locator("#visualGate")).toBeVisible();
  await expect(page.locator("#review")).toBeHidden();
  const image=await page.locator("#terrain").screenshot();
  for(const decision of ["recheck","fire"]){
    await page.locator("#openVisual").click();
    await expect(page.locator("#saveVisual")).toBeDisabled();
    await page.locator("#visualFile").setInputFiles({name:"fixture.png",mimeType:"image/png",buffer:image});
    await expect(page.locator("#visualNotice")).toContainText("画面摘要");
    await page.locator("#visualActor").fill("演练复核员");
    await page.locator("#visualDecision").selectOption(decision);
    await page.locator("#visualReason").fill("模拟判定 <test>");
    await expect(page.locator("#saveVisual")).toBeDisabled();
    await page.locator("#visualCheck").check();
    await expect(page.locator("#saveVisual")).toBeEnabled();
    const pending=page.waitForResponse(r=>r.url().endsWith("/visual-review"));
    await page.locator("#saveVisual").click();
    const res=await pending;
    expect(res.status()).toBe(200);
    expect(res.request().postData()?.length).toBeLessThan(1024);
    const report=await res.json();
    expect(report.triage.visual_review.decision).toBe(decision);
    expect(report.triage.telemetry.simulated).toBe(true);
    await expect(page.locator("#visualReview")).toBeHidden();
    await expect(page.locator("#verdict")).toContainText("模拟判定 <test>");
    if(decision==="recheck") expect(report.routing.route).toBeNull();
    else expect(report.routing.route.geometry.coordinates[0]).toEqual(report.routing.station.location);
  }
  await expect(page.locator("#openVisual")).toBeHidden();
  await expect(page.locator("#verdict")).toContainText("人工影像确认明火");
  await expect(page.locator("#verdict")).toContainText("巡护基站");
  await page.locator("#terrain").screenshot({path:info.outputPath("base.png")});
  await page.locator("#review").click();
  await expect(page.locator("#approve")).toBeDisabled();
  await page.locator("#audit").click();
  await expect(page.locator("#history")).toContainText("VISUAL_REVIEW");
});

test("local video frames can be reviewed, discarded or ruled out",async({page},info)=>{
  await page.goto("/");
  await expect(page.locator("#region")).toContainText("凉山");
  await page.locator("#tab2").click();
  await page.locator("#case").selectOption("19,.04");
  await page.locator("#assess").click();
  await page.locator("#openVisual").click();
  await page.locator("#visualReview").screenshot({path:info.outputPath("window.png")});
  // Generate a short in-memory test pattern without requesting a camera.
  const bytes=await page.evaluate(async()=>{
    const canvas=document.createElement("canvas");
    canvas.width=320;canvas.height=240;
    document.body.append(canvas);
    const ctx=canvas.getContext("2d",{alpha:false})!;
    const stream=canvas.captureStream(15);
    const recorder=new MediaRecorder(stream,{mimeType:"video/webm;codecs=vp9"});
    const chunks:Blob[]=[];
    recorder.ondataavailable=e=>chunks.push(e.data);
    const data=new Promise<Blob>(resolve=>recorder.onstop=()=>resolve(new Blob(chunks)));
    recorder.start();
    for(let i=0;i<30;i++){
      ctx.fillStyle=i%2?"#084":"#fff";
      ctx.fillRect(0,0,320,240);
      await new Promise(r=>setTimeout(r,70));
    }
    recorder.stop();
    const video=await data;
    stream.getTracks().forEach(t=>t.stop());
    canvas.remove();
    return Array.from(new Uint8Array(await video.arrayBuffer()));
  });
  expect(bytes.length).toBeGreaterThan(200);
  expect(bytes.slice(0,4)).toEqual([26,69,223,163]);
  await page.locator("#visualFile").setInputFiles({name:"fixture.webm",mimeType:"video/webm",buffer:Buffer.from(bytes)});
  await expect.poll(()=>page.locator("#mediaStage video").evaluate((e:HTMLVideoElement)=>{if(e.error) throw Error(e.error.message);return e.readyState})).toBeGreaterThanOrEqual(2);
  await page.locator("#freezeFrame").click();
  await expect(page.locator("#visualNotice")).toContainText("画面摘要");
  await page.locator("#visualActor").fill("测试复核");
  await page.locator("#visualDecision").selectOption("false_alarm");
  await page.locator("#visualReason").fill("演练中排除明火");
  await page.locator("#visualCheck").check();
  await page.locator("#saveVisual").click();
  await expect(page.locator("#verdict")).toContainText("已排除明火");
  await expect(page.locator("#locateRoute")).toBeHidden();
  await expect(page.locator("#openVisual")).toBeHidden();
  await expect(page.locator("#approve")).toBeDisabled();
});
