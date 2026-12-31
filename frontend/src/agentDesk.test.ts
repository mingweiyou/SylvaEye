import {test,expect} from "vitest";
import {paramText,reasonText} from "./agentDesk";

test("call details preserve zero, negatives and explicit direct mode",()=>{
  expect(paramText({delta_t_c:-3,smoke_conf:0,location:[102,27]})).toBe("温升 -3 °C · 烟羽 0 · 102, 27");
  expect(paramText({enable_relay:false,agl_m:100,uav_count:2})).toContain("直连");
  expect(paramText({})).toBe("");
});
test("model fallback messages distinguish credentials from provider outages",()=>{
  expect(reasonText("credentials_missing")).toContain("API Key");
  expect(reasonText("timeout")).toContain("超时");
  expect(reasonText("provider_denied")).toContain("权限");
});
