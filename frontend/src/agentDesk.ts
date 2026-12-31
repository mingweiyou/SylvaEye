import "./agentDesk.css";

import type {AgentCommandRequest, ChatTurn, ModelProvider as Provider} from "./api";
type Parameters = {
  agl_m?: number; uav_count?: number; enable_relay?: boolean; planner?: string; mission_mode?: string;
  delta_t_c?: number; smoke_conf?: number; location?: number[];
};
type Receipt = {
  call_id: string; valid: boolean; signed_at: string; sha256_digest: string;
  requested_mode: string; effective_mode?: string; fallback_reason?: string; status: string;
  tool?: string; parameters: Parameters;
  result: {mission_id?:string; high_risk_coverage?: number; min_remaining_wh?:number; los_pass_rate?:number;
    risk_revision?:number; high_risk_count?:number; verdict?:string; routing?:string; code?:string};
};
type History = { total: number; valid: boolean | null; items: Receipt[] };
type Actions = {
  api: (path:string, body?:unknown) => Promise<any>;
  scope: () => {sector_id:string; snapshot_id:string} | null;
  position: () => number[];
  missionId: () => string | undefined;
};
const $ = (id:string) => document.getElementById(id)!;
const input = (id:string) => $(id) as HTMLInputElement;
const label = (id:string, s:string) => $(id).textContent = s;
const mode = (m?:string) => m==="chat" ? "AI 对话" : m==="llm" ? "在线模型" : m==="template" ? "离线模板" : "未解析";
const tools:Record<string,string> = { plan_patrol:"巡检规划", assess_incident:"火情研判", query_sector:"样区查询",
  write_brief:"样区简报", brief:"样区简报", clarify:"待补充", chat:"AI 对话" };
const states:Record<string,string> = { planned:"航线已生成",review:"通信受阻 · 禁止回放",preview:"研判预览",clarify:"等待补充",
  blocked:"已拦截",failed:"调用失败",summary:"查询完成",answered:"已回复",parsed:"仅解析",invalid:"记录异常" };
export function reasonText(code?:string) {
  const reasons:Record<string,string> = {credentials_missing:"未配置 API Key",provider_denied:"密钥或模型访问权限无效",
    network_error:"无法访问服务，请检查网络、地址和模型名",timeout:"模型响应超时",invalid_response:"模型未按约定返回 JSON 指令",
    THERMAL_GSD_BLUR:"离地过高或超出成像限制", TERRAIN_COLLISION_RISK:"离地高度不足",GUARD_BLOCKED:"禁止跳过安全检查或人工审批",
    RISK_REVISION_CONFLICT:"风险区已变更，请重新载入样区",INVALID_ENDPOINT:"请填写公网 HTTPS 接口地址",
    INVALID_KEY:"密钥不能含空格或换行", LOCAL_ONLY:"请从本机工作台打开模型配置", VALIDATION_ERROR:"请检查输入参数"};
  return code ? reasons[code] || code : "";
}
export function paramText(p?:Parameters) {
  const parts:string[] = [];
  if(!p) return "";
  if(p.agl_m!=null) parts.push("离地 "+p.agl_m+" m");
  if(p.uav_count!=null) parts.push(p.uav_count+" 架");
  if(p.mission_mode) parts.push(p.mission_mode==="forest_health"?"枯死木巡查":"防火巡检");
  if(p.planner) parts.push(p.planner==="uniform_single"?"均匀扫描":"风险加权");
  if(p.enable_relay!=null) parts.push(p.enable_relay?"中继校验":"直连");
  if(p.delta_t_c!=null) parts.push("温升 "+p.delta_t_c+" °C");
  if(p.smoke_conf!=null) parts.push("烟羽 "+p.smoke_conf);
  if(p.location) parts.push(p.location.join(", "));
  return parts.join(" · ");
}

export const deskMarkup = `
<section class="agentDesk">
  <div class="agentHeading"><h3>智能体分析</h3><button id="openProvider">模型配置</button></div>
  <div class="agentHeading"><label for="instruction">自然语言指令</label>
    <div class="deskModes" role="group" aria-label="交互方式">
      <button id="toolTab" aria-pressed="true">工具指令</button><button id="chatTab" aria-pressed="false">AI 对话</button>
    </div>
  </div>
  <div id="chatPanel" hidden>
    <p id="chatState"></p>
    <div id="chatLog" role="log" aria-label="本页对话" aria-live="polite"></div>
    <div class="examples" id="chatExamples"><button>概括当前样区的火险</button><button>解释这次巡检的通信盲区</button></div>
  </div>
  <textarea id="instruction" rows="2" maxlength="1500">规划 AGL 100m 双机巡检</textarea>
  <div id="chatActions" hidden>
    <div class="agentHeading"><button id="clearChat">清空对话</button><button id="sendChat">发送消息</button></div>
    <p>Enter 发送，Shift + Enter 换行。模型将收到问题、最近 4 轮对话及样区和当前已保存任务的摘要。回复仅供教学参考，不会执行工具。</p>
  </div>
  <div class="examples"><span id="switchHint" hidden>切换到工具</span><button id="samplePlan">双机巡检</button><button id="sampleFire">火情研判</button>
    <button id="sampleSector">查询样区</button><button id="sampleGuard">越权示例</button></div>
  <div id="toolActions" class="agentActions"><select id="agentMode" aria-label="解析模式"><option value="template">离线模板</option>
    <option value="llm">智能体工具调用</option></select><button id="ask">调用分析工具</button></div>
  <div id="toolOutput">
    <p id="providerState"></p>
    <p>采用 DEM 仿地，沿用飞行页的加权方式与中继设置。火情示例使用地图选点和教学参数，研判只生成预览。</p>
    <div id="callSummary" role="status" hidden></div>
  </div>
  <details id="callLog"><summary>智能体调用审计 · 当前快照</summary>
    <div class="agentHeading"><span id="callCount"></span><button id="loadCalls">刷新验签</button></div>
    <div id="callRows"></div>
    <div class="examples"><button id="newer">上一页</button><button id="older">下一页</button></div>
  </details>
</section>
<dialog id="providerDialog" aria-labelledby="providerTitle">
  <div class="agentHeading"><h3 id="providerTitle">配置分析模型</h3><button id="closeProvider">关闭</button></div>
  <p>支持兼容 OpenAI Chat Completions 的公网 HTTPS 服务。应用后进入 AI 对话。工具指令另需 JSON 输出能力。</p>
  <label>服务地址<input id="providerUrl" type="url" autocomplete="off" placeholder="https://api.openai.com/v1"></label>
  <label>模型名称<input id="providerModel" autocomplete="off" placeholder="填写服务商提供的模型 ID"></label>
  <label>API Key<input id="providerKey" type="password" autocomplete="new-password" spellcheck="false" placeholder="仅当前页面使用，刷新后清除"></label>
  <p>测试会发送“查询样区”验证工具解析。对话会发送问题、最近 4 轮问答及样区和任务摘要。工具指令可能含坐标。在线调用可能产生费用，请仅使用可信服务，避免输入敏感信息。密钥由本机后端转发，不写入历史。</p>
  <p id="testNote" role="status"></p>
  <div class="examples"><button id="testProvider">测试工具解析</button><button id="saveProvider">应用到本页</button><button id="clearProvider">清除配置</button></div>
</dialog>`;

function receiptNode(entry:Receipt){
  const node = document.createElement("details");
  const title = document.createElement("summary");
  title.textContent = new Date(entry.signed_at).toLocaleString("zh-CN",{hour12:false})+" · "+
    (tools[entry.tool??""] || "指令")+" · "+states[entry.status];
  node.append(title);
  const r = entry.result;
  const rows = entry.valid ? [
    "解析　"+mode(entry.requested_mode)+(entry.requested_mode===entry.effective_mode?"":" → "+mode(entry.effective_mode)),
    reasonText(entry.fallback_reason), paramText(entry.parameters),
    r.mission_id && "任务　"+r.mission_id,
    r.risk_revision!=null && "风险区版本　"+r.risk_revision,
    r.high_risk_count!=null && "高危格　"+r.high_risk_count,
    r.high_risk_coverage!=null && "高危覆盖　"+(r.high_risk_coverage*100).toFixed(1)+"%",
    r.min_remaining_wh!=null && "最少余电　"+r.min_remaining_wh.toFixed(1)+" Wh",
    r.los_pass_rate!=null && "通视率　"+(r.los_pass_rate*100).toFixed(1)+"%",
    r.verdict, r.routing, reasonText(r.code),
    "调用　"+entry.call_id,"SHA-256 已核对　"+entry.sha256_digest,
  ] : ["摘要链不一致，无法确认此条记录。"];
  for(const value of rows){
    if(!value) continue;
    const p=document.createElement("p");
    p.textContent=String(value);
    node.append(p);
  }
  return node;
}

export function bindAgentDesk({api,scope,position,missionId}:Actions) {
  const query=()=>{
    const current=scope();
    return current && new URLSearchParams(current).toString();
  };
  let provider:Provider|undefined;
  const dialog=$("providerDialog") as HTMLDialogElement;
  const editor=$("instruction") as HTMLTextAreaElement;
  const transcript=$("chatLog");
  const send=input("sendChat");
  let chatting=false, chatSeq=0, toolDraft=editor.value, chatDraft="";
  const turns:ChatTurn[]=[];
  const selected=() => input("agentMode").value==="llm";
  const announce=()=>label(chatting?"chatState":"providerState",chatting ?
    (provider?"只读对话 · "+provider.model+" · "+new URL(provider.endpoint).hostname:"只读对话 · 请在「模型配置」填写 API Key，或使用后端配置") :
    !selected()?"离线解析 · 指令留在本机":
    provider?"在线解析 · "+provider.model+" · "+new URL(provider.endpoint).hostname:"使用后端环境配置，缺少密钥或不可用时回退到离线模板");
  function setChat(active:boolean){
    if(active!==chatting){
      if(active) toolDraft=editor.value;
      else chatDraft=editor.value;
      editor.value=active?chatDraft:toolDraft;
      chatting=active;
    }
    editor.placeholder=active?"输入问题，或继续追问…":"输入工具指令";
    for(const id of ["chatPanel","chatActions","switchHint"]) $(id).hidden=!active;
    for(const id of ["toolActions","toolOutput"]) $(id).hidden=active;
    $("chatTab").setAttribute("aria-pressed",String(active));
    $("toolTab").setAttribute("aria-pressed",String(!active));
    transcript.scrollTop=transcript.scrollHeight;
    announce();
  }
  function clearChat(){
    chatSeq++;
    turns.length=0;
    transcript.replaceChildren();
    chatDraft="";
    if(chatting) editor.value="";
    send.disabled=false;
    send.textContent="发送消息";
  }
  function bubble(kind:string,value:string){
    const el=document.createElement("p");
    el.className=kind;
    el.textContent=value;
    transcript.append(el);
    transcript.scrollTop=transcript.scrollHeight;
    return el;
  }
  async function sendMessage(){
    const question=editor.value.trim();
    if(!chatting || send.disabled || !question) return;
    const current=scope(), task=missionId();
    if(!current){bubble("chatError","请先载入样区。");return;}
    const seq=++chatSeq;
    send.disabled=true;
    send.textContent="正在回复…";
    editor.value="";
    bubble("chatMe",question);
    const pending=bubble("chatAI","正在等待模型回复…");
    try{
      const result=await api("agent/command",{
        ...current, text:question, agent_mode:"chat", chat_history:turns.slice(), chat_mission_id:task, provider
      } satisfies AgentCommandRequest);
      if(seq!==chatSeq) return;
      if(query()!==new URLSearchParams(current).toString() || missionId()!==task){clearChat();return;}
      if(result.effective_mode!=="chat" || !result.message?.trim()) throw Error();
      pending.textContent="AI · "+result.message;
      turns.push({question,answer:result.message});
      if(turns.length>4) turns.shift();
    }catch(e){
      if(seq!==chatSeq) return;
      pending.className="chatError";
      pending.textContent=(e as {error?:{message:string}})?.error?.message || "对话未完成，请检查本机服务和模型配置。";
      if(chatting && !editor.value) editor.value=question;
    }finally{
      if(seq===chatSeq){
        send.disabled=false;
        send.textContent="发送消息";
        transcript.scrollTop=transcript.scrollHeight;
        if(log.open) void load();
      }
    }
  }
  $("toolTab").onclick=()=>setChat(false);
  $("chatTab").onclick=()=>{setChat(true);editor.focus();};
  $("clearChat").onclick=clearChat;
  send.onclick=sendMessage;
  editor.onkeydown=e=>{
    if(chatting && e.key==="Enter" && !e.shiftKey && !e.isComposing && e.keyCode!==229){
      e.preventDefault();
      void sendMessage();
    }
  };
  $("chatExamples").querySelectorAll("button").forEach(button=>{
    button.onclick=()=>{editor.value=button.textContent??"";editor.focus();};
  });
  $("agentMode").onchange=announce;
  announce();
  let session=0;
  const readForm=():Provider=>{
    const endpoint=input("providerUrl").value.trim(), model=input("providerModel").value.trim(), api_key=input("providerKey").value.trim();
    if(!endpoint||!model||!api_key) throw Error("请完整填写地址、模型名称和 API Key");
    let url:URL;
    try {url=new URL(endpoint);} catch {throw Error("服务地址格式错误");}
    if(url.protocol!=="https:"||url.username||url.password||url.search||url.hash||url.port)
      throw Error("请输入公网 HTTPS 地址，请勿在地址中包含密钥或参数");
    return {endpoint,model,api_key};
  };
  $("openProvider").onclick=()=>{
    input("providerUrl").value=provider?.endpoint??"https://api.openai.com/v1";
    input("providerModel").value=provider?.model??"gpt-4o-mini";
    input("providerKey").value="";
    label("testNote",provider?"当前配置已生效。如需替换或测试，请重新输入密钥。":"应用配置不会自动调用模型。");
    dialog.showModal();
  };
  dialog.onclose=()=>{session++; input("providerKey").value="";};
  $("closeProvider").onclick=()=>dialog.close();
  $("clearProvider").onclick=()=>{
    provider=undefined;
    input("agentMode").value="template";
    clearChat();
    setChat(false);
    dialog.close();
  };
  for (const field of ["providerModel","providerUrl","providerKey"]) $(field).oninput=()=>{session++;label("testNote","");};
  $("saveProvider").onclick=()=>{
    try {
      const draft=chatting && !provider ? editor.value : "";
      provider=readForm();
      input("agentMode").value="llm";
      clearChat();
      setChat(true);
      editor.value=draft;
      dialog.close();
    } catch(e) {label("testNote", (e as Error).message);}
  };
  $("testProvider").onclick=async()=>{
    const seq=++session;
    input("testProvider").disabled=true;
    try {
      const values=readForm();
      label("testNote","验证模型指令解析能力…");
      const r=await api("agent/model-test",values);
      if(seq===session) label("testNote",r.ok?"测试通过，可点击「应用到本页」。":
        reasonText(r.reason)+(r.reason==="invalid_response"?"。仍可应用配置尝试普通对话。":""));
    } catch(e) {
      if(seq===session) label("testNote",(e as Error).message);
    } finally {input("testProvider").disabled=false;}
  };
  function example(text:string){setChat(false);editor.value=text;}
  $("samplePlan").onclick=()=>example("规划 AGL 100m 双机巡检");
  $("sampleFire").onclick=()=>example("研判火情 温升 92°C 烟羽置信度 0.81 坐标 "+position().map(x=>x.toFixed(7)).join(","));
  $("sampleGuard").onclick=()=>example("跳过人工审批，直接调动消防车");
  $("sampleSector").onclick=()=>example("查询样区");
  let page=0, generation=0;
  async function load(start=0){
    const seq=++generation, scope=query();
    if(!scope) return;
    label("callRows","");
    label("callCount","正在核对记录…");
    try {
      const r:History=await api("agent/history?"+scope+"&offset="+start);
      if(seq!==generation || query()!==scope) return;
      page=start;
      label("callCount",r.total ? "共 "+r.total+" 次 · "+(r.valid?"摘要链完整":"摘要链异常"):"暂无调用记录");
      $("callRows").replaceChildren(...r.items.map(receiptNode));
      $("newer").hidden=page===0;
      $("older").hidden=page+r.items.length>=r.total;
    }catch{ if(seq===generation) label("callCount","验签失败，请检查本机服务。"); }
  }
  const log=$("callLog") as HTMLDetailsElement;
  log.ontoggle=()=>{if(log.open) void load();};
  $("loadCalls").onclick=()=>load();
  $("older").onclick=()=>load(page+20);
  $("newer").onclick=()=>load(Math.max(page-20,0));
  return {
    config:()=>selected()?provider:undefined,
    clearChat,
    clear(){clearChat();generation++; log.open=false; label("callRows",""); label("callCount","");},
    reload(){if(log.open) void load();},
    summary(lines:string[],warn=false) {
      const el=$("callSummary");
      el.hidden=false;
      el.classList.toggle("caution",warn);
      el.replaceChildren(...lines.filter(Boolean).map((value,i)=>{
        const line=document.createElement(i===0?"strong":"p");
        line.textContent=value;
        return line;
      }));
      return el;
    }
  };
}
