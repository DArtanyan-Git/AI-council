// The built-in model of the original Ywon behind an OpenAI-compatible address on this computer only.
// The server starts it when somebody asks; the memory is freed after 10 quiet minutes and the process ends with its owner.
const http=require('node:http');
const os=require('node:os');
const {randomUUID}=require('node:crypto');
const fs=require('node:fs');
const {createHash}=require('node:crypto');
const {join}=require('node:path');
const [,,modelPath,ownerPid,cacheDir]=process.argv;
const key=process.env.COUNCIL_BRAIN_KEY;
const IDLE=10*60*1000,CONTEXT=4096;
const threads=Math.max(1,os.cpus().length>4?Math.floor(os.cpus().length/2):Math.ceil(os.cpus().length/2));
const HAN=/\p{Script=Han}|[\u3000-\u303f\uff00-\uffef]/u;
let engine=null,loading=null,idle=null,queue=Promise.resolve();
// Without room for the whole model the computer would only swap: minutes for a word, and everything else freezes
function room(){
  if(process.platform==='darwin')return;  // there the free memory does not count what the system would give back
  const need=fs.statSync(modelPath).size+8e8,free=os.freemem(),gb=n=>(n/2**30).toFixed(1).replace('.',',');
  if(free<need)throw Error(`не хватает оперативной памяти: свободно ${gb(free)} ГБ, нужно ${gb(need)} ГБ. Закройте тяжёлые программы или подключите модель в «Настройки → Подключения»`);
}
async function load(){
  room();
  const {getLlama,LlamaChat,TokenBias}=await import('node-llama-cpp');
  const llama=await getLlama({gpu:false,logLevel:'error',build:'never',progressLogs:false});
  // The weights are rearranged for the processor anyway. A mapped file would stay in memory next to that copy: 4.8 GB instead of 3.1
  const model=await llama.loadModel({modelPath,useMmap:false});
  const context=await model.createContext({contextSize:CONTEXT,threads});
  // A small model slips into Chinese in the middle of a Russian answer
  const noChinese=new TokenBias(model.tokenizer);
  for(const token of model.iterateAllTokens())if(HAN.test(model.detokenize([token])))noChinese.set(token,'never');
  return {llama,model,context,noChinese,chat:new LlamaChat({contextSequence:context.getSequence()})};
}
async function ready(){
  clearTimeout(idle);
  if(!engine){loading??=load().finally(()=>loading=null);engine=await loading}
  return engine;
}
function rest(){
  clearTimeout(idle);
  idle=setTimeout(async()=>{const e=engine;engine=null;await e?.model.dispose()},IDLE);
}
const text=c=>typeof c==='string'?c:Array.isArray(c)?c.filter(p=>p.type==='text').map(p=>p.text).join('\n'):'';
// The conversation of the request as the library keeps it: results of tools lie inside the answer that called them
function toHistory(messages){
  const out=[],calls=new Map();
  for(const m of messages){
    if(m.role==='system')out.push({type:'system',text:text(m.content)});
    else if(m.role==='user')out.push({type:'user',text:text(m.content)});
    else if(m.role==='assistant'){
      let entry=out.at(-1);
      if(entry?.type!=='model'){entry={type:'model',response:[]};out.push(entry)}
      if(text(m.content))entry.response.push(text(m.content));
      for(const c of m.tool_calls||[]){
        let params={};try{params=JSON.parse(c.function.arguments||'{}')}catch{}
        const call={type:'functionCall',name:c.function.name,params,result:''};
        calls.set(c.id,call);entry.response.push(call);
      }
    }else if(m.role==='tool'&&calls.has(m.tool_call_id))calls.get(m.tool_call_id).result=text(m.content);
  }
  if(out.at(-1)?.type!=='model')out.push({type:'model',response:[]});
  return out;
}
const functionsOf=tools=>Object.fromEntries((tools||[]).map(t=>[t.function.name,{description:t.function.description,params:{
  type:'object',properties:Object.fromEntries(Object.entries(t.function.parameters?.properties||{}).map(([k,p])=>
    [k,(t.function.parameters.required||[]).includes(k)?{type:p.type,description:p.description}:{oneOf:[{type:p.type},{type:'null'}],description:p.description}]))}}]));
// Reading the rules and the tools takes a slow processor a minute. It is done once: the state is kept on the disk
async function prefix(body){
  const {chat}=await ready();
  if(!body.keep_prefix){engine.prefix='';return}  // a long prompt of a discussion: not worth 150 MB on the disk
  const system=body.messages.filter(m=>m.role==='system'),functions=functionsOf(body.tools);
  const name=createHash('sha256').update(JSON.stringify([modelPath,CONTEXT,system,functions])).digest('hex').slice(0,24)+'.state';
  if(engine.prefix===name)return;
  const file=join(cacheDir,name);
  if(fs.existsSync(file)){
    try{await chat.sequence.loadStateFromFile(file,{acceptRisk:true});engine.prefix=name;return}catch(e){console.error(e);fs.rmSync(file,{force:true})}
  }
  const {contextText}=chat.chatWrapper.generateContextState({chatHistory:toHistory([...system,{role:'user',content:'.'}]),
    availableFunctions:Object.keys(functions).length?functions:undefined,documentFunctionParams:true});
  const tokens=contextText.tokenize(chat.model.tokenizer);
  // Without the question and what follows it, so that the state fits any conversation
  const same=chat.chatWrapper.generateContextState({chatHistory:toHistory([...system,{role:'user',content:'Б'}]),
    availableFunctions:Object.keys(functions).length?functions:undefined,documentFunctionParams:true}).contextText.tokenize(chat.model.tokenizer);
  let n=0;while(n<tokens.length&&tokens[n]===same[n])n++;
  await chat.sequence.clearHistory();
  await chat.sequence.evaluateWithoutGeneratingNewTokens(tokens.slice(0,n));
  engine.prefix=name;
  fs.mkdirSync(cacheDir,{recursive:true});
  for(const f of fs.readdirSync(cacheDir))if(f.endsWith('.state'))fs.rmSync(join(cacheDir,f),{force:true});
  await chat.sequence.saveStateToFile(file+'.tmp');
  fs.renameSync(file+'.tmp',file);
}
async function answer(body,send,signal){
  await prefix(body);
  const {chat}=engine;
  const functions=functionsOf(body.tools),names=Object.keys(functions);
  const before=chat.sequence.tokenMeter.getState();
  const res=await chat.generateResponse(toHistory(body.messages),{
    ...(names.length?{functions,documentFunctionParams:true,maxParallelFunctionCalls:1}:{}),
    signal,stopOnAbortSignal:true,temperature:body.temperature??0.3,maxTokens:Math.min(body.max_tokens||400,1024),
    budgets:{thoughtTokens:0},...(HAN.test(JSON.stringify(body.messages))?{}:{tokenBias:engine.noChinese}),repeatPenalty:{lastTokens:64,penalty:1.1},
    onTextChunk:t=>send({content:t}),
  });
  const used=chat.sequence.tokenMeter.diff(before);
  const calls=(res.functionCalls||[]).map((c,index)=>({index,id:'call_'+randomUUID().slice(0,8),type:'function',function:{name:c.functionName,
    arguments:JSON.stringify(Object.fromEntries(Object.entries(c.params||{}).filter(([,v])=>v!==null)))}}));
  if(calls.length)send({tool_calls:calls});
  return {reason:calls.length?'tool_calls':res.metadata.stopReason==='maxTokens'?'length':'stop',
    usage:{prompt_tokens:used.usedInputTokens,completion_tokens:used.usedOutputTokens,total_tokens:used.usedInputTokens+used.usedOutputTokens}};
}
const server=http.createServer(async(req,res)=>{
  const json=(code,data)=>{res.writeHead(code,{'content-type':'application/json'});res.end(JSON.stringify(data))};
  if(req.headers.host!==`127.0.0.1:${server.address().port}`||req.headers.authorization!=='Bearer '+key)return json(401,{error:{message:'unauthorized'}});
  if(req.method==='GET'&&req.url==='/v1/models')return json(200,{data:[{id:'qwen3-4b',name:'Qwen3 4B',context_length:CONTEXT}]});
  const warm=req.url==='/v1/warm';
  if(req.method!=='POST'||!warm&&req.url!=='/v1/chat/completions')return json(404,{error:{message:'not found'}});
  let raw='';for await(const c of req){raw+=c;if(raw.length>4e6)return json(413,{error:{message:'too large'}})}
  let body;try{body=JSON.parse(raw)}catch{return json(400,{error:{message:'bad json'}})}
  if(warm){queue=queue.then(()=>prefix(body)).then(rest,e=>{console.error(e);rest()});await queue;return json(200,{ok:true})}
  const stop=new AbortController();
  res.on('close',()=>stop.abort());
  const id='chatcmpl-'+randomUUID();
  const chunk=(delta,finish=null,extra={})=>({id,object:'chat.completion.chunk',model:'qwen3-4b',choices:[{index:0,delta,finish_reason:finish}],...extra});
  res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-cache'});
  const alive=setInterval(()=>res.write(': reading\n\n'),5000);
  // One question at a time: the model is one
  queue=queue.then(async()=>{
    if(stop.signal.aborted)return;
    try{
      const done=await answer(body,d=>res.write('data: '+JSON.stringify(chunk(d))+'\n\n'),stop.signal);
      res.write('data: '+JSON.stringify(chunk({},done.reason,{usage:done.usage}))+'\n\ndata: [DONE]\n\n');
    }catch(e){console.error(e);res.write('data: '+JSON.stringify({error:{message:String(e.message||e).slice(0,300)}})+'\n\n')}
    finally{clearInterval(alive);res.end();rest()}
  });
});
server.listen(0,'127.0.0.1',()=>process.stdout.write(JSON.stringify({port:server.address().port})+'\n'));
setInterval(()=>{try{process.kill(Number(ownerPid),0)}catch{process.exit(0)}},2000);
