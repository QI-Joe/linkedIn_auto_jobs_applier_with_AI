"use strict";
const el = id => document.getElementById(id);
const stages = {search:"搜索结果", detail:"职位详情", apply:"申请表", review:"最终审阅", login:"需要登录",
  blocked:"平台验证或拦截，已停止导航", expired:"职位已过期", unknown:"未识别页面，请检查控件清单",
  empty:"页面明确提示没有结果", closed:"专用窗口已关闭"};
const methods = {indeed:"Indeed 申请入口", ctgoodjobs:"CTgoodjobs 申请入口", external:"站外申请", entry:"申请入口", unknown:"申请方式未确认"};
let site = "indeed", page = {}, groups = {}, busy = false;
const keywords = () => el("keywords").value.split(/\n/).map(x=>x.trim()).filter(Boolean);
function node(tag, text, style) {
  const item = document.createElement(tag);
  item.textContent = text;
  if (style) item.className = style;
  return item;
}
function status(text, warn=false) {
  el("status").textContent = text;
  el("status").classList.toggle("warn", warn);
}
function renderTerms() {
  el("terms").replaceChildren();
  for (const name of groups[el("group").value] || []) {
    const b = node("button", name);
    const exists = x => x.toLowerCase() === name.toLowerCase();
    b.setAttribute("aria-pressed", String(keywords().some(exists)));
    b.onclick = () => {
      const values = keywords();
      el("keywords").value = (values.some(exists) ? values.filter(x=>!exists(x)) : [...values,name]).join("\n");
      if (keywords().length) plan();
      else changed();
    };
    el("terms").append(b);
  }
}
function changed() {
  el("queue").replaceChildren();
  renderTerms();
}
function queue(data) {
  groups = data.groups;
  if (!el("group").options.length) {
    for (const name of Object.keys(groups)) el("group").add(new Option(name, name));
  }
  changed();
  for (const row of data.rows) {
    const b = node("button", row.keyword);
    b.dataset.keyword = row.keyword;
    b.append(node("small","搜索并读取"));
    b.onclick = () => run("search", {keyword:row.keyword});
    const a = node("a", decodeURI(row.url));
    a.href = row.url;
    a.target = "_blank";
    a.rel = "noreferrer";
    el("queue").append(b, a);
  }
}
function renderControls() {
  const needle = el("filter").value.toLowerCase();
  const action = el("action").value;
  const items = el("items");
  items.replaceChildren();
  const rows = page.controls || [];
  for (const c of rows) {
    if (action && action !== c.action) continue;
    if (![c.label,c.kind,c.action,c.question,...c.options].join(" ").toLowerCase().includes(needle)) continue;
    const row = node("details","");
    const flags = [c.hidden && "隐藏",c.disabled && "禁用",c.required && "必填"].filter(Boolean);
    row.append(node("summary",[c.action,c.label || c.kind,...flags].join(" · ")));
    if (c.question) row.append(node("p",c.question));
    if (c.options.length) row.append(node("p",c.options.join(" / ")));
    row.append(node("code",[c.kind,c.scope,c.locator].join(" · ")));
    items.append(row);
  }
  el("count").textContent = items.children.length + " / " + rows.length;
}
function show(data) {
  page = data;
  el("results").replaceChildren();
  el("saved").replaceChildren();
  el("action").length = 1;
  el("filter").value = "";
  for (const action of [...new Set((page.controls || []).map(c=>c.action))].sort())
    el("action").add(new Option(action,action));
  renderControls();
  el("tab").length = 1;
  for (let i=0; i < data.tabs; i++)
    el("tab").add(new Option("标签 " + (i+1) + (i===data.tab ? " · 已读" : ""), String(i)));
  el("tab").value = "";
  const counts = data.stage==="search" ? [data.keyword || "手动搜索", data.jobs.length+" 个职位", "新增 "+data.added, "累计 "+data.total] : [];
  const messages = [stages[data.stage], ...counts, ...(data.warnings || [])].filter(Boolean);
  status(messages.join(" · ") || "请选择搜索词。", ["blocked","unknown","login","expired"].includes(data.stage));
  for (const b of el("queue").querySelectorAll("button")) {
    b.classList.toggle("active", b.dataset.keyword===data.keyword);
    if (data.stage==="closed") b.querySelector("small").textContent = "搜索并读取";
    if (data.keyword===b.dataset.keyword)
      b.querySelector("small").textContent = "本页 "+data.jobs.length+" · 新增 "+data.added;
  }
  for (const file of data.saved || []) {
    el("saved").append(node("p", (file.selected?"已选择":"可选")+" · "+(file.version ? "同名 "+file.version : "站内 CV")+" · 尚未验证文件内容"));
  }
  for (const job of data.jobs || []) {
    const card = node("article","");
    card.append(node("b",job.title));
    card.append(node("p",[job.company,job.location,job.experience,job.salary,job.posted].filter(Boolean).join(" · "),"hint"));
    if (job.highlights?.length) card.append(node("p",job.highlights.join(" · ")));
    if (job.apply_method) card.append(node("p",methods[job.apply_method] || methods.unknown));
    if (job.resume) card.append(node("p","本机建议 "+job.resume.version+" · "+(job.resume.cached?"命中缓存 · ":"")+job.resume.reason,"ok"));
    if (job.description) {
      const d = node("details","");
      d.append(node("summary",job.apply_method?"查看职位描述":"查看摘录"),node("p",job.description));
      card.append(d);
    }
    if (data.stage==="search") {
      const open = node("button","读取详情","subtle");
      open.onclick = () => run("detail",{id:job.id});
      card.append(open,node("small","  "+(job.fresh?"新增":"已见")+" · "+job.id));
    }
    el("results").append(card);
  }
  el("results").scrollTop = 0;
}
async function run(action, extra={}) {
  if (busy) return;
  busy = true;
  const controls = "button, #group, #tab, #keywords";
  document.querySelectorAll(controls).forEach(b=>b.disabled=true);
  if (action!=="plan") status("正在读取专用 Chrome…");
  try {
    const response = await fetch("/api/frontend",{method:"POST", headers:{"X-Panel":"local","Content-Type":"application/json"},
      body:JSON.stringify({action,site,revision:page.revision,...extra})});
    const data = await response.json();
    if (!response.ok) throw Error(data.error || "请刷新工作台");
    if (action==="plan") queue(data);
    else show(data);
  } catch(e) {
    if (action!=="plan") show({});
    status(e.message,true);
  } finally {
    busy = false;
    document.querySelectorAll(controls).forEach(b=>b.disabled=false);
    el("next").disabled = !page.has_next;
  }
}
const plan = () => run("plan",{terms:keywords()});
el("group").onchange = renderTerms;
el("keywords").oninput = changed;
el("build").onclick = plan;
el("read").onclick = () => run("read",{tab:el("tab").value===""?null:Number(el("tab").value)});
for (const name of ["list","next","close"]) el(name).onclick = () => run(name);
el("action").onchange = el("filter").oninput = renderControls;
const sites = document.querySelectorAll("[data-site]");
for (const button of sites) button.onclick = () => {
  site = button.dataset.site;
  for (const b of sites) b.setAttribute("aria-pressed",String(b===button));
  show({});
  changed();
  if (keywords().length) plan();
};
plan();
