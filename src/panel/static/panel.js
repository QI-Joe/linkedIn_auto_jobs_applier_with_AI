"use strict";
const $ = id => document.getElementById(id);
const names = {jobsdb:"JobsDB", linkedin:"LinkedIn"};
const states = {idle:"待启动", running:"运行中", paused:"已暂停",
                stopping:"停止中", stopped:"已停止", done:"已结束"};
let config, site = "linkedin", last = {}, busy = false, closed = false, promptAction;
const drafts = {
  jobsdb:{keywords:["AI engineering","software engineering"], hours:336, target:30, model:"deepseek", headless:true},
  linkedin:{keywords:["AI Engineer", "Machine Learning Engineer", "software engineering"], hours:168, target:20, model:"deepseek", headless:true}
};
function duration(n) {return n===1 ? "近 1 小时" : "近 "+ n/24 +" 天";}
function readPlan() {
  return {platform:site, keywords:$("keywords").value.split("\n").map(w=>w.trim()).filter(Boolean),
          hours:Number($("hours").value), model:$("model").value, target:Number($("target").value),
          headless:$("mode").value==="headless", submit:$("submit").checked};
}
function loadPlan(platform, plan) {
  site = platform;
  for(const tab of document.querySelectorAll("[data-site]")) tab.setAttribute("aria-pressed",tab.dataset.site===site);
  $("hours").replaceChildren(...config.hours[site].map(h=>new Option(duration(h),h)));
  $("keywords").value = plan.keywords.join("\n");
  $("tip").textContent = site==="linkedin" ? '默认近 7 天。真实投递先复核近 7 天技术故障，再逐行搜索去重。展开只读窗口可看填表过程。' : "";
  for(const key of ["hours","model","target"]) $(key).value=plan[key];
  $("mode").value=plan.headless?"headless":"headed";
  $("submit").checked = !!plan.submit;
  caption();
}
function caption(){
  $("start").textContent = $("submit").checked ? "启动真实投递" : "开始筛选";
  if(!last.state || last.state==="idle"){
    $("goal").textContent = "/ "+$("target").value;
    $("unit").textContent = $("submit").checked ? "已提交" : "已匹配";
  }
}
function render(s) {
  const active = ["running","paused","stopping"].includes(s.state);
  const plan = s.plan;
  if(active && s.id!==last.id) loadPlan(plan.platform, plan);
  if(!active && plan && (last.id!==s.id || last.state!==s.state)) $("submit").checked=false;
  document.body.classList.toggle("active",active);
  $("settings").disabled = active;
  $("start").disabled = active;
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
    $("title").textContent=names[plan.platform]+(plan.submit?" · 真实投递":" · 仅筛选");
    $("current").textContent = s.keyword || "准备中";
    $("summary").textContent = duration(plan.hours)+" · "+(plan.headless?"无头":"有头")+" · "+config.models[plan.model];
    $("scores").hidden = s.scored === undefined;
    $("scores").textContent = '模型评分 '+s.scored+' 个 · 通过 '+s.passed+' 个 · 未送模型 '+s.unscored+' 个';
    $("audit").hidden = !s.audit_file || !(s.scored+s.unscored);
    $("audit").textContent = "本轮筛选记录 · "+s.audit_file;
    const count = plan.submit?s.sent:s.matched;
    $("number").textContent = count;
    $("unit").textContent = plan.submit?"已提交":"已匹配";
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
  if(s.id!==last.id || s.state!=="running") clearFrame();
  last=s;
}
let frameTicket=0;
function clearFrame(message="启动任务后可查看"){
  frameTicket++;
  $("frame").hidden=true;
  $("frame").removeAttribute("src");
  $("frameInfo").textContent=message;
}
async function updateFrame(){
  const id=last.id, ticket=++frameTicket;
  if(last.state!=="running" || closed) return;
  const view=$("preview").open && !document.hidden;
  if(!view) clearFrame();
  try{
    const frame=await api("preview",{id,view});
    if(ticket!==frameTicket || id!==last.id || !view || last.state!=="running") return;
    if(!frame.image) return clearFrame("等待下一步画面…");
    $("frameInfo").textContent=frame.time+" · "+frame.caption;
    $("frame").src="data:image/jpeg;base64,"+frame.image;
    $("frame").hidden=false;
  }catch{
    if(ticket===frameTicket) clearFrame("预览暂不可用，任务状态见运行记录");
  }
}
$("preview").ontoggle=updateFrame;
setInterval(()=>{
  if($("preview").open && !document.hidden && last.state==="running" && !closed) updateFrame();
}, 700);
document.addEventListener("visibilitychange",()=>{if($("preview").open) updateFrame();});
async function api(path, data) {
  const options=data ? {method:"POST",headers:{"Content-Type":"application/json","X-Panel":"local"},
                        body:JSON.stringify(data)} : {};
  const res=await fetch("/api/"+path,options);
  const value=await res.json();
  if(!res.ok) throw Error(value.error||"请求被拒绝");
  return value;
}
async function sync(action="status", data) {
  if(closed || busy && action==="status") return;
  const ticket=++sync.version;
  if(action!=="status") busy=true;
  try {
    if(!config){
      config=await api("config");
      $("model").replaceChildren(...Object.entries(config.models).map(([v,n])=>new Option(n,v)));
      const limits=config.thresholds;
      if(limits) $("policy").textContent="工程 / AI ≥ "+limits.engineering+" 分，其他 ≥ "+limits.other+" 分。忽略年龄和工龄，排除金融业务及其他硬条件不符的岗位。";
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
    if(action==="status"){
      clearFrame("连接中断");
      $("connection").textContent="连接中断";
      $("connection").className="";
      $("start").disabled=true;
    } else {
      $("error").hidden=false;
      $("error").textContent=e.message;
      setTimeout(()=>$("error").hidden=true,5000);
    }
  } finally {
    if(ticket===sync.version) busy=false;
  }
}
sync.version=0;
function ask(title,text,fn){
  $("question").textContent=title;
  $("explain").textContent=text;
  promptAction=fn;
  $("confirm").showModal();
}
$("accept").onclick=()=>{$("confirm").close();promptAction();};
$("cancel").onclick=()=>$("confirm").close();
$("submit").onchange=caption;
$("target").oninput=caption;
for(const tab of document.querySelectorAll("[data-site]")) tab.onclick=()=>{
  drafts[site]=readPlan();
  loadPlan(tab.dataset.site,drafts[tab.dataset.site]);
};
$("form").onsubmit=e=>{
  e.preventDefault();
  const plan=readPlan();
  const start=()=>sync("start",plan);
  if(!plan.submit) return start();
  ask("确认启动真实投递？",names[site]+(plan.headless?" · 无头":" · 有头")+" · "+duration(plan.hours)+" · 最多 "+plan.target+" 份\n"+
    plan.keywords.join(" → ")+"\n\n首次使用的简历版本可能上传为 Resume.pdf。"+
    (site==="linkedin"?"先重试近七天已通过评分的技术故障岗位，再搜索新职位。每份申请在审阅页等待你确认。":"JobsDB 会附带求职信并自动提交。")+"关闭网页后任务仍在后台运行。",start);
};
$("stop").onclick=()=>sync("stop",{id:last.id});
$("resume").onclick=()=>sync("resume",{id:last.id});
$("shutdown").onclick=()=>{
  const id=last.id;
  ask("关闭本机服务？","将停止任务并退出面板。已经发出的申请无法撤回。",()=>sync("shutdown",{id}));
};
sync();
setInterval(()=>sync(),1800);
