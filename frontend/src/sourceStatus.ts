import type {SourceFreshness as Freshness} from "./api";
export const sources = {
  dem: ["DEM 地形", "无法校验离地高度，停止规划"],
  weather: ["天气", "阵风与火险不可判定，停止规划"],
  firms: ["FIRMS 热异常", "热异常不可判定，暂停风险加权规划"],
  osm: ["OSM 道路与水源", "道路通行与水源可达性不可判定"],
} as const;

export type Source = keyof typeof sources;
const causes: Record<string,string> = {
  timeout:"请求超时", HTTP_503:"服务暂不可用（503）", invalid_online_payload:"在线内容未通过校验",
  snapshot_source_missing:"快照缺少该来源", missing_api_key:"缺少访问凭据"
};

export function describeSource(key:Source, s?:Freshness, fileStatus?:string) {
  const [name, impact] = sources[key];
  const missing = !s || s.source_mode==="none" || s.status==="unavailable" ||
    fileStatus==="missing" || fileStatus==="unavailable";
  const historical = s?.source_mode==="snapshot";
  const reason = s?.fallback_reason;
  const degraded = !!reason || s?.status==="degraded" || s?.status==="timeout";
  const label = missing ? "数据缺失" : historical ? (degraded ? "回退到历史快照" : "历史快照")
    : s.status==="stale" ? "在线数据已过期" : degraded ? "在线数据受限" : "在线返回";
  const time = missing ? "无有效来源时间" : s.source_time || (historical && s.snapshot_time) || "来源时间缺失";
  const explanation = reason ? causes[reason] ?? reason : missing ? "无有效来源" : "";
  return {key,name,missing,label,time,attention:missing||degraded||s?.status==="stale"||!s?.source_time,
    note:[explanation, missing ? impact : historical && degraded ? s.origin_snapshot_id : ""].filter(Boolean).join(" · ")};
}

export function ingestBlock(message:string) {
  if (/WEATHER|气象|天气/.test(message)) return "天气来源异常 · "+sources.weather[1];
  if (/DEM|地形/.test(message)) return "DEM 地形异常 · "+sources.dem[1];
  return "样区数据不可用 · 请核对样区和快照";
}
