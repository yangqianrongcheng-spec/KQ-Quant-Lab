(() => {
 const keys=["rules","rule_match","pattern","switch","switch_op","threshold","exposure"]
 const read=()=>{const config=params();return Object.fromEntries(keys.map(k=>[k,config[k]]))}
 const ops={">=":"≥","<=":"≤",">":">","<":"<"}
 const formatNumber=v=>typeof v==="number"?v.toLocaleString("zh-CN",{maximumSignificantDigits:12}):String(v)
 const patternLabels={entry:"均线缠绕买入",exit:"放量滞涨长上影卖出",days:"连续天数",spread:"均线间距（%）",
                      volume:"放量倍数",change_min:"涨幅下限（%）",change_max:"涨幅上限（%）",wick:"上影比例（%）"}
 const fieldLabels={rule_match:"买入条件关系",switch:"市场开关",switch_op:"关闭比较方式",threshold:"开关阈值",exposure:"B 线目标仓位（%）"}
 let undo=null
 const history=[]

 function element(tag,text,klass){
  const node=document.createElement(tag);node.textContent=text
  if(klass)node.className=klass
  return node
 }
 function configText(key,value){
  if(key==="rules")return value.map(r=>features[r.field]+" "+ops[r.op]+" "+formatNumber(r.value)).join("；")||"无"
  if(key==="rule_match")return value==="all"?"全部满足":"任一满足"
  if(key==="switch")return sentiment[value]?.label||value
  if(key==="switch_op")return ops[value]
  return String(value)
 }
 function differences(before,after){
  const items=[]
  for(const k of keys){
   if(JSON.stringify(before[k])===JSON.stringify(after[k]))continue
   if(k==="pattern"){
    for(const [name,label] of Object.entries(patternLabels)){
     const a=before.pattern[name],b=after.pattern[name]
     if(a===b)continue
     const show=v=>typeof v==="boolean"?(v?"开启":"关闭"):v
     items.push(label+"："+show(a)+" → "+show(b))
    }
   }else items.push((fieldLabels[k]||"买入条件")+"："+configText(k,before[k])+" → "+configText(k,after[k]))
  }
  return items
 }
 function chat(role,text){
  const box=$("strategy-messages")
  box.hidden=false
  const message=element("article","","strategy-message from-"+role)
  message.append(element("strong",role==="user"?"你":"Codex"),element("p",text))
  box.append(message)
  box.scrollTop=box.scrollHeight
  return message
 }
 function apply(changes){
  for(const [k,v] of Object.entries(changes)){
   if(k==="rules"){$("rules").replaceChildren();v.forEach(addRule);refreshRuleEmpty()}
   else if(k==="pattern"){setPattern(v);selectExperiment(v.entry||v.exit)}
   else field(k).value=v
  }
  field("confirmed").checked=false
  fundingHint()
  marketHint()
 }
 $("strategy-send").onclick=async ()=>{
  const message=$("strategy-message").value.trim()
  if(!message){$("strategy-message").focus();return}
  if(!validateForm())return
  const before=read()
  chat("user",message)
  const reply=chat("assistant","正在翻译策略…")
  const body=reply.querySelector("p")
  $("strategy-send").disabled=true
  try{
   const result=await api("/api/strategy-codex",{message,strategy:before,history:history.slice(-6)})
   body.textContent=result.reply
   history.push({role:"user",text:message},{role:"assistant",text:result.reply})
   if(!Object.keys(result.changes).length)return
   if(JSON.stringify(read())!==JSON.stringify(before)){
    reply.append(element("p","等待期间你修改了规则，请重新发送以免覆盖。","warn"));return
   }
   const diff=differences(before,{...before,...result.changes})
   apply(result.changes)
   undo={before,after:read()}
   $("strategy-undo").hidden=false
   $("strategy-message").value=""
   const list=element("ul","")
   diff.forEach(line=>list.append(element("li",line)))
   reply.append(element("strong","已写入手动编辑"),list)
   await verify()
  }catch(error){body.textContent=error.message}
  finally{$("strategy-send").disabled=false}
 }
 $("strategy-message").addEventListener("keydown",event=>{
  if(event.key==="Enter" && (event.ctrlKey||event.metaKey)){
   event.preventDefault();$("strategy-send").click()
  }
 })
 $("strategy-undo").onclick=()=>{
  if(!undo)return
  if(JSON.stringify(read())!==JSON.stringify(undo.after)){
   chat("assistant","配置已有后续改动，请在手动区复核后修改。");return
  }
  apply(undo.before)
  $("strategy-undo").hidden=true
  undo=null
  chat("assistant","已撤销上次自动填入的规则。")
  verify()
 }

 function renderVerification(result,config){
  const {date,pool,passed,unknown,switch_state,switch_value,missing,rules,sample}=result
  const out=$("strategy-verification")
  out.replaceChildren(element("p",date+" · 股票池 "+pool+" 只 · 通过买入条件 "+passed+" 只 · 待核 "+unknown+" 只 · 市场开关"+switch_state,"verify-overview"))
  if(config.switch!=="off"){
   const metric=sentiment[config.switch]
   const actual=switch_value==null?"缺少数据":marketValue(formatNumber(switch_value),metric)
   out.append(element("p",metric.label+"当日为 "+actual+"。关闭条件 "+ops[config.switch_op]+" "+marketValue(config.threshold,metric)+"。"))
  }
  if(missing.length)out.append(element("p","这次没有 "+missing.map(k=>features[k]).join("、")+"。模型打分条件需用实际推理结果核对。","warn"))
  if(rules.length){
   const list=element("ul","")
   for(const r of rules)list.append(element("li",r.label+" "+ops[r.op]+" "+formatNumber(r.threshold)+"。"+
     r.boundary.map(x=>x.position+"阈值="+(x.passed?"通过":"排除")).join("，")))
   out.append(list)
  }
  if(config.pattern.entry||config.pattern.exit)out.append(element("p",patternText(config.pattern)))
  if(sample.length){
   const wrap=element("div","","scroll")
   const table=element("table","")
   const head=element("thead","");const row=element("tr","")
   const headers=["代码","股票池","买入条件",...rules.map(r=>r.label)]
   if(config.pattern.entry)headers.push("均线买入")
   if(config.pattern.exit)headers.push("如持仓是否触发卖出")
   headers.forEach(h=>row.append(element("th",h)))
   head.append(row);table.append(head)
   const body=element("tbody","")
   for(const stock of sample){
    const row=element("tr","")
    const cells=[stock.code,stock.pool?"在池":"不在池",stock.buy,...stock.checks.map(c=>
        c.value===null?"待核":Number(c.value.toPrecision(6)).toLocaleString("zh-CN")+" "+(c.passed?"通过":"排除"))]
    if(config.pattern.entry)cells.push(stock.entry?"通过":"未通过")
    if(config.pattern.exit)cells.push(stock.exit?"触发":"未触发")
    cells.forEach(value=>row.append(element("td",value)))
    body.append(row)
   }
   table.append(body);wrap.append(table);out.append(wrap)
  }
  $("copy-check").hidden=false
  out.append(element("p","验证标准：规则文字符合原意，边界符合预期，抽样股的指标值和结果对得上。此处核对入围和触发条件，最终成交以回测账本为准。"))
 }
 let verifyVersion=0
 async function verify(){
  if(!validateForm())return
  const config=params()
  const version=++verifyVersion
  $("verify-strategy").disabled=true
  $("strategy-verification").textContent="正在核对当前规则…"
  $("copy-check").hidden=true
  $("copy-check-status").textContent=""
  try{
   const result=await api("/api/strategy-preview",{config,date:$("verify-date").value,code:$("verify-code").value})
   if(version===verifyVersion){
    if(JSON.stringify(params())!==JSON.stringify(config)){
     $("strategy-verification").textContent="配置已有改动，请重新检查。";return
    }
    renderVerification(result,config)
   }
  }catch(error){
   if(version===verifyVersion)$("strategy-verification").textContent=error.message
  }finally{
   if(version===verifyVersion)$("verify-strategy").disabled=false
  }
 }
 form.addEventListener("input",()=>{
  $("copy-check").hidden=true
  $("copy-check-status").textContent=""
  if($("strategy-verification").childElementCount)$("strategy-verification").textContent="条件已修改，重新检查后可复制摘要。"
 })
 document.querySelector('a[href="#strategy-chat"]').onclick=()=>{$("strategy-chat").open=true}
 $("copy-check").onclick=async ()=>{
  try{
   const strategy=read()
   const overview=keys.filter(k=>k!=="pattern").map(k=>(fieldLabels[k]||"买入条件")+" · "+configText(k,strategy[k]))
   overview.push(patternText(strategy.pattern))
   await navigator.clipboard.writeText(["B 线规则诊断",...overview,$("strategy-verification").innerText].join("\n"))
   $("copy-check-status").textContent="已复制诊断摘要。"
  }catch{$("copy-check-status").textContent="浏览器未允许写入剪贴板，可选中诊断文字复制。"}
 }
 $("verify-strategy").onclick=verify
})()
