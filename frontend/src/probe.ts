export const planningPath = "/api/v1/patrol/plan";
export type Visit = {
  seq:number; source:string; path:string; method:string; status:number; time:string;
  request_body?:Record<string,never>|null; rows?:number; group?:string; code?:string; empty_object?:boolean;
};
export type VisitLog = {pid:number;started:string; records:Visit[]};

export function reviewProgress(log:VisitLog, since=0) {
  const external = log.records.filter(r=>r.seq>since && r.source==="外部页面" && r.method!=="OPTIONS");
  const last = external.at(-1);
  const result = {external, count:0, rejected:false, complete:false, message:"等待外部网页请求。请在课程 Step 4 点击一键探测。"};
  if (!last) return result;
  const stamp = new Date(last.time).toLocaleTimeString()+" · ";
  const recent = external.filter(r=>r.group===last.group && Date.parse(last.time)-Date.parse(r.time)<30000);
  const get = recent.filter(r=>r.path===planningPath && r.method==="GET").at(-1);
  if (last.status===403) result.message="该路径仅限本机。请复制上方路径。";
  else if (last.path==="/api/v1/health") result.message="健康检查只有 GET。请切换为上方路径再探测。";
  else if (last.path==="/openapi.json") result.message="已收到接口清单请求，等待规划接口。";
  else {
    if (get?.status===200) result.count=get.rows??0;
    result.rejected=last.path===planningPath && last.method==="POST" && last.status===422 &&
      last.empty_object===true && last.code==="VALIDATION_ERROR";
    result.complete=!!last.group && result.count>0 && result.rejected && !!get && get.seq<last.seq;
    result.message=result.complete ? "同一外部来源已完成两项请求。请回课程网页核对结果。"
      : result.count ? "已收到目录请求，等待同一来源发送空对象 POST。"
      : "尚未收到同一来源的有效规划目录，请重新探测。";
  }
  result.message=stamp+result.message;
  return result;
}
