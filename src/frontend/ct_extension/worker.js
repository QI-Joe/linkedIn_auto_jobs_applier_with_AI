"use strict";
importScripts("bridge-key.js");

const JOBS = "https://jobs.ctgoodjobs.hk";
const WWW = "https://www.ctgoodjobs.hk";
const terms = ["AI Engineer", "Machine Learning Engineer", "Python Developer", "Software Engineer",
               "Analyst Programmer", "Data Engineer", "Backend Developer", "Generative AI"];
const store = chrome.storage.session;

function safePage(url) {
  const u = new URL(url);
  return (u.origin === JOBS && /^\/jobs?\//.test(u.pathname)) ||
    (u.origin === WWW && u.pathname.toLowerCase().startsWith("/ctjob/apply/"));
}
function searchUrl(word) {
  return JOBS+"/jobs/"+word.toLowerCase().replaceAll(" ","-")+"-jobs?post_date=3";
}
async function api(body) {
  const res = await fetch("http://127.0.0.1:8766/ct", {
    method:"POST", headers:{"X-CT-Key":CT_KEY,"Content-Type":"application/json"},
    credentials:"omit",redirect:"error",cache:"no-store",body:JSON.stringify(body)
  });
  if (!res.ok) throw Error("本机程序拒绝请求");
  return await res.json();
}
async function badge(label, title) {
  await chrome.action.setBadgeText({text:label});
  await chrome.action.setTitle({title});
}
async function halt(reason) {
  await store.remove("run");
  await badge("停",reason);
}
async function start() {
  const prev=(await store.get("run")).run;
  if (prev) return halt("已停止。再次点击可继续，未知回执将保持锁定。");
  const s=await api({action:"status"});
  if (!s.ok || s.unknown || s.sent>=s.target) return halt(s.unknown?"上次回执待核对":"批次不可启动或已达标");
  const tab = await chrome.tabs.create({url:"about:blank"});
  const run = {tab:tab.id,token:crypto.randomUUID(),next:1,word:terms[0],stage:"list",queue:[],seen:[],sent:s.sent,target:s.target};
  await store.set({run});
  await badge(String(s.sent),"运行中 · 再点一次停止");
  await chrome.tabs.update(tab.id,{url:searchUrl(run.word)});
}
let starting=false;
chrome.action.onClicked.addListener(async () => {
  if(starting) return;
  starting=true;
  try {await start();} catch {await halt("无法连接本机 CTgoodjobs 服务");}
  finally {starting=false;}
});
chrome.tabs.onRemoved.addListener(async tabId=>{
  if ((await store.get("run")).run?.tab===tabId) await halt("投递标签已关闭");
});
async function live(r) {
  return (await store.get("run")).run?.token === r.token;
}
async function save(r) {
  if (!await live(r)) throw Error("任务已停止");
  await store.set({run:r});
}
async function advance(r) {
  delete r.apply;
  delete r.card;
  let url;
  if (r.queue.length) {
    r.card=r.queue.shift();
    r.stage="detail";
    url=r.card.url;
    if (new URL(url).origin!==JOBS || new URL(url).pathname.split("/")[2]!==r.card.id)
      throw Error("职位链接未核实");
  } else if (r.next<terms.length) {
    r.word=terms[r.next++];
    r.stage="list";
    url=searchUrl(r.word);
  } else {
    await halt("已检查全部关键词");
    return {stop:"已检查全部关键词"};
  }
  await save(r);
  return {go:url};
}

async function handle(msg,sender) {
  const r=(await store.get("run")).run;
  if (!r || sender.frameId!==0 || sender.tab?.id!==r.tab || !safePage(sender.url)) return {};
  const u=new URL(sender.url);
  const id=r.card?.id || "";
  const url=u.origin+u.pathname+u.search;
  if (msg.cmd==="hello") {
    if (r.stage==="sent") return {stage:r.stage,card:r.card};
    if (r.stage==="list" && url===searchUrl(r.word)) return {stage:r.stage};
    if (r.stage==="detail" && u.origin+u.pathname===r.card.url) return {stage:r.stage,card:r.card};
    if (r.stage==="form" && url===r.apply) return {stage:r.stage,card:r.card};
    await halt("页面偏离预期流程，已停止");
    return {stop:"当前地址与申请目标不一致"};
  }
  if (msg.cmd==="block") {
    await halt(msg.reason);
    await api({action:"note",id,reason:msg.reason});
    return {stop:msg.reason};
  }
  if (r.stage==="list" && msg.cmd==="list" && url===searchUrl(r.word)) {
    const data=await api({action:"list",keyword:r.word,url,html:msg.html});
    if (!Array.isArray(data.cards)) throw Error("列表未核实");
    for(const card of data.cards) if(!r.seen.includes(card.id)) {
      r.queue.push(card);
      r.seen.push(card.id);
    }
    return advance(r);
  }
  if (r.stage==="detail" && u.origin+u.pathname===r.card.url) {
    if(msg.cmd==="skip") {
      await api({action:"note",id,reason:msg.reason});
      return advance(r);
    }
    if(msg.cmd==="detail") {
      const data=await api({action:"detail",id,url:r.card.url,html:msg.html,apply_url:msg.apply});
      if(!data.ok) return advance(r);
      const a=new URL(data.apply_url);
      if(a.origin!==WWW || a.pathname.toLowerCase()!=="/ctjob/apply/jobapply.asp" ||
         a.searchParams.getAll("m_jobid").join(",")!==id || msg.apply!==a.href) throw Error("申请链接不匹配");
      r.stage="form";
      r.apply=a.href;
      await save(r);
      return {go:r.apply};
    }
  }
  if (r.stage==="form" && url===r.apply && ["inspect","resume","reserve"].includes(msg.cmd)) {
    const payload={action:msg.cmd,url,id};
    if(msg.cmd==="inspect") payload.controls=msg.controls;
    if(msg.cmd==="reserve") {
      r.stage="sent"; // 在许可发出前先锁定，跨页或中断不会重新点击
      await save(r);
    }
    const result=await api(payload);
    if(!result.ok || !await live(r)) throw Error(result.reason||"未获本机许可");
    return result;
  }
  if(r.stage==="sent" && msg.cmd==="success" && u.origin===WWW) {
    const result=await api({action:"success",id,url,receipt:msg.receipt});
    if(!result.ok || result.sent!==r.sent+1) throw Error("回执未经核实，禁止重发");
    r.sent=result.sent;
    await badge(String(r.sent),"CTgoodjobs 已确认 "+r.sent+" 份");
    if(r.sent>=r.target) {
      await store.remove("run");
      return {stop:"已达目标，共 "+r.sent+" 份"};
    }
    return advance(r);
  }
  return {};
}
chrome.runtime.onMessage.addListener((msg,sender,respond)=>{
  handle(msg,sender).then(respond).catch(async e=>{
    await halt("已暂停 · "+e.message);
    respond({stop:e.message});
  });
  return true;
});
