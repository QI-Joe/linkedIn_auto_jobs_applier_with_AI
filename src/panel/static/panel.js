"use strict";
const $ = id => document.getElementById(id);
const names = {jobsdb:"JobsDB", linkedin:"LinkedIn"};
const states = {idle:"待启动", running:"运行中", paused:"已暂停",
                stopping:"停止中", stopped:"已停止", done:"已结束"};
let config, site = "linkedin", last = {}, busy = false, polling = false, closed = false, promptAction;
const drafts = {
  jobsdb:{keywords:["AI engineering","software engineering"], hours:408, target:5, model:"harness", headless:true},
  linkedin:{keywords:["AI Engineer", "Machine Learning Engineer", "software engineering"], hours:168, target:5, model:"harness", headless:true}
};
function duration(n) {return n===1 ? "近 1 小时" : "近 "+ n/24 +" 天";}
function readPlan() {
  // JobsDB 的三种模式只映射到现有参数，不复用 LinkedIn 的提交授权。
  const jobsdb=site==="jobsdb";
  const submit=jobsdb ? $("jobsdbFull").checked : $("submit").checked;
  const draft=jobsdb ? submit || $("jobsdbDraft").checked : $("draft").checked;
  return {platform:site, keywords:$("keywords").value.split("\n").map(w=>w.trim()).filter(Boolean),
          hours:Number($("hours").value), model:jobsdb && draft ? "harness" : $("model").value,
          target:Number($("target").value), headless:$("mode").value==="headless", submit, draft,
          auto_confirm:site==="linkedin" && submit && $("autoConfirm").checked};
}
function loadPlan(platform, plan) {
  site = platform;
  for(const tab of document.querySelectorAll("[data-site]")) tab.setAttribute("aria-pressed",tab.dataset.site===site);
  $("hours").replaceChildren(...config.hours[site].map(h=>new Option(duration(h),h)));
  $("keywords").value = plan.keywords.join("\n");
  $("tip").textContent = site==="linkedin" ? '逐行搜索并去重。同一行可用 AND、OR、NOT 和引号。近 1 小时从近 24 小时中核实发布时间。' : "";
  for(const key of ["hours","model","target"]) $(key).value=plan[key];
  $("mode").value=plan.headless?"headless":"headed";
  $("submit").checked = !!plan.submit;
  $("autoConfirm").checked = plan.auto_confirm===true;
  $("draft").checked = !!plan.draft;
  $("jobsdbModes").hidden=site!=="jobsdb";
  if(site==="jobsdb") $(plan.submit ? "jobsdbFull" : plan.draft ? "jobsdbDraft" : "jobsdbScreen").checked=true;
  caption();
}
function caption(){
  const jobsdb=site==="jobsdb";
  const generate=jobsdb && !$("jobsdbScreen").checked;
  $("model").disabled=generate;
  if(generate) $("model").value="harness";
  const multi = $("model").value === "harness";
  $("draftBox").hidden=jobsdb || !multi;
  $("draft").disabled=jobsdb || !multi;
  $("submitBox").hidden=jobsdb;
  $("submit").disabled=jobsdb || multi;
  if(jobsdb){
    $("draft").checked=generate;
    $("submit").checked=$("jobsdbFull").checked;
    $("jobsdbInfo").textContent=$("submit").checked
      ? "双轮复核后选择原版 PDF 并定制纯文本求职信。核验通过后自动提交，不逐份询问。请先确认已获 JobsDB 平台授权。"
      : generate ? "双轮复核后选择原版 PDF 并定制纯文本求职信。仅保存在本机，不上传、不提交。"
                 : "仅评估岗位匹配度，可选单轮模型或双轮复核。不生成材料、不提交。";
  }else{
    if(!multi) $("draft").checked=false;
    if(multi) $("submit").checked=false;
  }
  $("draftInfo").hidden=jobsdb || !$("draft").checked;
  const allowAuto=site==="linkedin" && $("submit").checked && !multi;
  $("autoConfirmBox").hidden=!allowAuto;
  $("autoConfirm").disabled=!allowAuto;
  if(!allowAuto) $("autoConfirm").checked=false;
  $("submitHint").textContent=multi ? "双轮复核不提交" : "逐岗选原版 PDF，求职信文本框用 OpenRouter 定制";
  if(config?.thresholds){
    const limits=config.thresholds;
    $("policy").textContent=multi
      ? "双轮复核会将岗位和 env/plain_text_resume.yaml 中的技术摘要发给 OpenRouter。请先脱敏，累计上限 5 美元。"
      : "工程 / AI ≥ "+limits.engineering+" 分，其他 ≥ "+limits.other+" 分。忽略年龄和工龄，排除金融业务及其他硬条件不符的岗位。";
  }
  if(jobsdb && config?.thresholds) $("policy").textContent+=generate
    ? " 请确认 JobsDB 允许本次自动操作。"
    : " 请先确认 JobsDB 允许本次自动检索。";
  $("start").textContent = $("submit").checked ? (jobsdb ? "完整申请 · 真实投递" : "启动真实投递")
    : $("draft").checked ? "开始筛选并生成草稿" : "开始筛选";
  if($("autoConfirm").checked) $("start").textContent="启动自动提交";
  if(!last.state || last.state==="idle"){
    $("goal").textContent = "/ "+$("target").value;
    $("unit").textContent = $("submit").checked ? "已提交" : generate ? "材料就绪" : "已匹配";
  }
}
function render(s) {
  const active = ["running","paused","stopping"].includes(s.state);
  const plan = s.plan;
  if(active && s.id!==last.id) loadPlan(plan.platform, plan);
  if(!active && plan && (last.id!==s.id || last.state!==s.state)){
    $("submit").checked=false;
    if(site==="jobsdb") $("jobsdbScreen").checked=true;
  }
  document.body.classList.toggle("active",active);
  $("settings").disabled = active;
  $("start").disabled = active;
  for(const key of ["resume","shutdown","approve","decline"]) $(key).disabled=false;
  if(active) $("start").textContent = "任务配置已锁定";
  else caption();
  $("stop").hidden = !active;
  $("stop").disabled = s.state==="stopping";
  $("resume").hidden = s.state!=="paused";
  const pending=s.approval;
  $("approval").hidden=!pending || s.state!=="running";
  if(pending){
    $("candidateJob").textContent=pending.title+" / "+pending.company+" · "+pending.job_id+" · 简历 "+pending.resume;
    const decide=approve=>sync("decide",{id:s.id,token:pending.token,approve});
    $("approve").onclick=()=>decide(true);
    $("decline").onclick=()=>decide(false);
  }
  const finished = {target:"已达标", exhausted:"职位已查完", quota:"今日额度已用完"};
  $("badge").textContent = finished[s.finish_reason] || states[s.state];
  $("result").hidden = s.state!=="done";
  $("result").textContent = s.state==="done" ? s.events[0].text : "";
  $("badge").dataset.state=s.state;
  if(!plan && last.plan) {
    // 服务重启时，清除上一轮的统计和真实投递开关。
    location.reload();
    return;
  }
  if(plan) {
    $("title").textContent=names[plan.platform]+(plan.auto_confirm?" · 自动提交":plan.submit?" · 真实投递":plan.draft?" · 筛选与草稿":" · 仅筛选");
    $("current").textContent = s.keyword || "准备中";
    $("summary").textContent = duration(plan.hours)+" · "+(plan.headless?"无头":"有头")+" · "+config.models[plan.model];
    $("scores").hidden = s.scored === undefined;
    $("scores").textContent = '模型评分 '+s.scored+' 个 · 通过 '+s.passed+' 个 · 未送模型 '+s.unscored+' 个 · 尚未完成 '+Math.max(0,s.found-s.scanned)+' 个';
    $("audit").hidden = !s.audit_file || !(s.scored+s.unscored);
    $("audit").textContent = "本轮筛选记录 · "+s.audit_file;
    const count = plan.submit?s.sent:s.matched;
    $("number").textContent = count;
    $("unit").textContent = plan.submit?"已提交":plan.platform==="jobsdb" && plan.draft?"材料就绪":"已匹配";
    $("goal").textContent = "/ "+plan.target;
    $("arc").setAttribute("stroke-dasharray",100*count/plan.target+" 100");
    for(const key of ["found","scanned","matched","skipped","review"]) $(key).textContent = s[key];
  }
  if(JSON.stringify(last.followups)!==JSON.stringify(s.followups)){
    const items=s.followups||[];
    $("followups").hidden=!items.length;
    $("followCount").textContent=items.length+" 个 · 点击职位查看原页";
    $("followList").replaceChildren(...items.map(item=>{
      const row=document.createElement("li"), link=document.createElement("a");
      link.href=item.url;
      link.target="_blank";
      link.rel="noopener noreferrer";
      link.textContent=item.title+" / "+item.company;
      row.append(link,document.createTextNode(item.reason));
      return row;
    }));
  }
  if(!last.state || JSON.stringify(last.events)!==JSON.stringify(s.events)){
    const rows=(s.events||[{text:"启动后，这里会显示检索、筛选和提交结果。"}]).map(e=>{
      const li=document.createElement("li"), time=document.createElement("time");
      li.className=e.kind||"";
      time.textContent=e.time||"";
      if(e.time) li.append(time);
      li.append(document.createTextNode(e.text));
      return li;
    });
    $("events").replaceChildren(...rows);
  }
  // 一轮任务中可能连续审批多份申请，甚至重新审阅同一职位。
  if(s.state!=="running") clearFrame();
  else if(s.id!==last.id || s.preview_job_id!==last.preview_job_id ||
          pending?.job_id!==last.approval?.job_id || pending?.token!==last.approval?.token)
    clearFrame("等待当前岗位画面…");
  last=s;
  if($("preview").open && !document.hidden && s.state==="running") updateFrame();
}
let frameTicket=0, fetchingFrame=false;
function clearFrame(message="启动任务后可查看"){
  frameTicket++;
  fetchingFrame=false;
  $("frame").hidden=true;
  $("frame").removeAttribute("src");
  $("frameInfo").textContent=message;
}
async function updateFrame(){
  if(last.state!=="running" || closed) return;
  const view=$("preview").open && !document.hidden;
  if(!view) clearFrame();
  if(fetchingFrame) return;
  const ticket=++frameTicket, id=last.id;
  const job_id=last.approval?.job_id ?? last.preview_job_id ?? "";
  const token=last.approval?.token ?? "";
  fetchingFrame=view;
  try{
    const frame=await api("preview",{id,view,job_id,token});
    if(ticket!==frameTicket || id!==last.id || !view || last.state!=="running") return;
    if(!frame.image || frame.job_id!==job_id || frame.token!==token)
      return clearFrame("等待下一步画面…");
    // 先解码再显示，损坏的图像不能让上一帧留在审阅卡片中。
    const image=new Image();
    image.src="data:image/jpeg;base64,"+frame.image;
    await image.decode();
    if(ticket!==frameTicket) return;
    $("frameInfo").textContent=frame.time+" · "+frame.caption;
    $("frame").src=image.src;
    $("frame").hidden=false;
  }catch{
    if(ticket===frameTicket) clearFrame("预览暂不可用，任务状态见运行记录");
  }finally{
    if(ticket===frameTicket) fetchingFrame=false;
  }
}
$("preview").ontoggle=updateFrame;
document.addEventListener("visibilitychange",()=>{if($("preview").open) updateFrame();});
async function api(path, data) {
  const options=data ? {method:"POST",headers:{"Content-Type":"application/json","X-Panel":"local"},
                        body:JSON.stringify(data)} : {};
  // 本机服务失去响应时释放轮询，绝不因超时重发命令。
  options.signal=AbortSignal.timeout(10000);
  const res=await fetch("/api/"+path,options);
  const value=await res.json();
  if(!res.ok) throw Error(value.error||"请求被拒绝");
  return value;
}
async function sync(action="status", data) {
  // 每次只容许一个状态请求在途。新命令可抢先，旧状态不得覆盖该命令的结果。
  if(closed || busy || (polling && action==="status")) return;
  const ticket=++sync.version;
  if(action==="status") polling=true;
  else {
    busy=true;
    if(action==="decide") clearFrame("正在核对审批状态…");
    for(const key of ["settings","start","stop","resume","shutdown","approve","decline"]) $(key).disabled=true;
    if(action==="start") $("start").textContent="正在启动…";
  }
  try {
    if(!config){
      config=await api("config");
      $("model").replaceChildren(...Object.entries(config.models).map(([v,n])=>new Option(n,v)));
      loadPlan(site,drafts[site]);
    }
    const s=await api(action,data);
    if(ticket!==sync.version) return;
    render(s);
    closed=action==="shutdown";
    $("connection").textContent=closed?"服务已关闭":"本机在线 · "+(config.build || "旧版服务，请重启");
    $("connection").className=closed?"":"on";
    if(closed) for(const input of document.querySelectorAll("button, fieldset")) input.disabled=true;
  } catch(e) {
    if(ticket!==sync.version) return;
    // 请求失败不等于后台未执行，在下一份有效状态到达前锁定操作。
    for(const key of ["start","resume","approve","decline","shutdown"]) $(key).disabled=true;
    if(action==="status"){
      clearFrame("连接中断");
      $("connection").textContent="连接中断";
      $("connection").className="";
    } else {
      $("error").hidden=false;
      $("error").textContent=e.name==="TimeoutError" ? "响应超时，正在核对任务状态，请勿重复操作" : e.message;
      setTimeout(()=>$("error").hidden=true,5000);
    }
  } finally {
    if(action==="status") polling=false;
    else busy=false;
  }
}
sync.version=0;
function ask(title,text,fn,accept="确认"){
  $("question").textContent=title;
  $("explain").textContent=text;
  $("accept").textContent=accept;
  promptAction=fn;
  $("confirm").showModal();
}
$("accept").onclick=()=>{$("confirm").close();promptAction();};
$("cancel").onclick=()=>$("confirm").close();
$("submit").onchange=caption;
$("autoConfirm").onchange=caption;
$("draft").onchange=caption;
$("jobsdbModes").onchange=caption;
$("model").onchange=caption;
$("target").oninput=caption;
for(const tab of document.querySelectorAll("[data-site]")) tab.onclick=()=>{
  // 平台切换只记住搜索偏好，不跨任务恢复真实投递授权。
  drafts[site]={...readPlan(), submit:false, draft:false, auto_confirm:false};
  loadPlan(tab.dataset.site,drafts[tab.dataset.site]);
};
$("form").onsubmit=e=>{
  e.preventDefault();
  const plan=readPlan();
  const start=()=>sync("start",plan);
  if(!plan.submit) return start();
  const scope=names[site]+(plan.headless?" · 无头":" · 有头")+" · "+duration(plan.hours)+" · 最多 "+plan.target+" 份\n"+
    plan.keywords.join(" → ");
  if(site==="jobsdb"){
    ask("确认启动 JobsDB 完整申请？",scope+
        "\n\n双轮复核后，为匹配的职位选择原版 PDF 并定制纯文本求职信。首次使用的简历版本可能上传为 Resume.pdf。"+
        "\n\n核验通过后将自动向雇主提交，不逐份询问。关闭网页后任务仍会运行。"+
        "\n\n请确认已获 JobsDB 平台授权，允许本次自动检索与真实投递。",start,"已获授权，确认投递");
    return;
  }
  const review=plan.auto_confirm ? "核验通过后，程序将直接向雇主提交本轮申请，不逐份询问。" : "每份申请在审阅页等待你确认。";
  ask(plan.auto_confirm?"确认启动 LinkedIn 自动提交？":"确认启动真实投递？",scope+
      "\n\n先复核时间范围内的技术故障岗位，再搜索新职位。首次使用的简历版本可能上传为 Resume.pdf。"+
      review+"关闭网页后任务仍在后台运行。",start);
};
$("stop").onclick=()=>sync("stop",{id:last.id});
$("resume").onclick=()=>sync("resume",{id:last.id});
$("shutdown").onclick=()=>{
  const id=last.id;
  ask("关闭本机服务？","将停止任务并退出面板。已经发出的申请无法撤回。",()=>sync("shutdown",{id}));
};
sync();
setInterval(()=>sync(),1800);
