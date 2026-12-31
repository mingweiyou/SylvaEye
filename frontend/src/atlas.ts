import type { FlightRoute, RouteView } from "./routeProfile";
import type { LinkOverlay } from "./routeLinks";
import {craftColor, surveyColor, type CoverageMap} from "./coverage";
type Pt = [number, number];

type Box = { left: number; top: number; width: number; height: number };

// Place captions independently of their map coordinates. Reserve the markers first.
export function captionBox([x,y]: Pt, width: number, height: number, preferred: Pt,
                           occupied: Box[], bounds: Pt): Box {
  const candidates: Pt[] = [preferred];
  for (let row = 0; row < 4; row++) {
    const gap = 20 + row * (height + 6);
    for (const dy of [-gap - height, gap]) {
      for (const dx of [18, -width - 18, -width / 2]) candidates.push([dx, dy]);
    }
  }
  const boxes = candidates.map(([dx,dy]) => ({
    left: Math.max(0, Math.min(bounds[0] - width, x + dx)),
    top: Math.max(0, Math.min(bounds[1] - height, y + dy)),
    width, height,
  }));
  return boxes.find(b => occupied.every(o =>
    b.left >= o.left + o.width + 4 || b.left + width + 4 <= o.left ||
    b.top >= o.top + o.height + 4 || b.top + height + 4 <= o.top
  )) ?? boxes[0];
}

// Keep the original top-fifth cutoff even after manual corrections.
export function heatOpacity(score:number, cutoff=0.32) {
  if (score<=0 || score<cutoff) return 0;
  return Math.min(0.8,0.27+2.2*(score-cutoff));
}
export function drawMap(
  canvas: HTMLCanvasElement,
  data: any,
  mission: any,
  incident: any,
  cursor: Pt,
  risk: boolean,
  minute: string,
  view?: RouteView,
  marks: any[] = [],
  coverage?: CoverageMap,
  links?: LinkOverlay,
) {
  const ctx = canvas.getContext("2d")!;
  const grid: number[][] = data?.dem_values;
  if (!grid?.length) return;
  const w = (canvas.width = 960);
  const h = (canvas.height = 960);
  const b = data.dem_bounds;
  const geo = ([lon, lat]: Pt): Pt => [
    ((lon - b.west) / (b.east - b.west)) * w,
    ((b.north - lat) / (b.north - b.south)) * h,
  ];
  const spacing = data.source_metadata?.manifest?.grid_spacing_m;
  const local = ([x, y]: number[]): Pt => [
    (w * x) / (spacing * (grid[0].length - 1)),
    (h * y) / (spacing * (grid.length - 1)),
  ];
  const lo = Math.min(...grid.flat()),
    range = Math.max(...grid.flat()) - lo || 1;
  const gradients = grid.map((row, r) =>
    row.map((_, c) => {
      const l = Math.max(0, c - 1),
        right = Math.min(row.length - 1, c + 1),
        up = Math.max(0, r - 1),
        down = Math.min(grid.length - 1, r + 1);
      return (
        (row[right] - row[l]) / (right - l) +
        (grid[down][c] - grid[up][c]) / (down - up)
      );
    }),
  );
  const image = ctx.createImageData(w, h);
  const colors = [
    [28, 75, 73],
    [59, 112, 93],
    [124, 155, 112],
    [186, 188, 136],
    [219, 207, 163],
    [240, 235, 215],
  ];
  for (let y = 0; y < h; y++) {
    const fy = (y / h) * (grid.length - 1),
      r = Math.floor(fy),
      v = fy - r;
    let last = 0;
    for (let x = 0; x < w; x++) {
      const fx = (x / w) * (grid[0].length - 1),
        c = Math.floor(fx),
        u = fx - c;
      const a = grid[r][c],
        d = grid[r + 1][c],
        p = grid[r][c + 1],
        q = grid[r + 1][c + 1];
      const z = (a + (p - a) * u) * (1 - v) + (d + (q - d) * u) * v;
      const level = Math.max(0, Math.min(4.9999, (5 * (z - lo)) / range)),
        i = Math.floor(level);
      const contour = Math.floor(z / (range > 400 ? 25 : 10));
      const shade =
        Math.min(
          1.24,
          Math.max(
            0.66,
            1 +
              ((gradients[r][c] * (1 - u) + gradients[r][c + 1] * u) * (1 - v) +
                (gradients[r + 1][c] * (1 - u) + gradients[r + 1][c + 1] * u) *
                  v) /
                Math.max(60, range / 5),
          ),
        ) * (x && last !== contour ? 0.74 : 1);
      last = contour;
      const score=data.risk_grid?.[Math.round(fy)]?.[Math.round(fx)] ?? 0;
      const heat=risk ? heatOpacity(score,data.high_risk_threshold) : 0;
      const offset = (y * w + x) * 4;
      for (let k = 0; k < 3; k++)
        image.data[offset + k] =
          (colors[i][k] + (colors[i + 1][k] - colors[i][k]) * (level - i)) *
            shade *
            (1 - heat) +
          [223, 51, 27][k] * heat;
      image.data[offset + 3] = 255;
    }
  }
  ctx.putImageData(image, 0, 0);
  if (risk && data.risk_layer?.cells?.length)
    drawRiskCells(ctx, data.risk_layer.cells, grid.length, grid[0].length);
  function line(points: Pt[], color: string, width: number, fill?: string) {
    ctx.beginPath();
    points.forEach(([x, y]) => ctx.lineTo(x, y));
    ctx.lineJoin = "round";
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.stroke();
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
  }
  function dot([x, y]: Pt, color: string, size = 8) {
    ctx.beginPath();
    ctx.arc(x, y, size, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = "#fff";
    ctx.stroke();
  }
  function feature(f: any, color: string, width = 3, fill?: string) {
    const g = f?.geometry;
    if (!g) return;
    if (g.type === "Point") {
      dot(geo(g.coordinates), color);
      return;
    }
    for (const path of g.type === "LineString"
      ? [g.coordinates]
      : g.coordinates)
      line(path.map(geo), color, width, fill);
  }
  const focused = view && !incident;
  if (focused) {
    ctx.fillStyle = risk ? "#eef4ea23" : "#eef4ea44";
    ctx.fillRect(0, 0, w, h);
  }
  ctx.globalAlpha = focused ? 0.42 : 1;
  data.roads?.features.forEach((f: any) => feature(f, "#fff3cc", focused ? 2 : 3));
  ctx.globalAlpha = 1;
  data.water_points?.features.forEach((f: any) => feature(f, "#6ad6ff", 5));
  data.fire_points?.features.forEach((f: any) => feature(f, "#db4121"));
  marks.forEach((m) => dot(geo(m.location), "#8049ad", 10));
  if (coverage && !incident) {
    ctx.save();
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    const high = ([x,y]:number[]) => {
      const score = data.risk_grid?.[Math.round(y/spacing)]?.[Math.round(x/spacing)];
      return coverage.focusRisk && score>0 && score>=data.high_risk_threshold;
    };
    // Retain every patrol leg, even when high-priority stops are many cells apart.
    // Only the first and last edges of a sortie are base transfers.
    const flights = coverage.routes.map(r=>{
      const color = surveyColor(Number(r.uav_id.split("-")[1]));
      const paths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
      const priority:Pt[] = [];
      for (let j=1; j<r.waypoints.length; j++) {
        const a=r.waypoints[j-1], b=r.waypoints[j];
        const ferry = j===1 || j===r.waypoints.length-1;
        const jump = Math.hypot(a[0]-b[0],a[1]-b[1])>1.5*spacing;
        const path = paths[ferry ? 0 : high(a)&&high(b) ? 3 : jump ? 1 : 2];
        path.moveTo(...local(a));
        path.lineTo(...local(b));
        if (j<r.waypoints.length-1 && high(b)) priority.push(local(b));
      }
      return {color, paths, priority, stops:r.waypoints.slice(1,-1)};
    });
    const dense = coverage.aggregate;
    const fade = dense && flights.some(f=>f.priority.length);
    const layers = [
      {width:2.5, alpha:0.65}, {width:dense?1.8:3, alpha:fade?0.14:dense?0.44:0.9},
      {width:dense?2.5:4, alpha:fade?0.32:0.96}, {width:4.5, alpha:1},
    ];
    layers.forEach(({width,alpha},i)=>{
      if (!i && !coverage.transfers) return;
      ctx.setLineDash(i===0 ? [9,7] : []);
      for (const {paths,color} of flights) {
        ctx.strokeStyle="#fff";
        ctx.globalAlpha=alpha*0.75;
        ctx.lineWidth=width+2;
        ctx.stroke(paths[i]);
        ctx.strokeStyle=color;
        ctx.globalAlpha=alpha;
        ctx.lineWidth=width;
        ctx.stroke(paths[i]);
      }
    });
    ctx.globalAlpha=1;
    for (const {color,priority,stops} of flights) {
      ctx.fillStyle=color;
      for (const [x,y] of priority) {
        ctx.beginPath();
        ctx.arc(x,y,3.4,0,Math.PI*2);
        ctx.fill();
      }
      if (stops.length===1) dot(local(stops[0]),color,7);
    }
    ctx.restore();
    ctx.strokeStyle="#a51e39";
    ctx.lineWidth=3;
    for (const [row,col] of coverage.remaining) {
      const [x,y]=local([col*spacing,row*spacing]);
      ctx.strokeRect(x-6,y-6,12,12);
    }
    if (coverage.routes.length) dot(local(coverage.routes[0].waypoints[0]),"#133d31",11);
  } else if (view && mission && !incident) {
    const routes: FlightRoute[] = mission.routes;
    const selected = routes[view.craft];

    ctx.lineCap = "round";
    // Dim the rest of this aircraft's trip while preserving exact bends and returns.
    if (!view.fleet) {
      line(selected.waypoints.map(local), "#1538363b", 3);
    }
    for (const [i, route] of routes.entries()) {
      if (!view.fleet && i !== view.craft) continue;
      const samples = route.profile;
      const first = view.fleet ? 0 : view.first;
      const last = view.fleet ? samples.length - 1 : view.last;
      const active = samples.slice(first, last + 1).map(p => local(p.xyz));
      if (first === 0) active.unshift(local(route.waypoints[0]));
      line(active, "#123338dd", view.fleet ? 6.5 : 10);
      line(active, craftColor(i+1), view.fleet ? 3.5 : 5.5);
      if (!view.fleet) {
        let walked = 0;
        for (let j=1; j<active.length; j++) {
          const [x,y] = active[j];
          const dx = x - active[j-1][0], dy = y - active[j-1][1];
          walked += Math.hypot(dx,dy);
          if (walked < 185) continue;
          walked = 0;
          ctx.save();
          ctx.translate(x,y);
          ctx.rotate(Math.atan2(dy,dx));
          line([[-8,-7],[1,0],[-8,7]], "#14343b", 8);
          line([[-8,-7],[1,0],[-8,7]], "#ffffff", 3.5);
          ctx.restore();
        }
        dot(active[0], "#18483b", 9);
        dot(active[active.length-1], "#fff", 8);
        dot(active[active.length-1], "#193f39", 5);
      }
    }
  }
  if (!coverage && view?.gaps && mission?.metrics?.usable && !incident) {
    ctx.lineWidth = 3;
    ctx.strokeStyle = "#993366";
    for (const { row, col } of mission.metrics.uncovered_high_risk_cells ?? []) {
      const [x,y] = local([col * spacing,row * spacing]);
      ctx.strokeRect(x - 6, y - 6, 12, 12);
    }
  }
  const route = incident?.routing;
  const station = data.station ?? route?.station;
  const basePoint = station ? local(station.xyz) : undefined;
  const roadPart=(f:any)=>f && route?.station_gap_m>0 ?
    {...f,geometry:{...f.geometry,coordinates:f.geometry.coordinates.slice(1)}} : f;
  const visible = Number(minute) <= (route?.screen_minutes ?? 30);
  if (visible) feature(roadPart(route?.baseline_route), "#754d34", 10);
  feature(incident?.spread?.spread?.[minute], "#d55419", 4, "#ff6b284f");
  const captions: {point:Pt; name:string; color:string; size:number; offset:Pt}[] = [];
  if (links && !incident && (view || coverage)) {
    ctx.save();
    ctx.lineCap = "round";
    for (const stretch of links.stretches) {
      const points = stretch.map(local);
      if (points.length === 1) dot(points[0], "#c8241a", 6);
      else {
        line(points, "#ffffffe6", 11);
        line(points, "#c8241a", 7);
      }
    }
    for (const xyz of links.relays) {
      const point = local(xyz);
      dot(point, "#6234c5", 14);
      if (links.relays.length === 1)
        captions.push({point, name:"山脊中继", color:"#5626ad", size:21, offset:[-52,24]});
    }
    ctx.restore();
  }
  if (route && visible) {
    route.blocked_edges?.forEach((f: any) => feature(f, "#be3229", 6));
    ctx.save();
    ctx.setLineDash([9,7]);
    feature(route.water_point?.access_route, "#1273c9", 6);
    ctx.restore();
    feature(roadPart(route.route), "#07483f", 10);
    feature(roadPart(route.route), "#39efaa", 6);
    const path=route.route?.geometry?.coordinates;
    if(basePoint && path?.length && route.station_gap_m>0) {
      ctx.save(); ctx.setLineDash([8,5]);
      line([basePoint,geo(path[1])],"#182958",6); ctx.restore();
    }
    const full=route.fire_path;
    if(full){
      const terrain=full.geometry.coordinates.slice(full.properties.road_end_index).map(geo);
      ctx.save();
      ctx.lineCap="round";
      line(terrain,"#fffef1",10);
      ctx.setLineDash([12,12]);
      line(terrain,"#6523a3",6);
      ctx.restore();
    }
    const label=(pos:Pt, name:string, color:string, offset:number)=>{
      dot(pos,color,10);
      captions.push({point:pos, name, color, size:17, offset:[14,offset]});
    };
    if(path?.length){
      if(!basePoint) label(geo(path[0]),"模拟起点","#154c43",-35);
      label(geo(path.at(-1)),"林道交接点","#075c40",12);
    }
    if (route.water_point) label(geo(route.water_point.location),"候选水源","#125d9c",10);
  }
  if(basePoint) {
    dot(basePoint,"#172957",15);
    captions.unshift({point:basePoint, name:"巡护基站", color:"#172957", size:21, offset:[20,-52]});
  }
  if (incident?.triage?.inputs?.location) {
    const pt=geo(incident.triage.inputs.location);
    dot(pt, "#d7361a", 13);
    if(incident.triage.verdict==="CONFIRMED_WILDFIRE" || route?.fire_path){
      captions.unshift({point:pt, name:"火源点", color:"#9d2915", size:20, offset:[-44,-55]});
    }
  }
  else dot([cursor[0] * w, cursor[1] * h], "#102c2a", 9);

  const occupied = captions.map(({point:[x,y]}) => ({left:x-15,top:y-15,width:30,height:30}));
  ctx.save();
  ctx.textAlign="center";
  ctx.textBaseline="middle";
  for (const {point,name,color,size,offset} of captions) {
    ctx.font=`bold ${size}px Microsoft YaHei, sans-serif`;
    const box=captionBox(point,ctx.measureText(name).width+20,size+14,offset,occupied,[w,h]);
    occupied.push(box);
    ctx.fillStyle=color;
    ctx.fillRect(box.left,box.top,box.width,box.height);
    ctx.fillStyle="#fff";
    ctx.fillText(name,box.left+box.width/2,box.top+box.height/2);
  }
  ctx.restore();

}

export function drawRiskCells(ctx:CanvasRenderingContext2D, cells:Iterable<import("./api").RiskCell>, rows:number, cols:number) {
  const dx=ctx.canvas.width/(cols-1),dy=ctx.canvas.height/(rows-1);
  ctx.save();
  ctx.textAlign="center";
  ctx.textBaseline="middle";
  ctx.font=`bold ${Math.min(dx,dy)*0.66}px system-ui`;
  for (const {row,col,level} of cells) {
    const x=col*dx,y=row*dy,high=level==="high";
    ctx.fillStyle=high?"rgba(173,32,17,.73)":"rgba(10,85,102,.76)";
    ctx.fillRect(x-dx/2,y-dy/2,dx,dy);
    ctx.fillStyle="#fff";
    ctx.fillText(high?"+":"−",Math.max(dx/4,Math.min(ctx.canvas.width-dx/4,x)),Math.max(dy/4,Math.min(ctx.canvas.height-dy/4,y)));
  }
  ctx.restore();
}
