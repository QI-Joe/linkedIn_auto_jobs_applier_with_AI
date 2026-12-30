// 整个状态机只在内存运行，不读密钥，不打开标签，不使用网络。
const fs=require("node:fs");
const vm=require("node:vm");
const assert=require("node:assert/strict");
const path=require("node:path");
const {randomUUID}=require("node:crypto");
const src=fs.readFileSync(path.join(__dirname,"../src/frontend/ct_extension/worker.js"),"utf8");
const data={}, calls=[];
const event=()=>({addListener(){}});
const card={id:"12345",url:"https://jobs.ctgoodjobs.hk/job/12345/example",title:"AI Engineer",company:"Example"};
const apply="https://www.ctgoodjobs.hk/ctjob/apply/jobApply.asp?m_jobid=12345";
let active="";
const fake={
 chrome:{
  action:{onClicked:event(),setTitle(){},setBadgeText(){}},runtime:{onMessage:event()},
  storage:{session:{async get(){return structuredClone(data);},async set(obj){Object.assign(data,structuredClone(obj));},async remove(k){delete data[k];}}},
  tabs:{onRemoved:event(),async create(){return {id:17};},async update(id,s){active=s.url;}}
 },
 CT_KEY:"test",importScripts(){},crypto:{randomUUID},URL,
 async fetch(url,request){
   assert.equal(url,"http://127.0.0.1:8766/ct");
   const q=JSON.parse(request.body);
   calls.push(q.action);
   return {ok:true,async json(){return {ok:true,sent:q.action==="success"?1:0,target:1,cards:[card],apply_url:apply};}};
 }
};
vm.createContext(fake);
vm.runInContext(src,fake);
async function main() {
 const send=(url,cmd,extra={},id=17)=>fake.handle({cmd,...extra},{url,tab:{id},frameId:0});
 await fake.start();
 assert(active.endsWith("ai-engineer-jobs?post_date=3"));
 assert.equal((await send(active,"hello",{},18)).stage,undefined);
 assert.equal((await send("https://outside.invalid/","hello")).stage,undefined);
 assert.equal((await send(active,"hello")).stage,"list");
 assert.equal((await send(active,"list",{html:"<div/>"})).go,card.url);
 assert.equal((await send(card.url,"detail",{apply})).go,apply);
 assert.equal((await send(apply,"hello")).stage,"form");
 assert((await send(apply,"inspect",{controls:[]})).ok);
 assert((await send(apply,"resume")).ok);
 assert.equal((await send(apply+"0","reserve")).ok,undefined);
 assert((await send(apply,"reserve")).ok);
 assert.equal((await send(apply,"reserve")).ok,undefined);
 assert.equal((await send(apply,"hello")).stage,"sent");
 assert((await send(apply,"success",{receipt:"your application has been sent"})).stop);
 assert.equal(data.run,undefined);
 assert.equal(calls.filter(k=>k==="reserve").length,1);
 await fake.start();
 await fake.start();
 assert.equal(data.run,undefined);
 console.log("OK · CT worker scope, 7 days, pairing, reserve once, receipt, stop");
}
main().catch(e=>{console.error(e);process.exitCode=1;});
