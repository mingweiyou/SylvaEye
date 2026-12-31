import type {FireAssessment,VisualDecision,VisualReviewRequest} from "./api";

// A future stream adapter can supply a decoded video frame here.
// This build creates local object URLs only and requests no device permissions.
export interface FrameSource { element: HTMLImageElement | HTMLVideoElement; release():void }
function localSource(file:File):FrameSource {
  const video=["video/webm","video/mp4"].includes(file.type);
  if(!video && !["image/jpeg","image/png","image/webp"].includes(file.type))
    throw Error("请选择 JPG、PNG、WebP、MP4 或 WebM 文件");
  const url=URL.createObjectURL(file);
  const element=video?document.createElement("video"):new Image();
  if(element instanceof HTMLVideoElement) {
    element.controls=true; element.preload="auto"; element.playsInline=true; element.muted=true;
  }
  element.src=url;
  return {element,release(){
    if(element instanceof HTMLVideoElement) element.pause();
    element.removeAttribute("src"); URL.revokeObjectURL(url);
  }};
}

export function openVisualReview(event:FireAssessment,send:(body:VisualReviewRequest)=>Promise<void>){
  const dialog=document.createElement("dialog");
  dialog.id="visualReview";
  dialog.setAttribute("aria-labelledby","visualTitle");
  dialog.innerHTML=`<form id="visualForm">
    <div class="visualHeading"><h2 id="visualTitle">人工影像确认</h2><button type="button" id="visualClose">关闭</button></div>
    <p id="visualOrigin"></p>
    <div class="visualHeading"><b>无人机影像窗口</b><small>实时通道未接入 · 本地回放</small></div>
    <div id="mediaStage">载入该事件的图片或视频</div>
    <input id="visualFile" type="file" accept="image/png,image/jpeg,image/webp,video/mp4,video/webm" aria-label="选择本地影像">
    <button type="button" id="freezeFrame" hidden>截取当前帧</button>
    <canvas id="stillFrame" hidden></canvas>
    <p id="visualNotice" role="status"></p>
    <small>影像留在浏览器中。仅记录画面摘要和复核信息，无法验证拍摄来源。</small>
    <div class="pair"><label>复核人（模拟身份）<input id="visualActor" maxlength="100" required></label>
    <label>复核结论<select id="visualDecision" required><option value="">请选择</option><option value="fire">确认明火</option><option value="false_alarm">排除明火</option><option value="recheck">仍不确定，需补拍</option></select></label></div>
    <label>影像依据<textarea id="visualReason" rows="2" maxlength="500" placeholder="说明画面中的火光、烟羽、裸岩或遮挡情况" required></textarea></label>
    <label><input type="checkbox" required id="visualCheck"> 我已查看所选画面，并确认其对应本事件</label>
    <button id="saveVisual" disabled>登记复核并更新报告</button>
    <small>本操作不会批准或派遣资源。</small>
    </form>`;
  document.body.append(dialog);
  const q=<T extends HTMLElement=HTMLElement>(id:string)=>dialog.querySelector<T>("#"+id)!;
  const form=q<HTMLFormElement>("visualForm"), file=q<HTMLInputElement>("visualFile");
  const stage=q("mediaStage"), note=q("visualNotice"), still=q<HTMLCanvasElement>("stillFrame");
  const save=q<HTMLButtonElement>("saveVisual"), check=q<HTMLInputElement>("visualCheck");
  const choice=q<HTMLSelectElement>("visualDecision"), actor=q<HTMLInputElement>("visualActor"), reason=q<HTMLTextAreaElement>("visualReason");
  let source:FrameSource|undefined, hash="", generation=0, busy=false;
  function invalidate(){
    generation++; hash=""; check.checked=false; choice.value=""; reason.value="";
    still.hidden=true; save.disabled=true;
  }
  function release(){
    invalidate(); source?.release(); source=undefined;
    stage.textContent="载入该事件的图片或视频"; note.textContent=""; q("freezeFrame").hidden=true;
  }
  function enable(){save.disabled=busy||!hash||!check.checked||!choice.value||!actor.value.trim()||!reason.value.trim()}
  form.oninput=enable;
  async function capture(){
    const media=source?.element;
    if(!media||busy) return;
    invalidate();
    const run=generation;
    try {
      const video=media instanceof HTMLVideoElement;
      if(video) media.pause();
      const w=video?media.videoWidth:media.naturalWidth, h=video?media.videoHeight:media.naturalHeight;
      if(!w||!h||(video&&(media.seeking||media.readyState<2))) throw Error("请等待影像载入完成");
      const scale=Math.min(1,1600/Math.max(w,h));
      still.width=Math.max(1,Math.round(w*scale)); still.height=Math.max(1,Math.round(h*scale));
      still.getContext("2d")!.drawImage(media,0,0,still.width,still.height);
      const blob=await new Promise<Blob>((resolve,reject)=>still.toBlob(b=>b?resolve(b):reject(Error("无法截帧"))));
      const bytes=await crypto.subtle.digest("SHA-256",await blob.arrayBuffer());
      if(run!==generation) return;
      hash=Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,"0")).join("");
      still.hidden=!video;
      note.textContent=(video?"已截取 "+media.currentTime.toFixed(2)+" 秒画面":"已载入图片")+" · 画面摘要 "+hash.slice(0,12);
      enable();
    }catch(e){if(run===generation) note.textContent=String(e)}
  }
  file.onchange=()=>{
    release();
    const item=file.files?.[0]; if(!item)return;
    try{
      source=localSource(item);
      const el=source.element;
      stage.replaceChildren(el);
      el.onerror=()=>{if(source?.element===el){invalidate();note.textContent="无法解码，请更换文件"}};
      if(el instanceof HTMLVideoElement){
        q("freezeFrame").hidden=false;
        note.textContent="播放至需要确认的位置，再截取当前帧。";
        el.onplay=el.onseeking=()=>{if(source?.element===el){invalidate();note.textContent="请重新截取当前帧"}};
      }else el.onload=()=>{if(source?.element===el) void capture()};
    }catch(e){note.textContent=String(e)}
  };
  q("freezeFrame").onclick=capture;
  q("visualClose").onclick=()=>dialog.close();
  dialog.oncancel=e=>{if(busy)e.preventDefault()};
  dialog.onclose=()=>{release();dialog.remove()};
  form.onsubmit=async e=>{
    e.preventDefault();
    const digest=event.routing.evidence_digest;
    if(!digest||!source||save.disabled||busy)return;
    busy=true; form.inert=true;
    note.textContent="正在核对事件并更新报告…";
    try{
      await send({sector_id:event.sector_id,snapshot_id:event.snapshot_id,evidence_digest:digest,
        reviewer:actor.value.trim(),reason:reason.value.trim(),manual_confirmed:check.checked,
        media_type:source.element instanceof HTMLVideoElement?"local_video":"local_image",
        frame_sha256:hash,decision:choice.value as VisualDecision});
      dialog.close();
    }catch(e){note.textContent=String(e)}
    finally{busy=false;form.inert=false;enable()}
  };
  const t=event.triage, pos=t.inputs?.location?.map(x=>x.toFixed(5)).join(", ");
  const origin=q("visualOrigin");
  origin.textContent="事件 "+event.incident_id.slice(0,8)+" · "+(t.telemetry?.uav_id??"演练输入")+" · "+pos+
      " · 温升 "+t.inputs?.delta_t_c+" °C · 烟羽 "+t.inputs?.smoke_conf;
  if(event.routing.status==="UNAVAILABLE_WEATHER"){
    for(const option of choice.options) option.disabled=option.value!=="recheck";
    origin.textContent+=" · 气象缺失，仅可登记待补拍";
  }
  dialog.showModal();
}
