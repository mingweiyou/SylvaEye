import "./regionalWeather.css";

type RegionalWeather = {
  sector_id:string; snapshot_id:string; source:"Open-Meteo";
  model_time:string; fetched_at:string; expires_at:string; interval_seconds:number;
  temperature_c:number; relative_humidity_pct:number; precipitation_mm:number;
  wind_speed_mps:number; gust_mps:number|null; wind_direction_deg:number;
};

const beijing=new Intl.DateTimeFormat("zh-CN",{
  timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false
});
const time=(iso:string)=>beijing.format(new Date(iso));
const format=(n:number|null,unit:string,digits=1)=>
  n!==null && Number.isFinite(n) ? n.toFixed(digits)+unit : "缺失";

function readings(w:RegionalWeather){
  const list=document.createElement("dl");
  const fields=[
    ["气温",format(w.temperature_c," °C")],["湿度",format(w.relative_humidity_pct,"%",0)],
    [w.interval_seconds/60+" 分钟降水",format(w.precipitation_mm," mm",2)],
    ["风速",format(w.wind_speed_mps," m/s")],["阵风",format(w.gust_mps," m/s")],
    ["风向",format(w.wind_direction_deg,"°",0)]
  ];
  for(const [name,value] of fields){
    const tile=document.createElement("div");
    const dt=document.createElement("dt"),dd=document.createElement("dd");
    dt.textContent=name;
    dd.textContent=value;
    tile.append(dt,dd);
    list.append(tile);
  }
  return list;
}

// Own only this panel. No references to the map, planner or mutable workspace data.
export function mountRegionalWeather(article:HTMLElement, sector:string, snapshot:string, name:string){
  const toggle=document.createElement("button");
  toggle.id="showRegionalWeather";
  toggle.textContent="查看实时气象";
  toggle.setAttribute("aria-expanded","false");
  toggle.setAttribute("aria-controls","regionalWeather");
  article.querySelector("header")!.append(toggle);
  const panel=document.createElement("section");
  panel.id="regionalWeather";
  panel.hidden=true;
  panel.innerHTML=`<div class="weatherHead"><strong></strong><button type="button">刷新气象</button></div>
    <div class="weatherOutput" role="status"></div>
    <p>Open-Meteo 区域模型估算，非现场实测。仅供对照，不改变原快照、规划或研判。</p>`;
  panel.querySelector("strong")!.textContent=name+" · 实时气象参考";
  const output=panel.querySelector<HTMLElement>(".weatherOutput")!;
  const refresh=panel.querySelector("button")!;
  article.append(panel);
  const url="/api/v1/sectors/"+encodeURIComponent(sector)+"/weather?"+new URLSearchParams({snapshot_id:snapshot});
  let controller:AbortController|undefined, timer:number|undefined, expiry:number|undefined;
  function stop(){
    controller?.abort();
    window.clearTimeout(timer);
    window.clearTimeout(expiry);
  }
  async function load(){
    stop();
    const request=new AbortController();
    controller=request;
    refresh.disabled=true;
    output.textContent="正在获取样区中心气象…";
    try{
      const response=await fetch(url,{signal:request.signal,cache:"no-store"});
      const body=await response.json();
      if(request.signal.aborted) return;
      if(!response.ok){
        output.textContent=body.error?.message||"暂时无法获取地区气象";
        return;
      }
      const weather:RegionalWeather=body;
      if(weather.sector_id!==sector || weather.snapshot_id!==snapshot) throw Error();
      const remaining=Date.parse(weather.expires_at)-Date.now();
      const expire=()=>{output.textContent="本次气象资料已过期，请刷新气象。";};
      if(!(remaining>0)){expire();return;}
      const stamp=document.createElement("p");
      stamp.textContent="北京时间 · 模型时刻 "+time(weather.model_time)+" · 获取 "+time(weather.fetched_at);
      output.replaceChildren(readings(weather),stamp);
      expiry=window.setTimeout(expire,remaining);
    }catch{
      if(!request.signal.aborted) output.textContent="暂时无法获取地区气象，请检查网络后刷新。";
    }finally{
      if(!request.signal.aborted){
        refresh.disabled=false;
        timer=window.setTimeout(autoRefresh,15*60_000);
      }
    }
  }
  function autoRefresh(){
    if(panel.hidden || !panel.isConnected) return;
    if(document.hidden || !panel.getClientRects().length){
      timer=window.setTimeout(autoRefresh,30_000);
    }else void load();
  }
  toggle.onclick=()=>{
    panel.hidden=!panel.hidden;
    toggle.textContent=panel.hidden?"查看实时气象":"收起实时气象";
    toggle.setAttribute("aria-expanded",String(!panel.hidden));
    if(panel.hidden) stop();
    else void load();
  };
  refresh.onclick=load;
  return stop;
}
