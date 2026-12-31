import {heatOpacity} from "./atlas";
import {expect,it} from "vitest";
import {paint} from "./riskEditor";
import type {RiskCell} from "./api";

it("clips a circular brush at edges, deduplicates overlapping strokes and restores locally",()=>{
  const draft=new Map<number,RiskCell>();
  paint(draft,41,41,0,0,2,"high");
  expect(draft.size).toBe(6);
  paint(draft,41,41,0,0,2,"high");
  expect(draft.size).toBe(6);
  paint(draft,41,41,0,0,0,"low");
  expect(draft.get(0)?.level).toBe("low");
  paint(draft,41,41,0,0,1,"erase");
  expect(draft.size).toBe(3);
  expect(draft.has(0)).toBe(false);
});
it("addresses rectangular grids without transposing rows and columns",()=>{
  const draft=new Map<number,RiskCell>();
  paint(draft,5,8,4,7,1,"low");
  expect([...draft.keys()]).toEqual([31,38,39]);
});

it("shows high-risk cells at the server cutoff while keeping terrain visible",()=>{
  expect(heatOpacity(0.309,0.31)).toBe(0);
  expect(heatOpacity(0.31,0.31)).toBeGreaterThanOrEqual(0.25);
  expect(heatOpacity(0.36,0.31)).toBeGreaterThan(heatOpacity(0.31,0.31));
  expect(heatOpacity(1,0.31)).toBeLessThan(1);
  expect(heatOpacity(0,0)).toBe(0);
});
