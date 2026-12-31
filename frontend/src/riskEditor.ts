import type {RiskCell, RiskUpdate, RiskView} from "./api";
import {drawMap, drawRiskCells} from "./atlas";
import "./riskEditor.css";

type Mode=RiskCell["level"]|"erase";
type BrushMap=Map<number,RiskCell>;
type Snapshot=RiskView & {sector:{name:string};snapshot_id:string;source_metadata:{manifest:{grid_spacing_m:number}}};

export function paint(cells:BrushMap, rows:number, cols:number, row:number, col:number, radius:number, mode:Mode) {
  for(let y=Math.max(0,row-radius);y<=Math.min(rows-1,row+radius);y++) {
    for(let x=Math.max(0,col-radius);x<=Math.min(cols-1,col+radius);x++) {
      if ((x-col)**2+(y-row)**2>radius**2) continue;
      const key=y*cols+x;
      if (mode==="erase") cells.delete(key);
      else cells.set(key,{row:y,col:x,level:mode});
    }
  }
}

export function openRiskEditor(snapshot:Snapshot, sector_id:string, replan:boolean,
                              save:(update:RiskUpdate,plan:boolean)=>Promise<void>) {
  const {risk_layer:layer,base_risk_grid:base,high_risk_threshold:threshold}=snapshot;
  const rows=base.length,cols=base[0].length,spacing=snapshot.source_metadata.manifest.grid_spacing_m;
  const dialog=document.createElement("dialog");
  dialog.id="riskEditor";
  dialog.setAttribute("aria-labelledby","zoneTitle");
  dialog.innerHTML=`<div class="zoneHead"><div><small>后台管理　/　教学巡检</small><h2 id="zoneTitle">高风险区管理</h2></div>
    <button type="button" id="zoneClose" aria-label="关闭风险区管理">关闭</button></div>
    <div class="zoneLayout"><section>
      <div class="zoneBoard"><canvas id="zoneMap" aria-label="点击或拖动画笔编辑巡检优先级"></canvas>
      <canvas id="zoneInk" width="960" height="960"></canvas><span id="zoneBrush" hidden></span></div>
      <p class="zoneCaption">↑ 北　 <b>＋ 提高</b>　<em>− 降低</em>　底图为原始教学火险</p>
    </section>
    <form id="zoneForm"><strong id="zonePlace"></strong><div id="zoneSnap"></div>
      <div class="zoneStats"><div>高危网格<strong id="zoneCount"></strong></div><div>人工调整<strong id="zoneChanges"></strong></div></div>
      <div class="zoneModes" role="group" aria-label="画笔">
        <button type="button" data-level="high" aria-pressed="true">＋ 增加</button>
        <button type="button" data-level="low" aria-pressed="false">− 减少</button>
        <button type="button" data-level="erase" aria-pressed="false">局部还原</button></div>
      <label>画笔半径　<output id="zoneSize"></output><input type="range" id="zoneRadius" min="0" max="6" value="2"></label>
      <div class="zoneActions"><button type="button" id="zoneUndo">撤销上一步</button><button type="button" id="zoneReset">全部还原</button></div>
      <p>点击或拖动地图调整优先级。调低不代表现场安全。保存前可撤销，原始数据和历史任务保留。</p>
      <label>模拟操作员<input id="zoneActor" maxlength="40" placeholder="例如　巡护员 A" required></label>
      <label>调整原因<input id="zoneReason" maxlength="160" placeholder="例如　增加林道入口巡查" required></label>
      <div id="zoneLast"></div>
      <label class="zoneCheck"><input type="checkbox" id="zonePlan"> 保存后按当前参数重新规划</label>
      <div id="zoneError" role="alert"></div>
      <button id="zoneSave" class="primary" type="submit" disabled>保存调整</button>
    </form></div>`;
  document.body.append(dialog);
  const el=<T extends HTMLElement=HTMLElement>(id:string)=>dialog.querySelector<T>("#"+id)!;
  const surface=el<HTMLCanvasElement>("zoneMap"),ink=el<HTMLCanvasElement>("zoneInk");
  const brush=el("zoneBrush"),radius=el<HTMLInputElement>("zoneRadius");
  const apply=el<HTMLButtonElement>("zoneSave"),undo=el<HTMLButtonElement>("zoneUndo");
  const rerun=el<HTMLInputElement>("zonePlan");
  rerun.checked=replan;
  rerun.disabled=!replan;
  if(!replan) rerun.parentElement!.textContent="保存后可在飞行规划选择风险加权。";
  else rerun.parentElement!.title="重新规划会生成新的教学仿真任务";
  el("zonePlace").textContent=snapshot.sector.name+"　·　版本 "+layer.revision;
  el("zoneSnap").textContent=snapshot.snapshot_id;
  el("zoneLast").textContent=layer.updated_at ? "上次调整　"+layer.operator+" · "+layer.reason+" · "+new Date(layer.updated_at).toLocaleString() : "";
  drawMap(surface,{...snapshot,risk_grid:base,risk_layer:null},null,null,[-1,-1],true,"30");
  const initial:BrushMap=new Map(layer.cells.map(cell=>[cell.row*cols+cell.col,cell]));
  let draft=new Map(initial),mode:Mode="high",busy=false;
  const history:BrushMap[]=[];
  function remember() {
    if (history.length>=50) history.shift();
    history.push(new Map(draft));
  }
  const baseline=base.flat().filter(v=>v>0 && v>=threshold).length;
  function redraw(){
    const ctx=ink.getContext("2d")!;
    ctx.clearRect(0,0,ink.width,ink.height);
    drawRiskCells(ctx,draft.values(),rows,cols);
    let high=baseline, plus=0;
    for(const {row,col,level} of draft.values()){
      const wasHigh=base[row][col]>0 && base[row][col]>=threshold;
      high+=Number(level==="high")-Number(wasHigh);
      if(level==="high") plus++;
    }
    el("zoneCount").textContent=`${snapshot.high_risk_count} → ${high}`;
    el("zoneChanges").textContent=`+${plus}　−${draft.size-plus}`;
    undo.disabled=!history.length;
    apply.disabled=busy || (draft.size===initial.size && [...draft].every(([key,v])=>initial.get(key)?.level===v.level));
    el<HTMLButtonElement>("zoneReset").disabled=draft.size===0;
    el("zoneSize").textContent=+radius.value?`${+radius.value*spacing} m`:"单格";
    brush.style.width=((+radius.value*2+1)/(cols-1)*100)+"%";
    brush.style.height=((+radius.value*2+1)/(rows-1)*100)+"%";
  }
  const tools=dialog.querySelectorAll<HTMLButtonElement>("[data-level]");
  for(const tool of tools) tool.onclick=()=>{
    mode=tool.dataset.level as Mode;
    tools.forEach(t=>t.setAttribute("aria-pressed",String(t===tool)));
  };
  radius.oninput=redraw;
  undo.onclick=()=>{ draft=history.pop()??draft;redraw(); };
  el("zoneReset").onclick=()=>{remember();draft.clear();redraw();};
  let last:[number,number]|undefined;
  function stroke(e:PointerEvent){
    const box=surface.getBoundingClientRect();
    const row=Math.round((e.clientY-box.top)/box.height*(rows-1));
    const col=Math.round((e.clientX-box.left)/box.width*(cols-1));
    brush.hidden=row<0||row>=rows||col<0||col>=cols;
    if (brush.hidden) {last=undefined;return;}
    brush.style.left=col/(cols-1)*100+"%";
    brush.style.top=row/(rows-1)*100+"%";
    if (busy || !surface.hasPointerCapture(e.pointerId)) return;
    const [r,c]=last??[row,col],steps=Math.max(1,Math.abs(row-r),Math.abs(col-c));
    for(let i=1;i<=steps;i++)
      paint(draft,rows,cols,Math.round(r+(row-r)*i/steps),Math.round(c+(col-c)*i/steps),+radius.value,mode);
    last=[row,col];redraw();
  }
  surface.onpointerdown=e=>{
    if(!e.isPrimary||e.button!==0||busy)return;
    surface.setPointerCapture(e.pointerId);remember();last=undefined;stroke(e);
  };
  surface.onpointermove=stroke;
  surface.onpointerleave=()=>{brush.hidden=true;};
  surface.onlostpointercapture=()=>{last=undefined;};
  el("zoneClose").onclick=()=>{if(!busy)dialog.close();};
  dialog.oncancel=e=>{if(busy)e.preventDefault();};
  dialog.onclose=()=>dialog.remove();
  el("zoneForm").onsubmit=async e=>{
    e.preventDefault();
    if(busy||apply.disabled)return;
    const operator=el<HTMLInputElement>("zoneActor").value.trim();
    const reason=el<HTMLInputElement>("zoneReason").value.trim();
    if(!operator||!reason){el("zoneError").textContent="请填写操作员和调整原因";return;}
    busy=true; apply.disabled=true;
    el("zoneError").textContent="";
    el("zoneForm").inert=true;
    try {
      await save({sector_id,snapshot_id:snapshot.snapshot_id,revision:layer.revision,
        cells:[...draft.values()],operator,reason},rerun.checked);
      dialog.close();
    } catch(err) {el("zoneError").textContent=String(err);}
    finally {busy=false;el("zoneForm").inert=false;redraw();}
  };
  redraw();dialog.showModal();
}
