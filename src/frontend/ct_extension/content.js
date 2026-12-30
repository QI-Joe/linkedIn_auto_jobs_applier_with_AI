"use strict";
const ask = msg => chrome.runtime.sendMessage(msg);
const sleep = ms => new Promise(resolve=>setTimeout(resolve,ms));
const shown = el => !!el.getClientRects().length && getComputedStyle(el).visibility!=="hidden";
const clean = s => String(s||"").normalize("NFKC").toLowerCase().replace(/\s+/g," ").trim();
const mark = text => {
  let box=document.getElementById("ct-local-run-info");
  if(!box) {
    box=document.createElement("div");
    box.id="ct-local-run-info";
    box.style.cssText="position:fixed;left:12px;bottom:18px;z-index:2147483647;color:#fff;background:#163e4f;padding:10px 15px;border-radius:8px;font:14px system-ui;max-width:500px;pointer-events:none";
    document.documentElement.appendChild(box);
  }
  box.textContent="本机投递程序 · "+text;
};
async function next(reply) {
  if(reply.stop){mark(reply.stop);return;}
  if(reply.go) {
    await sleep(850);
    location.assign(reply.go);
  }
}
function blocked() {
  return /just a moment|请稍候|請稍候|access denied|verify you are human/i.test(document.title) ||
    document.querySelector("#challenge-form,#cf-challenge-running") ||
    [...document.querySelectorAll('input[type=password]')].some(shown);
}
async function stop(reason) {
  mark(reason);
  await ask({cmd:"block",reason});
}
function publicMarkup(root) {
  // 仅复制公开招聘信息，去掉账号导航、用户控件、跟踪参数和隐式表单属性。
  const copy=root.cloneNode(true);
  copy.querySelectorAll("style,form,nav,header,footer,textarea,input,select,iframe,noscript,img,svg,template,[contenteditable],#ct-local-run-info").forEach(n=>n.remove());
  for(const node of [copy,...copy.querySelectorAll("*")]){
    if(node.tagName==="SCRIPT" && node.type!=="application/ld+json"){node.remove(); continue;}
    for(const attr of [...node.attributes]){
      if(!["class","id","itemprop","type","title","data-job-id","href","hidden","aria-hidden"].includes(attr.name))node.removeAttribute(attr.name);
    }
    if(node.hasAttribute("href")){
      let u;
      try {u=new URL(node.getAttribute("href"),location.href);} catch {node.removeAttribute("href");continue;}
      if(u.origin==="https://jobs.ctgoodjobs.hk" && /^\/(job|company)\//.test(u.pathname))node.setAttribute("href",u.pathname);
      else if(u.origin==="https://www.ctgoodjobs.hk" && u.pathname.toLowerCase()==="/ctjob/apply/jobapply.asp")
        node.setAttribute("href",u.origin+u.pathname+"?m_jobid="+encodeURIComponent(u.searchParams.get("m_jobid")));
      else node.removeAttribute("href");
    }
  }
  return copy.outerHTML;
}
function description() {
  const wrapper=document.createElement("section");
  const selectors=['.jd__job-title','h1','.jd__comp','#jd__desc','.job-description','a.act-apply','a.btn--apply','script[type="application/ld+json"]'];
  for(const el of document.querySelectorAll(selectors.join(","))){
    if(el.tagName==="SCRIPT" || shown(el))wrapper.appendChild(el.cloneNode(true));
  }
  return publicMarkup(wrapper);
}
function labelOf(el) {
  const label=el.labels?.[0]?.innerText || el.getAttribute("aria-label") ||
    ((el.tagName==="BUTTON" || el.tagName==="A") ? el.innerText : el.type==="submit" ? el.value : "");
  return clean(label).replace(/\S+@\S+|\b\d{6,}\b/g,"[已隐藏]").slice(0,100);
}
function controls() {
  return [...document.querySelectorAll("input:not([type=hidden]),select,textarea,button,a.btn,[role=button]")]
    .filter(el=>shown(el)||el.type==="file")
    .slice(0,90).map(el=>({tag:el.tagName.toLowerCase(),type:el.type||"",name:(el.name||"").slice(0,60),
       id:el.id.slice(0,60),label:labelOf(el),required:!!el.required,checked:!!el.checked}));
}
function identity(card) {
  const text=clean(document.body.innerText);
  return !blocked() && text.includes(clean(card.title)) && text.includes(clean(card.company)) &&
    new URL(location.href).searchParams.getAll("m_jobid").join(",")===card.id;
}
function confirmReceipt(card) {
  const body=clean(document.body.innerText);
  if(!body.includes(clean(card.title)) || !body.includes(clean(card.company)))return "";
  const match=body.match(/your application has been (?:successfully )?(?:sent|submitted)|application (?:sent|submitted) successfully|申請已成功(?:提交|送出)/i);
  return match?.[0] || "";
}
async function receipt(card) {
  for(let i=0;i<25;i++){
    const message=confirmReceipt(card);
    if(message)return next(await ask({cmd:"success",receipt:message}));
    await sleep(600);
  }
  await stop("未取得可核对的同岗回执，已锁定本岗，请勿重发");
}
async function applyForm(card) {
  const log=await ask({cmd:"inspect",controls:controls()});
  if(!log.ok || !identity(card))return stop("请检查申请页职位、公司及登录状态");
  const files=[...document.querySelectorAll('input[type=file]')].filter(f=>!f.disabled && /resume|\bcv\b|履歷|簡歷/i.test([f.id,f.name,labelOf(f)].join(" ")));
  if(files.length!==1 || !files[0].form)return stop("已记录控件，未核实唯一简历上传入口");
  const file=files[0], form=file.form;
  function submitButton(){
    const buttons=[...form.querySelectorAll('button,input[type=submit]')].filter(b=>shown(b)&&!b.disabled &&
      /^(submit application|apply now|send application|遞交申請|立即申請)$/.test(labelOf(b)));
    if(buttons.length!==1 || buttons[0].form!==form)return null;
    const destination=new URL(buttons[0].getAttribute("formaction")||form.action,location.href);
    if(destination.origin!==location.origin || !destination.pathname.toLowerCase().startsWith("/ctjob/apply/"))return null;
    return buttons[0];
  }
  function simpleForm(){
    return identity(card) && file.isConnected && file.form===form && !confirmReceipt(card) &&
      ![...form.elements].some(x=>!x.disabled && (
         (x.type==="file" && x!==file && x.files.length) ||
         (x.type==="checkbox" && (x.required || x.checked)) || (x.type==="radio" && (x.required||x.checked)) ||
         (x.tagName==="TEXTAREA" && (x.required||x.value.trim())) ||
         (x.tagName==="SELECT" && shown(x)) ||
         (["text","number","tel","email","url"].includes(x.type) && shown(x) &&
          (!x.autocomplete || !["email","tel","name","given-name","family-name"].includes(x.autocomplete) || !x.value.trim()))
      ));
  }
  if(file.files.length || !submitButton() || !simpleForm())return stop("表单有附加问题或已有附件，已记录控件，未提交");
  const doc=await ask({cmd:"resume"});
  if(!doc.ok||!simpleForm()||!doc.filename.toLowerCase().endsWith(".pdf"))return stop("简历或表单未核实");
  const bytes=Uint8Array.from(atob(doc.base64),c=>c.charCodeAt(0));
  if(String.fromCharCode(...bytes.slice(0,5))!=="%PDF-")return stop("需要有效的 PDF 简历");
  const transfer=new DataTransfer();
  const pdf=new File([bytes],doc.filename,{type:"application/pdf"});
  transfer.items.add(pdf);
  file.files=transfer.files;
  for(const name of ["input","change"])file.dispatchEvent(new Event(name,{bubbles:true}));
  await sleep(1700);
  const button=submitButton();
  const valid=()=>button && button===submitButton() && file.files.length===1 && file.files[0]===pdf &&
     simpleForm() && form.checkValidity();
  if(!valid())return stop("上传后的表单内容有变化，请核对");
  const ready=await ask({cmd:"reserve"});
  if(!ready.ok || !valid())return stop("最终核对未通过，未点击提交");
  button.click();
  return receipt(card);
}

async function run() {
  const state=await ask({cmd:"hello"});
  if(!state.stage){if(state.stop)mark(state.stop); return;}
  await sleep(1400);
  if(blocked())return stop("需本人验证或登录，已停在当前页");
  if(state.stage==="sent")return receipt(state.card);
  mark("运行中 · 再点扩展图标停止");
  if(state.stage==="form")return applyForm(state.card);
  if(state.stage==="list"){
    for(let i=0;i<14&&!document.querySelector("#job-list-pv .jc-position");i++)await sleep(500);
    const list=document.querySelector("#job-list-pv");
    if(!list||!clean(document.body.innerText).includes("past 7 days"))return stop("未读到七天筛选或职位列表");
    return next(await ask({cmd:"list",html:publicMarkup(list)}));
  }
  if(state.stage==="detail"){
    const buttons=[...document.querySelectorAll("a.act-apply,a.btn--apply")].filter(shown);
    if(!buttons.length||buttons.some(b=>!/^(apply now|立即申請)$/.test(clean(b.innerText))))
      return next(await ask({cmd:"skip",reason:"未找到未申请的站内入口"}));
    if(buttons.some(b=>b.href!==buttons[0].href))return stop("多个申请入口地址不一致");
    const a=new URL(buttons[0].href);
    if(a.origin!=="https://www.ctgoodjobs.hk"||a.pathname.toLowerCase()!=="/ctjob/apply/jobapply.asp"||
        a.searchParams.getAll("m_jobid").join(",")!==state.card.id)
      return next(await ask({cmd:"skip",reason:"站外或跨岗申请"}));
    return next(await ask({cmd:"detail",html:description(),apply:a.href}));
  }
}
run().catch(()=>stop("本机连接或页面结构异常，未自动重试").catch(()=>{}));
