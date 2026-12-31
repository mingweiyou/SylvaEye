export type Sample = {
  xyz: number[];
  terrain_m: number;
  agl_m: number;
  gsd_m_px: number;
  link: { los: boolean; min_margin_m: number; status: string; direct_margin_m?: number };
};
export type Span = { first: number; last: number };
export type RouteView = Span & {
  craft: number;
  fleet: boolean;
  gaps: boolean;
};
export type FlightRoute = { waypoints: number[][]; profile: Sample[]; uav_id: string };

// Distances follow the planner's horizontal metre grid. Preserve every original sample.
export function measureRoute(route: FlightRoute) {
  let previous = route.waypoints[0], total = 0;
  const metres = route.profile.map(({ xyz }) => {
    total += Math.hypot(xyz[0] - previous[0], xyz[1] - previous[1]);
    previous = xyz;
    return total;
  });
  const spans: Span[] = [];
  let first = 0;
  for (let i = 1; i < metres.length - 1; i++) {
    if (metres[i] >= (spans.length + 1) * 5000 && total - metres[i] > 250) {
      spans.push({ first, last: i });
      first = i;
    }
  }
  if (metres.length) spans.push({ first, last: metres.length - 1 });
  return { metres, spans, total };
}

export function weakest(points: Sample[], span: Span) {
  let index = span.first;
  for (let i = index + 1; i <= span.last; i++)
    if (points[i].link.min_margin_m < points[index].link.min_margin_m) index = i;
  return index;
}

export function nearestSample(metres: number[], span: Span, target: number) {
  let lo = span.first, hi = span.last;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    if (metres[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  return lo > span.first && Math.abs(metres[lo-1] - target) < Math.abs(metres[lo] - target) ? lo - 1 : lo;
}

// Two aligned plots share one distance scale and one movable inspection cursor.
export function drawProfile(
  el: HTMLElement, points: Sample[], metres: number[], span: Span,
  onPick: (index: number) => void,
) {
  const width = Math.max(el.clientWidth, 230);
  const left = 46, right = width - 23;
  const start = metres[span.first], end = metres[span.last];
  const range = end - start || 1;
  const x = (i: number) => left + (metres[i]-start) * (right-left) / range;
  const rows = points.slice(span.first, span.last + 1);
  const ground = rows.map(p => p.terrain_m);
  const altitude = rows.map(p => p.xyz[2]);
  const margin = rows.map(p => p.link.min_margin_m);
  const round = (v: number) => Math.round(v*10)/10;
  const yMin = Math.floor(Math.min(...ground)/50)*50;
  const yStep = Math.max(25, Math.ceil((Math.max(...altitude)-yMin)/200)*50);
  const yMax = yMin + yStep * 4;
  const y = (v:number) => 151 - (v-yMin)*116/(yMax-yMin);
  const low = Math.min(0, Math.floor(Math.min(...margin)/10)*10);
  const high = Math.max(10,Math.ceil(Math.max(...margin)/10)*10);
  const los = (v:number) => 273 - (v-low)*64/(high-low);
  const path = (values:number[], scale:(n:number)=>number) =>
    values.map((v,j) => (j ? "L" : "M") + round(x(span.first+j)) + " " + round(scale(v))).join("");
  const plot = (values:number[], scale:(n:number)=>number, base:number, color:string, fill:string) => {
    const d = path(values,scale);
    return '<path fill="'+fill+'" d="'+d+'L'+x(span.last)+' '+base+'H'+left+'Z"/>' +
      '<path stroke="'+color+'" stroke-width="1.9" fill="none" stroke-linejoin="round" d="'+d+'"/>';
  };
  const rule = (v:number, top:number, zero=false) =>
    '<path d="M'+left+' '+top+'H'+right+'" stroke="'+(zero ? '#a35b43' : '#dfe9e4')+'" '+(zero ? 'stroke-dasharray="4 4"' : '')+'/>' +
    '<text x="'+(left-8)+'" y="'+(top+4)+'" text-anchor="end">'+v+'</text>';
  let svg = '<svg width="100%" height="303" role="img" aria-label="上图为地面与飞行海拔，下图为通信余量，共用横向航程刻度">';
  svg += '<text x="0" y="16" class="plotTitle">海拔（m）</text>';
  svg += '<g transform="translate('+(width-146)+' 12)"><path stroke="#30836a" stroke-width="3" d="M0 0h16"/><text x="21" y="4">地面</text><path stroke="#cd651f" stroke-width="3" d="M65 0h16"/><text x="86" y="4">飞行海拔</text></g>';
  svg += '<text x="0" y="190" class="plotTitle">通信余量（m）</text><text x="'+right+'" y="190" text-anchor="end">已扣除 15 m 净空</text>';
  for (let i=0; i<=4; i++) {
    const v = yMin + i*yStep;
    svg += rule(v, y(v));
  }
  const ticks = width < 470 ? 2 : 5;
  for (let j=0; j<=ticks; j++) {
    const at = left + (right-left)*j/ticks;
    svg += '<path d="M'+at+' 35V151M'+at+' 209V273" stroke="#e7eeeb" stroke-dasharray="3 3"/>';
    svg += '<text x="'+at+'" y="295" text-anchor="middle">'+((start+(end-start)*j/ticks)/1000).toFixed(2)+'</text>';
  }
  svg += plot(ground,y,151,'#30836a','#dcefe5') + plot(altitude,y,151,'#cd651f','none');
  svg += rule(high,209);
  if (low < 0) svg += rule(low,273);
  if (low === 0) svg += rule(high/2,los(high/2));
  svg += plot(margin,los,los(0),'#3c70b3','#e5effc');
  if (low < 0) svg += '<clipPath id="belowZero"><rect x="'+left+'" y="'+los(0)+'" width="'+width+'" height="64"/></clipPath><g clip-path="url(#belowZero)">'+plot(margin,los,los(0),'#c03626','#ffe0db')+'</g>';
  svg += rule(0,los(0),true);
  svg += '<g class="reading"><path stroke="#264e49" stroke-dasharray="3 3" d="M0 32V153M0 206V276"/><circle r="4" fill="#cd651f"/><circle r="4" fill="#30836a"/><circle r="4" fill="#3c70b3"/></g></svg>';
  el.innerHTML = svg;
  const cursor = el.querySelector(".reading")!;
  const dots = cursor.querySelectorAll("circle");
  const pick = (ev: PointerEvent) => {
    const ratio = Math.min(1, Math.max(0, (ev.clientX-el.getBoundingClientRect().left-left)/(right-left)));
    onPick(nearestSample(metres,span,start+ratio*range));
  };
  el.onpointerdown = e => { el.setPointerCapture(e.pointerId); pick(e); };
  el.onpointermove = e => { if (el.hasPointerCapture(e.pointerId)) pick(e); };
  return (index: number) => {
    const p = points[index];
    cursor.setAttribute("transform", "translate("+x(index)+" 0)");
    [y(p.xyz[2]), y(p.terrain_m), los(p.link.min_margin_m)].forEach((v,k) => dots[k].setAttribute("cy",String(v)));
    dots[2].setAttribute("fill", p.link.los ? "#3c70b3" : "#c03626");
  };
}
