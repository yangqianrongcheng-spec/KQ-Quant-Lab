const $=id=>document.getElementById(id), form=$("form"), field=k=>form.elements.namedItem(k)
const sources={synthetic:"合成行情演示",user:"用户日线"}
const statusText={done:"已结束",failed:"失败",running:"运行中",cancelled:"已中止"}
const tips={research:"允许调整参数。只作探索，不计入正式验收。",audit:"检查全文件、覆盖表和 Qlib 回读。不会训练或预测。",benchmark:"在区间末 10 个信号日，每档测试 3 个种子。",prepare:"按日保存模型打分。中断后相同配置可复用已完成日期。",freeze:"单次冻结，锁定当前配置、数据和引擎版本。请核对所有预算。",gate:"使用已冻结配置，按 1 日和 5 日检查排序，仅执行一次。",evaluate:"只对通过第 0 关的期限运行。A 未胜出则跳过 B。只执行一次。",emotion:"忽略选股条件和仓位比例，只比较等权组合与情绪开关。",shadow:"按冻结参数记录今天的信号并复核历史影子账本。填写下一交易日。"}
let current="",timer,busy=false,hasFile=false,activeStop="",stopping=false
let runs=[], chartRun="", chartFile="", batchBusy=false, candidates=[]
form.addEventListener("invalid",event=>{
 for(let node=event.target.parentElement;node&&node!==form;node=node.parentElement){
  if(node.tagName==="DETAILS")node.open=true
 }
},true)

function validateForm(){
 for(const control of Array.from(form.elements)){
  if(!control.willValidate||control.validity.valid)continue
  for(let node=control.parentElement;node&&node!==form;node=node.parentElement){
   if(node.tagName==="DETAILS")node.open=true
  }
  if(form.reportValidity()===false){
   control.scrollIntoView({block:"center"})
   control.focus()
   fail(Error((control.labels?.[0]?.textContent||control.getAttribute("aria-label")||"参数").trim()+"： "+control.validationMessage))
   return false
  }
 }
 return true
}

function fundingHint(){
 const value=k=>Number(field(k).value)
 const capital=value("capital"),pool=value("pool"),count=value("count"),cap=value("cap"),exposure=value("exposure")
 const summary=$("fund-summary"),warning=$("fund-warning")
 if(![capital,pool,count,cap].every(n=>Number.isFinite(n)&&n>0)){summary.textContent="请先填写有效的资金、股票池和持仓名额。";warning.hidden=true;return}
 const money=n=>n.toLocaleString("zh-CN",{maximumFractionDigits:0})
 const a=capital*Math.min(1/count,cap/100), b=a*exposure/100, base=capital/pool
 const commission=value("commission"), minimum=value("minimum"), slip=value("slip"), tax=value("tax")
 const roundtrip=2*commission+2*slip+tax
 const minAdjusted=amount=>amount>0?((2*Math.max(minimum,amount*commission/10000)/amount)*10000+2*slip+tax):null
 const fee=minAdjusted(b)
 summary.textContent="单票估算：A "+money(a)+" 元，B "+money(b)+" 元。买卖各一次的名义费率 "+roundtrip+
 " 基点（万分之 "+roundtrip+"）"+(fee===null?"。":"；计最低佣金后，B 单票约 "+fee.toFixed(1)+" 基点。")
 warning.hidden=base>=2000
 if(!warning.hidden)warning.textContent="资金 ÷ 股票池仅 "+money(base)+" 元/只，低于 2,000 元。实际下单按持仓名额和单票上限，成交还受整手和价格限制。"
}

const marketOps={">=":"≥","<=":"≤",">":">","<":"<"}
const marketValue=(value,metric)=>value+(metric.unit==="原始单位"?"":metric.unit)
function marketHint(){
 const key=field("switch").value, metric=sentiment[key], threshold=field("threshold"), op=field("switch_op")
 threshold.disabled=op.disabled=key==="off"
 $("market-threshold-label").textContent=key==="off"?"关闭阈值":metric.label+"阈值（"+metric.unit+"）"
 const output=$("market-switch-hint")
 if(key==="off"){output.textContent="未启用市场情绪开关，阈值不参与计算。";return}
 const trigger=threshold.value===""?"请填写关闭阈值。":"当 "+metric.label+" "+marketOps[op.value]+" "+marketValue(threshold.value,metric)+" 时，B 线在调仓时将目标设为现金，实际成交遵循撮合规则。"
 output.textContent=trigger+" "+metric.detail+" 指标缺失时暂停更新 B 线调仓目标。"
}
field("switch").onchange=()=>{
 const metric=sentiment[field("switch").value]
 if(metric.op){field("switch_op").value=metric.op;field("threshold").value=metric.example}
 marketHint()
}

function hint(){
 const s=field("source").value,m=field("mode").value
 document.querySelectorAll(".user").forEach(x=>x.hidden=s!=="user")
 $("confirm").style.display=m==="freeze"?"block":"none"
 field("score_mode").querySelector('[value=open_open]').disabled=m!=="research"
 $("hint").textContent=(s==="synthetic"?"人工生成行情，模型真实推理。全区间耗时较长。":(hasFile?"已发现":"尚未发现")+" data/inbox/bars.csv。")+" "+(tips[m]||"")
 if(m==="historical_gate")
  $("hint").textContent="使用显式标注可用时点假设的用户日线。终极留出独立保留。"
 if(field("score_mode").value==="open_open")
  $("hint").textContent+=" 只做 1 日探索；使用次日和再下一交易日的预测开盘价，原版打分同步对照。"
 if(m==="research")
  $("hint").textContent+=" 探索回测同时比较 B 线与仅规则组合。仅规则按 20 日均成交额排序。"
 if(["research","gate"].includes(m)&&Number(field("pool").value)<100)
  $("hint").textContent+=" 第 0 关每个有效日至少需要 100 只股票，当前股票池上限不足。"
 if(m==="benchmark"){
  const requested=Number(field("samples").value)
  const tiers=new Set([1,4,8])
  if(Number.isInteger(requested)&&requested>=1&&requested<=32)tiers.add(requested)
  $("hint").textContent+=" 路径档位："+[...tiers].sort((a,b)=>a-b).join("、")+"。"
 }
}
function addRule(r={field:"score",op:">=",value:0}){
 let row=document.createElement("div");row.className="rule"
 const indicator=document.createElement("select");indicator.setAttribute("aria-label","指标")
 for(const [name,items] of Object.entries(featureGroups)){
  const group=document.createElement("optgroup")
  group.label=name
  for(const [key,label] of Object.entries(items))group.append(new Option(label,key,false,key===r.field))
  indicator.append(group)
 }
 const operator=document.createElement("select");operator.setAttribute("aria-label","比较方式")
 for(const [key,label] of Object.entries({">=":"≥","<=":"≤",">":">","<":"<"}))
  operator.add(new Option(label,key,false,key===r.op))
 row.append(indicator,operator)
 let val=document.createElement("input");val.type="number";val.step="any";val.required=true;val.value=r.value;val.setAttribute("aria-label","条件值")
 let del=document.createElement("button");del.type="button";del.textContent="×";del.title="删除条件";del.setAttribute("aria-label","删除条件");del.onclick=()=>{row.remove();refreshRuleEmpty()}
 row.append(val,del);$("rules").append(row);refreshRuleEmpty()
}
function refreshRuleEmpty(){$("empty-rules").hidden=$("rules").childElementCount>0}
function selectExperiment(active){
 $("experiment-template").value=active?"ma-wick":""
 const panel=$("experiment-parameters")
 panel.hidden=!active
 panel.disabled=!active
 if(active)$("patterns").open=true
}
$("experiment-template").onchange=()=>{
 const active=$("experiment-template").value==="ma-wick"
 if(active)setPattern({...defaults.pattern,entry:true,exit:true})
 selectExperiment(active)
 showCandidates("",[])
 $("pattern-trials").replaceChildren()
}
function setPattern(pattern){
 for(const [k,v] of Object.entries({...defaults.pattern,...pattern})){
  const input=field("pattern_"+k)
  if(input.type==="checkbox")input.checked=v
  else input.value=v
 }
}
function getPattern(){
 if($("experiment-parameters").disabled)return {...defaults.pattern}
 return Object.fromEntries(Object.keys(defaults.pattern).map(k=>{
  const input=field("pattern_"+k)
  return [k,input.type==="checkbox"?input.checked:Number(input.value)]
 }))
}
function restore(config){
 for(const [key,v] of Object.entries({...defaults,...config})){
   if(key!=="pattern"&&field(key)&&key!=="confirmed")field(key).value=v
 }
 setPattern(config.pattern)
 selectExperiment(Boolean(config.pattern?.entry||config.pattern?.exit))
 showCandidates("",[])
 field("confirmed").checked=false
 $("rules").replaceChildren();(config.rules||[]).forEach(addRule);refreshRuleEmpty();hint();fundingHint();marketHint();setBusy(busy)
}
function params(){
 let x=Object.fromEntries(new FormData(form));x.confirmed=field("confirmed").checked
 x.switch_op=field("switch_op").value
 x.threshold=field("threshold").value||defaults.threshold
 x.rules=[...$("rules").children].map(({children:c})=>({field:c[0].value,op:c[1].value,value:Number(c[2].value)}))
 x.pattern=getPattern()
 for(const k of Object.keys(x.pattern))delete x["pattern_"+k]
 return x
}
$("add").onclick=()=>{if($("rules").childElementCount<20){addRule({field:"close",op:">=",value:""});$("rules").lastElementChild.firstElementChild.focus()}}
field("source").onchange=()=>{
 const s=field("source").value
 field("start").value=s==="synthetic"?researchPreset.start:""
 field("end").value=s==="synthetic"?researchPreset.end:"";hint();fundingHint()
}
field("mode").onchange=()=>{
 if(field("mode").value!=="research")field("score_mode").value="close"
 if(field("mode").value==="historical_gate"){
  if(field("source").value!=="user"){
   field("source").value="user";field("start").value="";field("end").value=""
  }
 }
 hint();setBusy(busy)
}
field("score_mode").onchange=hint
field("samples").oninput=hint
field("pool").oninput=hint
field("dataset").onchange=hint
async function api(url,data){
 const res=await fetch(url,data?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)}:{cache:"no-store"})
 if(!res.headers.get("Content-Type")?.includes("json"))throw Error("服务异常，请检查启动窗口")
 const value=await res.json();if(!res.ok)throw Error(value.error||"请求失败");return value
}
$("folder").onclick=()=>api("/api/folder",{}).then(x=>{if(!x.ok)$("error").textContent="请手动打开数据目录 "+x.path}).catch(fail)
function fail(e){$("error").textContent=e.message}
function setBusy(x){
 busy=x
 $("run").disabled=x||batchBusy
 $("run").textContent=x?"任务运行中…":"运行"+modes[field("mode").value]+"　→"
}
form.addEventListener("input",fundingHint)
field("switch_op").addEventListener("change",marketHint)
field("threshold").addEventListener("input",marketHint)
form.onsubmit=e=>{e.preventDefault();$("run").click()}
$("run").onclick=async ()=>{
 if(!validateForm())return
 $("error").textContent=""
 const p=params()
 if(["freeze","gate","evaluate"].includes(p.mode)&&!confirm(tips[p.mode]+"\n确认执行？"))return
 setBusy(true)
 try{const x=await api("/api/run",p);await show(x.id)}catch(e){setBusy(false);fail(e)}
}
function patternText(p){
 return [
  p.entry ? `均线 ≤ ${p.spread}% × ${p.days} 日` : "均线买入关闭",
  p.exit ? `量 ≥ ${p.volume} 倍、涨幅 ${p.change_min}% 至 ${p.change_max}%、上影 ≥ ${p.wick}%` : "形态卖出关闭"
 ].join("；")
}
function showCandidates(reply, rows){
 candidates=rows
 $("pattern-answer").textContent=reply
 const summary=document.createElement("ol")
 for(const p of candidates){
  const item=document.createElement("li");item.textContent=patternText(p);summary.append(item)
 }
 $("pattern-answer").append(summary)
 $("pattern-load").hidden=$("pattern-batch").hidden=!candidates.length
}
$("pattern-local").onclick=()=>{
 if(!validateForm())return
 const p=getPattern()
 if(!p.entry&&!p.exit){showCandidates("请先启用至少一个形态条件。",[]);return}
 const key=p.entry?"spread":"volume", min=p.entry?0.01:1, max=p.entry?30:20
 const values=[...new Set([.75,1,1.25].map(f=>Math.max(min,Math.min(max,Math.round(p[key]*f*100)/100))))]
 showCandidates("本地候选只变化"+(p.entry?"均线间距":"放量倍数")+"，使用当前值及其上下 25%。",
                values.map(value=>({...p,[key]:value})))
}
$("pattern-load").onclick=()=>{
 setPattern(candidates[0]);$("patterns").open=true
}
$("pattern-batch").onclick=async ()=>{
 if(batchBusy||busy||!validateForm())return
 const base=params(), trials=[...candidates]
 const results=$("pattern-trials")
 if(base.mode!=="research"||!base.start||!base.end){
  results.textContent="请先选择探索回测并填写明确的起止日期。";return
 }
 batchBusy=true;setBusy(busy);$("pattern-batch").disabled=true
 const display=document.createElement("ol")
 results.replaceChildren(display)
 let last
 try{
  for(const pattern of trials){
   const item=document.createElement("li");display.append(item)
   const id=(await api("/api/run",{...base,pattern})).id
   last=id
   let run
   do{
    run=await api("/api/run/"+id)
    item.textContent=id+" · "+patternText(pattern)+" · "+run.message
    if(run.state==="running")await new Promise(resolve=>setTimeout(resolve,1800))
   }while(run.state==="running")
   if(run.state!=="done")continue
   const {metrics,pair}=run.result.tracks["1"]
   item.textContent=id+" · "+patternText(pattern)+" · B线扣费 "+pct(metrics.B.net)
       +" · 回撤 "+pct(metrics.B.drawdown)+" · B减A "+pp(pair.net_delta)+" · 目标差异 "+pair.different+" 日"
   // The worker writes its final status shortly before its process exits.
   await new Promise(resolve=>setTimeout(resolve,1200))
  }
 }catch(e){const message=document.createElement("p");message.textContent=e.message;results.append(message)}
 finally{
  batchBusy=false;$("pattern-batch").disabled=false;setBusy(busy)
  if(last)await show(last)
 }
}
async function list(init=false){
 const info=await api("/api/list");runs=info.items;hasFile=info.file;hint()
 $("history").replaceChildren()
 for(const item of info.items){
  let el=document.createElement("button");el.className="item"
  const heading=document.createElement("strong")
  heading.textContent=item.id+" · "+sources[item.source]+" · "+modes[item.mode]
  const state=document.createElement("span");state.textContent=statusText[item.state]
  const meta=document.createElement("small")
  meta.textContent=[item.start&&item.end?item.start+" 至 "+item.end:"",item.capital==null?"":Number(item.capital).toLocaleString("zh-CN")+" 元"].filter(Boolean).join(" · ")
  const hypothesis=document.createElement("small")
  hypothesis.textContent=item.hypothesis
  const outcomes=document.createElement("small")
  outcomes.textContent=Object.entries(item.b||{}).map(([h,b])=>h+" 日 B "+pct(b.net)+" · 回撤 "+pct(b.drawdown)).join(" ｜ ")
  el.append(state,heading,meta,hypothesis,outcomes)
  el.onclick=()=>show(item.id);$("history").append(el)
 }
 const running=info.items.find(x=>x.can_stop)
 updateStop(running?.id||"",Boolean(running?.stopping))
 setBusy(info.items.some(x=>x.state==="running"))
 if(init&&info.items.length)show((info.items.find(x=>x.state==="running")||info.items[0]).id)
 else if(init)$("status").textContent="选择左侧参数，运行后在这里查看双轨结果。"
}
$("refresh").onclick=()=>list(true).catch(fail)
$("latest-benchmark").onclick=async ()=>{
 try{
  await list()
  const item=runs.find(run=>run.mode==="benchmark"&&run.state==="done")
  if(!item){
   fail(Error("暂无已完成的采样测时。请先选择「采样测时」运行。"))
   return
  }
  await show(item.id)
  document.querySelector(".results").scrollIntoView({block:"start"})
 }catch(e){fail(e)}
}
const num=(x,d=2)=>x==null?"—":Number(x).toFixed(d),pct=x=>x==null?"—":num(x*100)+"%",pp=x=>x==null?"—":num(x*100)+" 个百分点"
function table(head,rows){return '<div class="scroll"><table><tr>'+head.map(v=>"<th>"+v+"</th>").join("")+"</tr>"+rows.map(row=>"<tr>"+row.map(v=>"<td>"+v+"</td>").join("")+"</tr>").join("")+"</table></div>"}
function escapeHtml(value){return String(value).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;")}
function report(r){
 let html='<p class="warn">'+sources[r.source]+'　·　'+modes[r.mode]+'　·　'+r.start+' — '+r.end+'</p>'
 if(r.note)html+='<p>'+r.note+'</p>'
 if(r.audit){
  const x=r.audit
  const time=x.time_assumed?"可用时点采用假设，仅可用于历史排序验收。":x.time_verified?"已检查填写的时间字段，来源仍需提供证据。":"缺少可用时间，不能冻结。"
  html+=table(["记录","股票","交易日","池≥100 日","代码断档"],[[x.rows,x.stocks,x.sessions,x.usable,x.gaps]])+"<p>Qlib 回读一致。"+time+" 需自行核对官方交易日历、历史成分和限价。</p>"
 }
 if(r.benchmark?.length){
  const largest=r.benchmark.reduce((left,right)=>left.samples>right.samples?left:right)
  html+='<h3>采样稳定性 · '+largest.samples+' 条路径</h3><div class="tiles"><div>排名相关中位数<b>'+num(largest.corr,3)+'</b></div><div>前 K 名重合率中位数<b>'+pct(largest.overlap)+'</b></div></div>'
  html+=table(["路径","中位秒","P90 秒","排名相关","重合率","估算小时","稳定"],r.benchmark.map(x=>[x.samples,num(x.median),num(x.p90),num(x.corr,3),pct(x.overlap),num(x.hours),x.stable?"达标":"未达标"]))+"<p>只判定排名和重合率，耗时预算另核对。详见 benchmark.csv。</p>"
 }
 if(r.gate){
  html+='<h3>'+ (r.ranking_reference?"开盘到开盘排序诊断（研究期）":r.mode==="research"?"原版排序诊断（研究期）":"第 0 关 · 排序检验") +'</h3>'+
   '<p>采样稳定性衡量换种子后的排名一致性。这里检验模型排名与随后实际收益的关系。</p>'+
   table(["期限","有效日","RankIC","最高组 − 最低组","结论"],Object.entries(r.gate).map(([h,x])=>[h+" 日",x.days,num(x.ic,4),pct(x.spread),x.display_status||x.status]))
  for(const [h,x] of Object.entries(r.gate))if(x.diagnostics?.length){
   html+='<details class="gate-detail" '+(x.status==="通过"?"":"open")+'><summary>'+h+' 日 · '+(x.display_status||x.status)+'的判定依据</summary><ul>'+
    x.diagnostics.map(line=>"<li>"+escapeHtml(line)+"</li>").join("")+'</ul>'+
    '<div class="links">'+link("gate_"+h+"d.csv","逐日样本与十组收益 ↓")+'</div></details>'
  }
  html+='<div class="strategy-actions"><button type="button" id="copy-rank">复制排序诊断摘要</button><span id="rank-copy-status" role="status"></span></div>'
  html+=r.mode==="research"?'<p>这项统计使用 A、B 共用的原始预测。修改 B 的过滤、卖出或仓位时，此结论可以保持相同。</p>':""
 }
 if(r.ranking_reference){
  const baseline=r.ranking_reference, experiment=r.gate["1"], pair=r.ranking_comparison
  html+='<h3>1 日打分口径对照</h3>'+table(["口径","有效日","RankIC","最高组 − 最低组"],[
   ["原版预测收盘",baseline.days,num(baseline.ic,4),pct(baseline.spread)],
   ["预测开盘到开盘",experiment.days,num(experiment.ic,4),pct(experiment.spread)]])
  if(pair?.days){
   html+='<p>同日配对 '+pair.days+' 日，RankIC 差 '+num(pair.ic,4)+'；组差变化 '+pp(pair.spread)+'。'
   html+=pair.ic_ci?'RankIC 差的分块区间 '+pair.ic_ci.map(x=>num(x,4)).join(" 至 ")+'，组差变化区间 '+pair.spread_ci.map(pp).join(" 至 ")+'。'
    :'少于 20 个同日样本，暂不报告分块区间。'
   html+='</p>'
  }
  html+='<div class="links">'+link("gate_reference_1d.csv","原版逐日排序 ↓")+'</div>'
 }
 for(const [h,x] of Object.entries(r.tracks||{})){
  const t=x.metrics,p=x.pair
  html+="<h3>"+h+" 日调仓　"+(h==="1"?"主检验":"次要检验")+"</h3>"
  html+=table(["组合","扣费收益","最大回撤","日均换手","总费用","平仓"],Object.entries(t).map(([k,v])=>[({A:"A 原始",B:r.mode==="research"?"B 规则 + Kronos 排序":"B 规则",rule_only:"仅规则 · 流动性排序",equal:"同池等权",simple:"20 日动量"})[k],pct(v.net),pct(v.drawdown),pct(v.turnover),num(v.fees),v.closed]))
  if(Object.values(t).some(v=>!v.turnover))html+='<p class="warn">有组合全程未成交，检查资金、交易单位与过滤条件。零收益不能证明基准有效。</p>'
  if(p)html+='<div class="tiles"><div>回撤改善 · A 减 B<b>'+pp(p.risk_delta)+'</b></div><div>净收益差 · B 减 A<b>'+pp(p.net_delta)+'</b></div></div><p>95% 区间　回撤改善 '+p.risk_ci.map(pct).join(" 至 ")+"　收益差 "+p.net_ci.map(pct).join(" 至 ")+"<br>配对 "+p.paired+" 日 · 目标不同 "+p.different+" 日 · 独立退潮 "+p.retreats+" 次</p>"
  const inc=x.ranking_increment
  if(inc){
   html+='<h4>Kronos 排序增量 · B 减仅规则</h4><p>扣费收益差 '+pp(inc.net_delta)+' · 回撤改善 '+pp(inc.risk_delta)+' · 配对 '+inc.paired+' 日 · 目标不同 '+inc.different+' 日。</p>'
   html+=inc.paired>=20?'<p>10 日分块 95% 区间 · 收益差 '+inc.net_ci.map(pp).join(' 至 ')+' · 回撤改善 '+inc.risk_ci.map(pp).join(' 至 ')+'。</p>':'<p>少于 20 个配对日，暂不展示区间。</p>'
  }
  if(x.ranking_increment_skip)html+='<p>'+escapeHtml(x.ranking_increment_skip)+'</p>'
  html+="<p>"+x.decision+(x.reconciled?"　·　关闭附加规则后逐笔一致":"")+"</p>"
  if(r.mode!=="shadow")html+='<div class="links">'+["A","B","rule_only"].filter(k=>k in t).map(k=>link(k+"_"+h+"d.html",(k==="rule_only"?"仅规则":k+" 线")+" Qlib 中文图 ↗")).join("")+"</div>"
 }
 return html
}
function link(f,label=f){return '<a target="_blank" rel="noopener" href="/files/'+encodeURIComponent(current)+'/'+encodeURIComponent(f)+'">'+label+'</a>'}
function loadChart(refresh=false){
 const file=$("chart-select").value
 if(!chartRun||!file)return
 const url="/files/"+encodeURIComponent(chartRun)+"/"+encodeURIComponent(file)
 $("open-chart").href=url
 if(refresh||chartFile!==url){
  $("chart-frame").src=refresh ? url+"?refresh="+Date.now() : url
  chartFile=url
 }
}

function updateCharts(id,run){
 const files=["A_1d.html","B_1d.html","rule_only_1d.html","A_5d.html","B_5d.html","rule_only_5d.html"]
  .filter(file=>run.state==="done"&&run.files.includes(file))
 const select=$("chart-select")
 const previous=chartRun===id ? select.value : ""
 select.replaceChildren()
 for(const file of files){
  const track=file.slice(0,-8)
  const days=file.at(-7)
  select.add(new Option((track==="rule_only"?"仅规则":track+" 线")+" · "+days+" 日调仓",file))
 }
 if(files.includes(previous))select.value=previous
 chartRun=id
 $("chart-controls").hidden=!files.length
 $("chart-frame").hidden=!files.length
 $("latest-chart").hidden=Boolean(files.length)
 if(files.length){
  $("chart-status").textContent=id+" · "+sources[run.result.source]
  loadChart()
 }else{
  if(chartFile)$("chart-frame").removeAttribute("src")
  chartFile=""
  $("chart-status").textContent=run.state==="running"?"运行中，完成后显示图表。":"本次任务没有生成回测图。"
 }
}

let chartObserver
const chartFrame=$("chart-frame")
function resizeChart(){
 try{
  const body=chartFrame.contentDocument?.body
  if(!$("fit-chart").classList.contains("fixed")&&body?.children.length)
   chartFrame.style.height=Math.max(340,Math.ceil(body.getBoundingClientRect().bottom+16))+"px"
 }catch{}
}
chartFrame.addEventListener("load",()=>{
 chartObserver?.disconnect()
 try{
  const body=chartFrame.contentDocument?.body
  if(body){chartObserver=new ResizeObserver(resizeChart);chartObserver.observe(body);resizeChart()}
 }catch{}
})
$("fit-chart").onclick=()=>{
 const fixed=$("fit-chart").classList.toggle("fixed")
 $("fit-chart").textContent=fixed?"展开为内容高度":"切换到固定高度"
 $("fit-chart").setAttribute("aria-pressed",String(!fixed))
 if(fixed)chartFrame.style.height=""
 else resizeChart()
}
function updateStop(id,pending){
 activeStop=id
 stopping=pending
 for(const key of ["stop-main","stop-run"]){
  $(key).disabled=!id||pending
  $(key).textContent=pending?"正在终止…":"终止回测"
  $(key).title=id?"当前计算步骤结束后停止":"没有可终止的探索任务"
 }
}
async function stopActive(){
 if(!activeStop||stopping||!confirm("终止当前回测？已保存的预测缓存可以复用。"))return
 const id=activeStop
 updateStop(id,true)
 try{await api("/api/run/"+id+"/stop",{});await show(id)}
 catch(error){fail(error);await list()}
}
$("stop-main").onclick=$("stop-run").onclick=stopActive

$("chart-select").onchange=()=>loadChart()
$("refresh-chart").onclick=()=>chartFile ? loadChart(true) : (current ? show(current) : list(true).catch(fail))
$("latest-chart").onclick=async ()=>{
 try{
  await list()
  for(const item of runs){
   if(item.state!=="done"||!["research","evaluate","emotion"].includes(item.mode))continue
   const run=await api("/api/run/"+item.id)
   if(run.files.some(file=>/^[AB]_[15]d\.html$/.test(file))){
    await show(item.id)
    return
   }
  }
  $("chart-status").textContent="暂时没有已完成的回测图。"
 }catch(e){
  $("chart-status").textContent=e.message
 }
}

async function show(id, retries=3){
 clearTimeout(timer);current=id
 try{
  const v=await api("/api/run/"+id);if(id!==current)return
  $("error").textContent=""
  $("status").textContent=id+"　·　"+v.message;$("badge").textContent=statusText[v.state]
  $("result").innerHTML=(v.result?report(v.result):"")+(v.files.includes("summary.md")?link("summary.md","下载本轮报告 ↓")+" ":"")+'<button id="reuse">载入本次参数</button> <details class="space"><summary>本次配置、账本与诊断文件</summary><div class="links">'+v.files.map(f=>link(f)).join("")+"</div></details>"
  if($("copy-rank"))$("copy-rank").onclick=async ()=>{
   const lines=[id+(v.result.ranking_reference?" · 开盘到开盘排序诊断":" · 原版排序诊断"),v.result.start+" 至 "+v.result.end]
   for(const [h,x] of Object.entries(v.result.gate)){
    lines.push(h+" 日 · "+(x.display_status||x.status)+" · 有效日 "+x.days+" · RankIC "+num(x.ic,4)+" · 最高组减最低组 "+pct(x.spread))
    lines.push(...(x.diagnostics||[]))
   }
   try{await navigator.clipboard.writeText(lines.join("\n"));$("rank-copy-status").textContent="已复制。"}
   catch{$("rank-copy-status").textContent="浏览器未允许写入剪贴板，可选中文字复制。"}
  }
  if(v.can_stop)updateStop(id,v.stopping)
  else if(id===activeStop)updateStop("",false)
  $("reuse").onclick=()=>restore(v.config)
  if(v.state==="done"&&v.config.mode==="research"){
   const benchmarkButton=document.createElement("button")
   benchmarkButton.textContent="用本次参数做采样测时"
   benchmarkButton.onclick=()=>{
    restore({...v.config,mode:"benchmark"})
    form.scrollIntoView({block:"start"})
   }
   $("reuse").after(" ",benchmarkButton)
  }
  updateCharts(id,v)
  if(v.state==="running"){setBusy(true);timer=setTimeout(()=>show(id),1600)}
  else await list()
 }catch(e){
  if(id!==current)return
  if(retries>0){timer=setTimeout(()=>show(id,retries-1),1000);return}
  fail(e);setBusy(false)
 }
}
restore({...defaults,...researchPreset})
list(true).catch(fail)
