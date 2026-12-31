import {describeSource, ingestBlock} from "./sourceStatus";
import {expect,it} from "vitest";

it("marks the original time on fallback and does not present it as live",()=>{
  const card=describeSource("firms",{source_mode:"snapshot",status:"degraded",fallback_reason:"timeout",
    source_time:"2026-12-01T12:00:00Z",snapshot_time:"2026-12-02T12:00:00Z",origin_snapshot_id:"archive"});
  expect(card).toMatchObject({label:"回退到历史快照",time:"2026-12-01T12:00:00Z",note:"请求超时 · archive"});
});
it("never treats absent or unavailable evidence as a current observation",()=>{
  expect(describeSource("dem").missing).toBe(true);
  const absent=describeSource("osm",{source_mode:"online",status:"fresh",source_time:"old"},"missing");
  expect(absent.time).toBe("无有效来源时间");
  expect(absent.note).toContain("不可判定");
  expect(describeSource("weather",{source_mode:"online",status:"stale"}).time).toBe("来源时间缺失");
  expect(ingestBlock("WEATHER_UNAVAILABLE")).toContain("停止规划");
});
