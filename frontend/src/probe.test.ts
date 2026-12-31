import {it,expect} from "vitest"
import {reviewProgress,planningPath,type Visit} from "./probe"

const get:Visit = {seq:3,path:planningPath,source:"外部页面",group:"a",time:"2026-12-17T12:00:00Z",method:"GET",status:200,rows:3}
const post:Visit = {...get,seq:4,method:"POST",status:422,empty_object:true,code:"VALIDATION_ERROR"}
function progress(rows:Visit[],since=0) {return reviewProgress({pid:1,started:get.time,records:rows},since)}
it("pairs a nonempty catalog and a validation response from one external origin",()=>{
  expect(progress([get,{...post,method:"OPTIONS"},post]).complete).toBe(true)
  expect(progress([get,post],3).complete).toBe(false)
  expect(progress([get,post],4).external).toEqual([])
})
it("never credits scripts, local tabs, other origins, stale or incomplete requests",()=>{
  for (const change of [{group:"b"},{time:"2026-12-17T12:01:01Z"},{empty_object:false},{status:403},
       {source:"本地跨端口"},{source:"脚本自检"},{code:"INVALID_CURSOR"},{path:"/api/v1/health"}])
    expect(progress([get,{...post,...change}]).complete).toBe(false)
  expect(progress([{...get,rows:0},post]).complete).toBe(false)
  expect(progress([{...get,path:"/api/v1/health"}]).message).toContain("只有 GET")
})
