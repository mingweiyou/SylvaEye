import { drawMap } from "./atlas";
import { measureRoute, type FlightRoute, type Sample } from "./routeProfile";
import "./linkDemo.css";
import { blind, direct, relayed } from "./routeLinks";
export { direct } from "./routeLinks";

type Terrain = { dem_values: number[][]; source_metadata: { manifest: { grid_spacing_m: number } } };
type Plan = {
  routes: FlightRoute[];
  relay?: { relay_available: boolean; position_xyz?: number[] | null };
  metrics: { direct_los_rate: number; los_pass_rate: number; enable_relay: boolean };
};

const red = "#cc3527", green = "#00715c", violet = "#643db9";

export function linkSummary(routes: FlightRoute[]) {
  const points = routes.flatMap(r => r.profile);
  if (points.some(p => direct(p) === undefined)) return "缺少直连记录";
  const blocked = points.filter(blind);
  if (!blocked.length) return "本航线直连全通";
  return `直连受阻 ${blocked.length} 点 · 中继恢复 ${blocked.filter(relayed).length} 点`;
}

// Select the worst original direct link, including points already rescued by a relay.
export function weakestDirect(points: Sample[]) {
  let at = 0;
  points.forEach((p,i) => {
    if ((direct(p) ?? Infinity) < (direct(points[at]) ?? Infinity)) at = i;
  });
  return at;
}
export function nextBlind(points: Sample[], current: number) {
  const starts = points.flatMap((p,i) => blind(p) && (!i || !blind(points[i-1])) ? [i] : []);
  return starts.find(i => i > current) ?? starts[0];
}

function margin(value?: number) {
  if (value === undefined) return "无记录";
  if (Math.abs(value) < 0.05 && value !== 0) return value.toPrecision(2) + " m";
  return (value > 0 ? "+" : "") + value.toFixed(1) + " m";
}

// Terrain interpolation is only for drawing. Verdicts and margins come from the planner,
// which also checks discrete ridge cells along the ray.
function section(data: Terrain, nodes: number[][], color: string) {
  const grid = data.dem_values, step = data.source_metadata.manifest.grid_spacing_m;
  function ground([x,y]: number[]) {
    const c = Math.min(grid[0].length-1,x/step), r = Math.min(grid.length-1,y/step);
    const i = Math.floor(r), j = Math.floor(c);
    const row = (v: number[]) => v[j] + (c-j)*((v[j+1] ?? v[j])-v[j]);
    return row(grid[i]) + (r-i)*(row(grid[i+1] ?? grid[i])-row(grid[i]));
  }
  const distances = [0];
  const samples: number[][] = [[0,ground(nodes[0])]];
  for (let i=1; i<nodes.length; i++) {
    const a = nodes[i-1], b = nodes[i];
    const length = Math.hypot(b[0]-a[0], b[1]-a[1]);
    const count = Math.max(2,Math.ceil(length/step)*4);
    for (let j=1; j<=count; j++) {
      const t = j/count;
      samples.push([distances[i-1]+t*length,ground([a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])])]);
    }
    distances.push(distances[i-1]+length);
  }
  const total = distances.at(-1)!;
  if (!total) return '<div class="losHome">巡检机已回到基站上方</div>';
  const elevations = samples.map(p=>p[1]);
  const bottom = Math.min(...elevations)-25;
  const top = Math.max(...nodes.map(p=>p[2]),Math.max(...elevations)+15)+25;
  const x = (d:number) => 20+520*d/total;
  const y = (h:number) => 186-141*(h-bottom)/(top-bottom);
  const terrain = (offset:number) => samples.map(([d,z])=>`${x(d)},${y(z+offset)}`).join(" ");
  const ray = nodes.map((n,i)=>`${x(distances[i])},${y(n[2])}`).join(" ");
  const names = nodes.length === 3 ? ["基站","中继","巡检机"] : ["基站","巡检机"];
  // Only mark a visible crossing on an already blocked direct link. The backend
  // may also reject a nearby raster cell that isn't on the interpolated curve.
  let callout = "";
  if (color === red) {
    const overlap = ([d,z]:number[]) => z+15-nodes[0][2]-(nodes[1][2]-nodes[0][2])*d/total;
    const peak = samples.reduce((a,b)=>overlap(b)>overlap(a)?b:a);
    if (overlap(peak)>0) {
      const px=x(peak[0]), py=y(peak[1]+15);
      const tx=Math.max(84,Math.min(476,px)), ty=py>90?py-43:py+48;
      callout=`<g class="losCrossing">
        <path d="M${px} ${py} L${tx} ${ty}" stroke="${red}" stroke-width="2"/>
        <circle cx="${px}" cy="${py}" r="6" fill="${red}" stroke="white" stroke-width="2"/>
        <rect x="${tx-48}" y="${ty-15}" width="96" height="30" rx="5" fill="${red}"/>
        <text x="${tx}" y="${ty+6}" text-anchor="middle" fill="white">净空不足</text></g>`;
    }
  }
  return `<svg viewBox="0 0 560 216" role="img" aria-label="${names.join("到")}地形通视剖面">
    <polygon points="20,186 ${terrain(0)} 540,186" fill="#b9dcca"/>
    <polyline points="${terrain(0)}" fill="none" stroke="#48806b" stroke-width="2"/>
    <polyline points="${terrain(15)}" fill="none" stroke="#996226" stroke-width="1.6" stroke-dasharray="4 4"/>
    <polyline points="${ray}" stroke="${color}" fill="none" stroke-width="3.5" ${color===red?'stroke-dasharray="8 5"':""}/>
    ${nodes.map((n,i)=>{
      const px=x(distances[i]), py=y(n[2]);
      const labelX=i===0?26:i===nodes.length-1?516:Math.max(106,Math.min(430,px));
      return `<path d="M${labelX} 27 L${px} ${py}" stroke="#728d85" stroke-dasharray="3 4"/>
        <circle cx="${px}" cy="${py}" r="6" fill="${i===0?"#172957":i===2||nodes.length===2?color:violet}" stroke="white" stroke-width="2"/>
        <text x="${labelX}" y="20" text-anchor="middle">${names[i]}</text>`;
    }).join("")}
    ${callout}
    <text x="20" y="207">0</text><text x="540" y="207" text-anchor="end">水平距离合计 ${(total/1000).toFixed(2)} km</text>
  </svg>`;
}

function routeMap(canvas: HTMLCanvasElement, data: Terrain, route: FlightRoute) {
  const grid = data.dem_values, step = data.source_metadata.manifest.grid_spacing_m;
  const w = step*(grid[0].length-1), h = step*(grid.length-1);
  const base = route.waypoints[0];
  drawMap(canvas,data,null,null,[base[0]/w,base[1]/h],false,"30");
  const ctx = canvas.getContext("2d")!;
  const x = (p:number[]) => p[0]/w*canvas.width, y = (p:number[]) => p[1]/h*canvas.height;
  ctx.lineJoin = "round";
  ctx.beginPath();
  ctx.moveTo(x(base),y(base));
  for (const p of route.profile) ctx.lineTo(x(p.xyz),y(p.xyz));
  ctx.strokeStyle = "#14374899";
  ctx.lineWidth = 5;
  ctx.stroke();
  for (const p of route.profile.filter(blind)) {
    ctx.fillStyle = red;
    ctx.beginPath();
    ctx.arc(x(p.xyz),y(p.xyz),6,0,Math.PI*2);
    ctx.fill();
  }
  const background = document.createElement("canvas");
  background.width=canvas.width;
  background.height=canvas.height;
  background.getContext("2d")!.drawImage(canvas,0,0);
  return (nodes:number[][],color:string) => {
    ctx.drawImage(background,0,0);
    ctx.beginPath();
    for (const n of nodes) ctx.lineTo(x(n),y(n));
    ctx.lineWidth=13;
    ctx.strokeStyle="white";
    ctx.stroke();
    ctx.lineWidth=8;
    ctx.strokeStyle=color;
    if (color===red) ctx.setLineDash([15,10]);
    ctx.stroke();
    ctx.setLineDash([]);
    nodes.forEach((n,i)=>{
      const relay = i===1 && nodes.length===3;
      ctx.beginPath();
      ctx.arc(x(n),y(n),i===nodes.length-1?19:15,0,Math.PI*2);
      ctx.fillStyle=i===0?"#172957":relay?violet:"#156acf";
      ctx.fill();
      ctx.strokeStyle="white";
      ctx.lineWidth=5;
      ctx.stroke();
    });
  };
}

export function openLinkDemo(data: Terrain, plan: Plan, region: string) {
  const dialog = document.createElement("dialog");
  dialog.id = "losDialog";
  dialog.setAttribute("aria-labelledby","losTitle");
  dialog.innerHTML = `<div class="losTop">
    <div><h2 id="losTitle">通信盲区演示</h2><span id="losRegion"></span> · 首轮航线 · 教学仿真</div>
    <form method="dialog"><button>关闭演示</button></form></div>
    <div class="losGrid">
      <div class="losMap"><canvas aria-label="当前巡检机航线与通信链路"></canvas>
        <div><b>● 基站</b>　<b style="color:#156acf">● 巡检机</b>　<b style="color:#cc3527">● 原直连盲点</b>　<b style="color:#643db9">● 中继</b></div>
      </div>
      <div class="losInfo">
        <div class="losSummary"><strong id="losRate"></strong><span id="losCount"></span></div>
        <div class="losRow"><select id="losCraft" aria-label="演示机号"></select>
          <button id="losWorst">最弱直连点</button><button id="losNext">下一盲段</button></div>
        <div class="losRow"><strong id="losKm"></strong><span id="losHeight"></span></div>
        <input type="range" id="losSlider" min="0" aria-label="沿航线移动巡检机">
        <div class="losModes"><button id="losDirect">基站直连</button><button id="losRelay">山脊中继</button></div>
        <div id="losChart"></div>
        <div class="losLegend">绿色为 DEM 地形，棕虚线为地形上方 15 m 净空线</div>
        <div id="losVerdict" role="status"><strong></strong><div></div></div>
        <div class="losNote">余量 = 视线海拔 − 地形海拔 − 15 m，最低余量小于 0 即受阻。剖面为插值示意，判定还包含山脊栅格检查。仅对照已有规划，不改变任务。</div>
      </div>
    </div>`;
  const el = (id:string) => dialog.querySelector<HTMLElement>("#"+id)!;
  const select = el("losCraft") as HTMLSelectElement;
  const slider = el("losSlider") as HTMLInputElement;
  const relayButton = el("losRelay") as HTMLButtonElement;
  const next = el("losNext") as HTMLButtonElement;
  const { routes, metrics, relay } = plan;
  const rate = (n:number) => (n*100).toFixed(1)+"%";
  el("losRegion").textContent = region;
  el("losRate").textContent = `全队通视率　${rate(metrics.direct_los_rate)} → ${rate(metrics.los_pass_rate)}`;
  el("losCount").textContent = linkSummary(routes);
  const minima = routes.map((r,i) => {
    const at = weakestDirect(r.profile);
    select.add(new Option(`${i+1} 号机 · ${r.profile.filter(blind).length} 盲点`,String(i)));
    return {at, value:direct(r.profile[at]) ?? Infinity};
  });
  select.selectedIndex = minima.reduce((best,m,i)=>m.value<minima[best].value?i:best,0);
  function pickCraft() {
    const i = select.selectedIndex, route = routes[i], points = route.profile;
    const {metres,total} = measureRoute(route);
    const draw = routeMap(dialog.querySelector("canvas")!,data,route);
    slider.max = String(points.length-1);
    next.disabled = !points.some(blind);
    function show(index:number, useRelay=false) {
      slider.value = String(index);
      const p = points[index], d = direct(p);
      const middle = relayed(p) && relay?.relay_available ? relay.position_xyz : null;
      const via = !!middle && useRelay;
      const nodes = [route.waypoints[0],...(via?[middle]:[]),p.xyz];
      const color = via ? green : d===undefined ? "#5f6b73" : d<0 ? red : green;
      draw(nodes,color);
      el("losChart").innerHTML = section(data,nodes,color);
      el("losKm").textContent = `航程 ${(metres[index]/1000).toFixed(2)} / ${(total/1000).toFixed(2)} km`;
      el("losHeight").textContent = `离地 ${p.agl_m.toFixed(1)} m`;
      relayButton.disabled = !middle;
      el("losDirect").setAttribute("aria-pressed",String(!via));
      relayButton.setAttribute("aria-pressed",String(via));
      const verdict = el("losVerdict");
      verdict.style.setProperty("--link",color);
      const state = via ? "中继恢复" : d===undefined ? "直连未知" : d<0 ? "直连受阻" : "直连通视";
      verdict.querySelector("strong")!.textContent = `${state}　${via?"两跳最低":"最低"}余量 ${margin(via?p.link.min_margin_m:d)}`;
      verdict.querySelector("div")!.textContent = via
        ? `同一点直连余量 ${margin(d)}。基站 → 中继、中继 → 巡检机两跳均通过。`
        : d===undefined ? "此点缺少直连记录。"
        : d>=0 ? "此处满足净空要求，无需中继。"
        : middle ? "点击「山脊中继」，查看同一位置的双跳链路。"
        : metrics.enable_relay ? "未找到能覆盖全部盲点的中继方案。可试算其他高度后重新规划。"
        : "本任务未启用中继，请勾选山脊中继校验后重新规划。";
    }
    el("losWorst").onclick = () => show(minima[i].at);
    next.onclick = () => show(nextBlind(points,+slider.value) ?? +slider.value);
    el("losDirect").onclick = () => show(+slider.value);
    relayButton.onclick = () => show(+slider.value,true);
    slider.oninput = () => show(+slider.value,relayButton.getAttribute("aria-pressed")==="true");
    show(minima[i].at);
  }
  select.onchange = pickCraft;
  pickCraft();
  dialog.onclose = () => dialog.remove();
  document.body.append(dialog);
  dialog.showModal();
}
