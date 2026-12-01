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
  $("#location").textContent=state.project_path||"";
  $("#addTask").disabled=!project;
  const q=state.quota||{}, meter=$("#meter");
  const bounded=q.quota_status==="verified"&&q.remaining!=null;
  if(!bounded) meter.removeAttribute("value"); else meter.value=q.remaining;
  const windowState=q.windows?.map(w=>((w.minutes===10080?"每周":w.minutes+" 分钟")+" "+w.remaining+"%")).join(" · ");
  $("#quota").textContent=(bounded?windowState||("剩余 "+q.remaining+"%"):(q.quota_status==="stale"?"额度已过期":"额度待确认"))+
    " · 预留 "+(q.reserve_threshold??25)+"%"+(q.quota_source?" · "+q.quota_source:"");
  const progress=state.progress;
  $("#projectStatus").textContent=progress?
    "已验收 "+progress.completed+"/"+progress.total+" · 执行中 "+progress.running+"/"+state.limits[1]+
    " · 待处理 "+progress.attention+" · 资源锁 "+state.locks.length:"";
  const controls=$("#projectActions");
  controls.replaceChildren();
  if(state.schedule) {
    const paused=Boolean(state.schedule.paused), enabled=Boolean(state.schedule.automatic);
    controls.append(button(paused?"恢复项目派工":"暂停项目派工",
      ()=>mutate({action:paused?"resume-project":"pause-project"})));
    controls.append(button(enabled?"关闭自动派工":"开启自动派工",
      ()=>mutate({action:"schedule",enabled:!enabled})));
  }
  const lanes=[["待派工",["待派工","待返工"]],["进行中",["执行中","待答复","需处理","执行失败","已暂停","等待额度刷新","待队长决定"]],["待验收",["待验收"]],["已结束",["已完成","已取消"]]];
  $("#board").replaceChildren(...lanes.map(([name,states])=>{
    const tasks=state.tasks.filter(t=>states.includes(t.state)&&(!old||t.agent===old));
    const lane=el("section","","lane"), h=el("h3",name);
    h.append(el("span",String(tasks.length))); lane.append(h);
    tasks.forEach(t=>{
      const card=button("",()=>detail(t.id),"card"), tags=el("div","","flags");
      tags.append(el("span",t.agent,"tag"));
      if(t.state!=="待派工"&&t.state!=="已完成") tags.append(el("span",t.state,"tag warn"));
      card.append(el("small","#"+t.id),el("b",t.title),tags);
      lane.append(card);
    });
    if(!tasks.length) lane.append(el("p","暂无任务","quiet"));
    return lane;
  }));
  $("#empty").textContent=project?"":"从左侧新建项目，或接入已有项目文件夹。";
  paintContribution();
}
function contributionRows(s) {
  const m=s.metrics||{}, d=s.denominator||{}, c=s.categories||{}, u=s.token_usage||{}, b=s.billing||{};
  const denomIds=(d.frozen_product_task_ids||[]).join("、")||"UNKNOWN";
  const projectStats=d.source==="project_snapshot";
  const denomSource=projectStats?"当前项目统计（已纳入治理的 development 数值任务）":
    d.source==="p8_default"?"P8 默认冻结产品单元（审计独立）":"自定义冻结清单";
  const counted=(s.development_successes||[]).length;
  const types={test:0,docs:0,review:0};
  for(const item of [...(c.non_product_tasks||[]),...(c.excluded||[])]) {
    const kind=String(item.contribution_type||"").toLowerCase();
    if(kind==="test"||kind==="test_execution") types.test++;
    else if(kind==="docs"||kind==="documentation") types.docs++;
    else if(kind==="review") types.review++;
  }
  const failedValid=c.receipt_errors_but_valid||[];
  const failedValidOk=failedValid.filter(v=>v.other_evidence_valid===true).length;
  const modelUnknown=(c.unknown||[]).filter(v=>(v.fields||[]).some(f=>f==="observed_model"||f==="provider")).length;
  const audit=s.frozen_audit||{}, auditM=audit.metrics||{}, auditD=audit.denominator||{};
  return [
    ["分母来源",denomSource+" · "+(d.count??"UNKNOWN")+" 单元（"+denomIds+"）"],
    ["分子来源",(projectStats?"当前项目逐单元评估":"审计逐单元评估")+"：已验收 + 可信模型/Provider + 真实变更产物 + 工程逐项通过；每单元最多一次。当前计入 "+counted+" 单元。"],
    ["冻结审计对照","本轮审计独立统计（冻结 A1–D，不并入当前项目统计）："+(auditM.development_success_count??"UNKNOWN")+" / "+(auditD.count??"UNKNOWN")+" 单元；独立口径，不伪造。"],
    ["真实启动",(m.real_run_starts??"UNKNOWN")+" / "+(m.runs_seen??"UNKNOWN")+" 次（按 run_id 去重，排除 mock）"],
    ["开发交付",(m.development_success_count??"UNKNOWN")+" / "+(m.product_units_total??"UNKNOWN")+" 单元 · 通过率 "+(m.development_success_rate??"UNKNOWN")],
    ["测试/文档/审查","测试 "+types.test+" · 文档 "+types.docs+" · 审查 "+types.review+" 项（非开发贡献）"],
    ["接管",(c.takeovers||[]).length+" 项（单列，不计有效委派）"],
    ["未归因",(c.unknown||[]).length+" 项（字段缺失与来源未知均归此）"],
    ["回执失败但产物有效",failedValid.length+" 项（其中其他证据通过 "+failedValidOk+" 项）"],
    ["模型回退",(c.model_fallbacks||[]).length+" 项（不计入分子；UNKNOWN 不确认无回退）"],
    ["模型/Provider/费用来源","费用来源 "+(b.status||"UNKNOWN")+" · 模型/Provider 未知 "+modelUnknown+" 项（UNKNOWN 不记为成功）"],
    ["输入/缓存/输出",(u.input_tokens??0)+" / "+(u.cache_tokens??0)+" / "+(u.output_tokens??0)+"（未知用量运行 "+(u.unknown_usage_runs??0)+"；不折算 Plus）"]
  ];
}
function paintContribution() {
  const host=$("#contributionBoard");
  if(!host) return;
  host.replaceChildren();
  const s=state.contribution_summary;
  if(!s||!s.metrics||!s.denominator) {
    host.append(el("h2","贡献统计（只读）"),el("p","UNKNOWN：尚无可信贡献数据；保留旧界面，不折算额度。","quiet"));
    return;
  }
  host.append(el("h2","贡献统计（只读）"+(s.denominator.source==="project_snapshot"?" · 当前项目统计":"")));
  for(const [label,value] of contributionRows(s)) {
    const row=el("div","","contrib-row");
    row.append(el("b",label),el("span",value));
    host.append(row);
  }
  // D2c：按实际 Agent 展示聚合值；全部用 textContent 写入，避免 XSS。
  const agentBlock=el("details"); agentBlock.append(el("summary","按实际 Agent 聚合"));
  const am=s.agent_metrics;
  const dims=[["real_starts","真实启动"],["development_deliveries","开发交付"],
    ["non_product","非产品"],["takeovers","接管"],["unknown","无证据"]];
  if(!am||!am.agents||!Object.keys(am.agents).length) {
    agentBlock.append(el("p","UNKNOWN：尚无可用的按 Agent 聚合证据。","quiet"));
  } else {
    // 所有执行者名称与计数都经 el()/textContent 写入，不拼接 HTML。
    for(const [name,bucket] of Object.entries(am.agents)) {
      const counts=dims.map(([key,label])=>label+" "+(bucket[key]??0)).join(" · ");
      agentBlock.append(el("div","Agent "+name+" · "+counts,"entry"));
    }
    const totals=am.totals||{};
    agentBlock.append(el("div","合计 · "+dims.map(([key,label])=>label+" "+(totals[key]??0)).join(" · "),"entry"));
  }
  host.append(agentBlock);
  const detail=el("details"); detail.append(el("summary","分子明细（开发交付）"));
  const list=s.development_successes||[];
  if(!list.length) detail.append(el("p","UNKNOWN：暂无满足本轮可信验收与系统来源门的开发单元。","quiet"));
  for(const unit of list) {
    const text="单元 "+unit.task_id+" · 模型 "+(unit.observed_model||"UNKNOWN")+" / Provider "+(unit.provider||"UNKNOWN")+
      " · 贡献运行 "+((unit.contributing_runs||[]).join("、")||"UNKNOWN")+
      " · 贡献者 "+((unit.contributors||[]).map(v=>(v.role||"UNKNOWN")+
        (v.agent?"("+v.agent+")":"")+"@"+(v.source||"UNKNOWN")).join("、")||"UNKNOWN");
    detail.append(el("div",text,"entry"));
  }
  host.append(detail);
  const cats=el("details"); cats.append(el("summary","分类明细（未归因与排除）"));
  for(const item of (s.categories?.unknown||[])) {
    cats.append(el("div","任务 "+(item.task_id??"UNKNOWN")+" · 运行 "+(item.run_id??"UNKNOWN")+" · "+item.reason+
      ((item.fields||[]).length?" · 缺字段 "+item.fields.join("、"):""),"entry"));
  }
  for(const item of (s.categories?.excluded||[])) {
    cats.append(el("div","任务 "+(item.task_id??"UNKNOWN")+" · 运行 "+(item.run_id??"UNKNOWN")+" · "+item.reason,"entry"));
  }
  host.append(cats);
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
  if(kind==="task") f.elements.agent.append(...state.agents.map(a=>new Option(a.name,a.name)),
    new Option("自动路由","auto"));
  f.onsubmit=e=>{
    e.preventDefault();
    const data=Object.fromEntries(new FormData(f));
    if(kind==="project") data.adopt=f.elements.adopt.checked;
    else {
      data.important=f.elements.important.checked;
      data.captain=f.elements.captain.checked;
      data.command=typeof data.command==="string"?data.command:"";
      data.isolated=f.elements.isolated.checked;
      for(const key of ["timeout","priority","max_tokens"]) data[key]=Number(data[key]);
      for(const key of ["inputs","outputs","read_scope","write_scope"]) data[key]=(data[key]||"").split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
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
  if(state.states.assignable.includes(t.state)){
    const edit=el("details"), select=el("select"), model=el("input");
    edit.append(el("summary","调整执行者和模型"));
    select.setAttribute("aria-label","执行者"); model.setAttribute("aria-label","模型");
    select.append(...state.agents.map(a=>new Option(a.name,a.name)),new Option("自动路由","auto"));
    select.value=t.agent; model.value=t.model; model.placeholder="应用默认模型";
    edit.append(select,model,button("保存派工设置",()=>mutate({action:"assign",id,agent:select.value,model:model.value},()=>detail(id))));
    panel.append(edit);
  }
  if(t.deps.length) panel.append(el("p","依赖任务 "+t.deps.map(n=>"#"+n).join("、")));
  for(const blocker of [t.dependency_blocker,t.resource_blocker]) {
    if(blocker) panel.append(el("p",blocker,"error"));
  }
  if(t.route_decision?.reasons) panel.append(el("p",t.route_decision.reasons.join(" · "),"meta"));
  if(state.states.assignable.includes(t.state)) {
    const budget=el("input");
    budget.type="number"; budget.min="0"; budget.value=String(t.max_tokens);
    budget.setAttribute("aria-label","Token 预算");
    panel.append(budget,button("保存 Token 预算",
      ()=>mutate({action:"budget",id,max_tokens:Number(budget.value)},()=>detail(id))));
  }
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
  if(t.runs.length) {
    const runs=el("details");
    runs.append(el("summary","执行历史（"+t.runs.length+"）"));
    for(const run of t.runs) {
      const changes=Object.entries(run.evidence.changes||{}).map(([path, kind])=>path+" · "+kind);
      runs.append(el("div",["#"+run.attempt+" · "+run.status+" · "+run.agent,
        run.id,run.started+" UTC"+(run.ended?" → "+run.ended+" UTC":""),
        ...changes,...(run.evidence.errors||[]),
        ...(run.evidence.engineering||[]).map(v=>v.argv.join(" ")+" · "+v.exit_code+" · "+v.elapsed_seconds+" 秒"),
        run.evidence.failure_reason||""].filter(Boolean).join("\n"),"entry"));
    }
    panel.append(runs);
  }
  const historyBlock=el("details"); historyBlock.append(el("summary","交接记录（"+t.notes.length+"）"));
  for(const n of t.notes) historyBlock.append(el("div",n.kind+" · "+n.created+" UTC\n"+n.body,"entry"));
  panel.append(historyBlock);
  const words=el("textarea"); words.rows=2; words.placeholder="留言、答复或验收依据"; words.setAttribute("aria-label","任务留言");
  const row=el("div","","row");
  function action(label,act,primary=false) {
    const b=button(label,()=>mutate({action:act,id,text:words.value},()=>detail(id)),primary?"primary":"");
    row.append(b);return b;
  }
  if(state.states.dispatchable.includes(t.state)) {
    const a=state.agents.find(item=>item.name===t.agent);
    const ready=t.auto_route||a?.ready;
    const b=action(ready?"启动后台执行":"该应用暂不支持后台派工","dispatch",true);
    b.disabled=!ready||Boolean(state.schedule?.paused||t.dependency_blocker||t.resource_blocker);
    if(!t.public_approved&&t.mode==="write") action("批准公共文件写入","approve");
  }
  if(state.states.holdable.includes(t.state)&&t.state!=="已暂停") action("暂停派工","hold");
  if(t.state==="待答复") action("答复并转回待派工","answer",true);
  if(t.state==="待验收") action("验收通过","review",true);
  if(state.states.reworkable.includes(t.state)&&t.state!=="待返工") action("要求返工","rework");
  if(t.state!=="已取消"&&state.states.cancellable.includes(t.state)) action("取消任务","cancel");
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
