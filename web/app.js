"use strict";
const $ = (selector, root=document) => root.querySelector(selector);
const modal = $("#modal");
let state = {projects:[], agents:[], tasks:[]};
let project = new URLSearchParams(location.search).get("project") || "";
let selectedTask = null;
let revision = 0;
let busy = false;
let timer;

function el(tag, text="", className="") {
  const n=document.createElement(tag);
  n.textContent=text;
  if(className) n.className=className;
  return n;
}
function button(text, click, className="") {
  const b=el("button",text,className);
  b.type="button"; b.onclick=click;
  return b;
}
function toast(text) {
  $("#notice").textContent=text;
  clearTimeout(timer);
  timer=setTimeout(()=>$("#notice").textContent="",4500);
}
function problem(error) {
  if(modal.open) {
    let msg=$(".error",modal);
    if(!msg){msg=el("p","","error"); msg.setAttribute("role","alert"); $("#dialogBody").prepend(msg);}
    msg.textContent=error.message;
  } else toast(error.message);
}
async function refresh() {
  const ticket=++revision;
  const res=await fetch("/api/board?"+new URLSearchParams({project}));
  const data=await res.json();
  if(ticket!==revision) return;
  if(!res.ok) throw Error(data.error);
  state=data; project=data.project;
  const url=new URL(location.href);
  if(project) url.searchParams.set("project",project);
  history.replaceState(null,"",url);
  paint();
}
function paint() {
  $("#projects").replaceChildren(...state.projects.map(name=>button(name,()=>{
    project=name; refresh().catch(problem);
  },"project"+(name===project?" current":""))));
  $("#agents").replaceChildren(...state.agents.map(a=>{
    const row=el("div","","member"); row.append(el("i","","dot"+(a.ready?"":" off")),el("b",a.name),el("small",a.detail));
    return row;
  }));
  const filter=$("#filter"), old=filter.value;
  filter.replaceChildren(new Option("全部成员",""),...state.agents.map(a=>new Option(a.name,a.name)));
  filter.value=old;
  $("#crumb").textContent=project||"全部项目";
  $("#projectTitle").textContent=project||"项目看板";
  $("#location").textContent=project?"C:\\Workspace\\"+project:"";
  $("#addTask").disabled=!project;
  const q=state.quota||{}, meter=$("#meter");
  if(q.remaining==null) meter.removeAttribute("value"); else meter.value=q.remaining;
  $("#quota").textContent=q.remaining==null?"额度待确认":("剩余 "+q.remaining+"% · 预留 25%"+(q.reset?" · "+new Date(q.reset*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"})+" 刷新":""));
  const lanes=[["待派工",["待派工"]],["进行中",["执行中","待答复","需处理","等待额度刷新","待队长决定"]],["待验收",["待验收"]],["已完成",["已完成"]]];
  $("#board").replaceChildren(...lanes.map(([name,states])=>{
    const tasks=state.tasks.filter(t=>states.includes(t.state)&&(!old||t.agent===old));
    const lane=el("section","","lane"), h=el("h3",name);
    h.append(el("span",String(tasks.length))); lane.append(h);
    tasks.forEach(t=>{
      const card=button("",()=>detail(t.id),"card"), tags=el("div","","flags");
      tags.append(el("span",t.agent,"tag"));
      if(["待答复","需处理","等待额度刷新","待队长决定"].includes(t.state)) tags.append(el("span",t.state,"tag warn"));
      card.append(el("small","#"+t.id),el("b",t.title),tags);
      lane.append(card);
    });
    if(!tasks.length) lane.append(el("p","暂无任务","quiet"));
    return lane;
  }));
  $("#empty").textContent=project?"":"从左侧新建项目，或接入已有项目文件夹。";
}
function dialog(title,body) {
  $("#dialogTitle").textContent=title;
  $("#dialogBody").replaceChildren(body);
  if(!modal.open) modal.showModal();
}
async function mutate(data, after) {
  if(busy) return;
  busy=true;
  try {
    const res=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json","X-TeamDesk":"1"},
      body:JSON.stringify({project,...data})});
    const result=await res.json();
    if(!res.ok) throw Error(result.error);
    if(data.action==="project") project=result.project;
    await refresh();
    if(after) after(result); else modal.close();
    toast(data.action==="dispatch"?(state.tasks.find(t=>t.id===data.id)?.state||"已派工"):"已保存");
  } catch(err) {problem(err);} finally {busy=false;}
}
function openForm(kind) {
  selectedTask=null;
  const f=$("#"+kind+"Form").content.firstElementChild.cloneNode(true);
  if(kind==="task") f.elements.agent.append(...state.agents.map(a=>new Option(a.name,a.name)));
  f.onsubmit=e=>{
    e.preventDefault();
    const data=Object.fromEntries(new FormData(f));
    if(kind==="project") data.adopt=f.elements.adopt.checked;
    else {
      data.important=f.elements.important.checked;
      data.captain=f.elements.captain.checked;
      data.command=typeof data.command==="string"?data.command:"";
      for(const key of ["inputs","outputs"]) data[key]=(data[key]||"").split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
      data.deps=(data.deps||"").trim()?(data.deps||"").trim().split(/[,，\s]+/).map(Number):[];
    }
    mutate({action:kind,...data});
  };
  dialog(kind==="task"?"新建任务":"项目空间",f);
}
function detail(id) {
  selectedTask=id;
  const t=state.tasks.find(item=>item.id===id);
  if(!t) return;
  const panel=el("div","","detail");
  panel.append(el("div",t.state+"  ·  "+t.agent+"  ·  "+(t.model||"应用默认模型"),"meta"),el("p",t.brief));
  panel.append(el("small",(t.mode==="read"?"只读分析":"项目写入")+"  ·  已派工 "+t.attempts+" 次","meta"));
  if(t.important||t.captain) panel.append(el("p",[t.important?"重要任务 · 模型已锁定":"",t.captain?"队长任务":""].filter(Boolean).join(" · ")));
  if(t.state==="等待额度刷新"&&t.retry_at) panel.append(el("p","最早复查时间　"+new Date(t.retry_at*1000).toLocaleString("zh-CN")));
  if(["待派工","需处理","待队长决定","等待额度刷新"].includes(t.state)){
    const edit=el("details"), select=el("select"), model=el("input");
    edit.append(el("summary","调整执行者和模型"));
    select.setAttribute("aria-label","执行者"); model.setAttribute("aria-label","模型");
    select.append(...state.agents.map(a=>new Option(a.name,a.name)));
    select.value=t.agent; model.value=t.model; model.placeholder="应用默认模型";
    edit.append(select,model,button("保存派工设置",()=>mutate({action:"assign",id,agent:select.value,model:model.value},()=>detail(id))));
    panel.append(edit);
  }
  if(t.deps.length) panel.append(el("p","依赖任务 "+t.deps.map(n=>"#"+n).join("、")));
  for(const [label,files] of [["输入文件",t.inputs],["交付文件",t.outputs]]) {
    if(!files.length) continue;
    const section=el("div","","files"); section.append(el("h3",label));
    files.forEach(path=>{
      const link=el("a",path);
      link.href="/api/file?"+new URLSearchParams({project,id,path});
      link.download=path.split("/").pop();
      section.append(link);
    }); panel.append(section);
  }
  if(t.command) panel.append(el("p","已审查命令　"+t.command));
  if(t.summary) panel.append(el("h3","最近回执"),el("p",t.summary));
  const historyBlock=el("details"); historyBlock.append(el("summary","交接记录（"+t.notes.length+"）"));
  for(const n of t.notes) historyBlock.append(el("div",n.kind+" · "+n.created+" UTC\n"+n.body,"entry"));
  panel.append(historyBlock);
  const words=el("textarea"); words.rows=2; words.placeholder="留言、答复或验收依据"; words.setAttribute("aria-label","任务留言");
  const row=el("div","","row");
  function action(label,act,primary=false) {
    const b=button(label,()=>mutate({action:act,id,text:words.value},()=>detail(id)),primary?"primary":"");
    row.append(b);return b;
  }
  if(["待派工","需处理","待队长决定","等待额度刷新"].includes(t.state)) {
    const a=state.agents.find(item=>item.name===t.agent);
    const b=action(a.ready?"启动后台执行":"该应用暂不支持后台派工","dispatch",true);
    b.disabled=!a.ready;
  }
  if(["待队长决定","等待额度刷新"].includes(t.state)) action("暂停自动续跑","hold");
  if(t.state==="待答复") action("答复并转回待派工","answer",true);
  if(t.state==="待验收") action("验收通过","review",true);
  if(["待验收","已完成","需处理"].includes(t.state)) action("要求返工","rework");
  action("留言","note"); panel.append(words,row);
  dialog("#"+id+"　"+t.title,panel);
}
$("#addProject").onclick=()=>openForm("project");
$("#addTask").onclick=()=>openForm("task");
$("#close").onclick=()=>modal.close();
modal.addEventListener("close",()=>{selectedTask=null; refresh().catch(problem);});
$("#filter").onchange=paint;
refresh().catch(problem);
setInterval(async()=>{
  if(document.hidden||busy) return;
  try {
    const before=state.tasks.find(t=>t.id===selectedTask);
    await refresh();
    const after=state.tasks.find(t=>t.id===selectedTask);
    if(modal.open&&before&&after&&before.state!==after.state){
      const draft=$("textarea",modal)?.value||"";
      detail(selectedTask); const input=$("textarea",modal); if(input) input.value=draft;
    }
  } catch(err){if(!modal.open) toast(err.message);}
},5000);
