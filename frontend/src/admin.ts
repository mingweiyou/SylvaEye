import {fetchSettings, patchSettings, fetchWeatherLocations, fetchHealth} from "./api"
import type {SystemSettings, SystemSettingsPatch} from "./api"

export function bindAdministration(onSaved?: (counts: SystemSettings["resources"]) => void) {
  const dialog = document.createElement("dialog")
  dialog.id = "admin"
  dialog.setAttribute("aria-labelledby","adminTitle")
  dialog.innerHTML = '<form method="dialog"><button class="close">关闭</button></form>' +
    '<small>SYLVAEYE　 /　管理</small><h2 id="adminTitle">教学资源与设备档案</h2>' +
    '<p id="sysHealth"></p><form id="adminForm"><fieldset disabled>' +
    '<h3>模拟资源清单</h3><p>保存后随下一次火情研判留存。已有工单沿用研判时的清单。</p>' +
    '<div class="counts"><label>车辆<input name="vehicles" type="number" min="0" required></label>' +
    '<label>人员<input name="personnel" type="number" min="0" required></label>' +
    '<label>装备<input name="equipment" type="number" min="0" required></label></div>' +
    '<h3>参考气象与离线设备</h3><p>城市用于设置查询偏好。航线和火情仍使用所选样区快照的气象。设备档案仅保存参数，不会连接硬件。</p>' +
    '<label>参考城市<select name="weather_location"></select></label>' +
    '<div class="pair"><label>模拟机协议<input name="protocol" maxlength="40"></label>' +
    '<label>波特率<input type="number" name="baud_rate" min="300" max="921600"></label></div>' +
    '<label>模拟相机<select name="camera"></select></label>' +
    '<label>档案名称<input name="cameraName" maxlength="100" placeholder="选填，仅保存模拟标识"></label>' +
    '<button id="saveConfig">保存演练配置</button></fieldset></form><p role="status" id="adminStatus"></p>'
  document.body.append(dialog)
  const form = dialog.querySelector<HTMLFormElement>("#adminForm")!
  const fieldset = form.querySelector("fieldset")!
  const output = dialog.querySelector("#adminStatus")!
  const field = (name:string)=>form.elements.namedItem(name) as HTMLInputElement
  const camera = form.querySelector<HTMLSelectElement>('[name="camera"]')!
  const city = form.querySelector<HTMLSelectElement>('[name="weather_location"]')!
  let config:SystemSettings
  let serial = 0
  function populate(s:SystemSettings) {
    config = s
    for(const key of ["vehicles","personnel","equipment"] as const) field(key).value=String(s.resources[key])
    field("protocol").value=s.drone.protocol??""
    field("baud_rate").value=String(s.drone.baud_rate??"")
    city.value=s.weather_location
    camera.replaceChildren(new Option("添加模拟档案",""), ...s.cameras.map(c=>new Option(c.name,c.id)))
    field("cameraName").value=""
  }
  camera.onchange=()=>{field("cameraName").value=config.cameras.find(c=>c.id===camera.value)?.name??""}
  document.getElementById("manage")!.onclick=async()=>{
    const run=++serial
    dialog.showModal()
    fieldset.disabled=true
    output.textContent="正在读取本地配置…"
    try {
      const [settings,locations,health]=await Promise.all([fetchSettings(),fetchWeatherLocations(),fetchHealth()])
      if(run!==serial) return
      dialog.querySelector("#sysHealth")!.textContent="数据库 "+health.database+"　算法 "+health.algorithm_version+"　设备未连接"
      city.replaceChildren(...locations.locations.map(l=>new Option(l.name,l.code)))
      populate(settings)
      fieldset.disabled=false
      output.textContent=""
    } catch(e){output.textContent=String(e)}
  }
  form.onsubmit=async(e)=>{
    e.preventDefault()
    if(fieldset.disabled) return
    const run=serial
    const values:SystemSettingsPatch={
      resources:{vehicles:field("vehicles").valueAsNumber,personnel:field("personnel").valueAsNumber,
                 equipment:field("equipment").valueAsNumber},
      weather_location:city.value,
    }
    const protocol=field("protocol").value.trim()
    const baud=field("baud_rate").valueAsNumber
    if(protocol||Number.isInteger(baud)) values.drone={...(protocol?{protocol}:{}),...(Number.isInteger(baud)?{baud_rate:baud}:{})}
    const label=field("cameraName").value.trim()
    if(label) {
      values.cameras=config.cameras.map(({id,name,url})=>({id,url,name:id===camera.value?label:name}))
      if(!camera.value) {
        const id=crypto.randomUUID()
        values.cameras.push({id,name:label,url:"simulated://camera/"+id})
      }
    }
    fieldset.disabled=true
    try {
      const saved=await patchSettings(values)
      if(run!==serial) return
      populate(saved)
      onSaved?.(saved.resources)
      output.textContent="已保存 · 资源未现场核验，设备未连接"
    }catch(err){output.textContent=String(err)}
    finally{if(run===serial) fieldset.disabled=false}
  }
}
