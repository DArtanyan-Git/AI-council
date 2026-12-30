// "Hands" of the character for the Python server: phrase router and computer control of the original Ywon.
// JSON lines: {id,op,args} -> {id,ok,result|error}. The server decides what is allowed and asks the user;
// `prepare` only tells what would happen and how risky it is, `run` does exactly what was prepared.
const {join}=require('node:path');
const {randomUUID}=require('node:crypto');
const core=require('./vendor/pc-core.cjs');
const windows=process.platform==='win32';
const hands=windows?new core.HandsClient(join(__dirname,'hands','ywon-hands.exe').replace('app.asar','app.asar.unpacked')):null;
const env={hands,excludePids:[]};
const actions=new Map(core.computerActions(env).map(a=>[a.name,a]));
const prepared=new Map();
const list=()=>hands.call('windows.list',{exclude_pids:env.excludePids});
const active=async()=>{const all=await list();return all.find(w=>w.active)??all.find(w=>!w.minimized)??null};
function keep(action,params){
  const def=actions.get(action);
  if(!def)return {error:'unknown action '+action};
  const ticket=randomUUID();
  prepared.set(ticket,{def,params});
  if(prepared.size>200)prepared.delete(prepared.keys().next().value);
  const {title,details}=core.describeAction(action,params);
  return {ticket,action,category:def.category,risk:def.risk,title,details};
}
const ops={
  route:({text})=>core.route(String(text)),
  folder:({id})=>core.folderPath(String(id)),
  async prepare({tool,args}){
    const parsed=core.parseAgentArgs(tool,args||{});
    if('error' in parsed)return parsed;
    if(['ywon_point','ywon_highlight'].includes(tool)){
      const p=await core.prepareComputer(parsed,env);
      return 'error' in p?p:{mark:{...p.params,id:randomUUID()},category:'presence',risk:'R0'};
    }
    const p=await core.prepareComputer(parsed,env);
    return 'error' in p?p:keep(p.action,p.params);
  },
  async run({ticket}){
    const p=prepared.get(ticket);
    if(!p)throw Error('Действие устарело, подготовьте его заново');
    prepared.delete(ticket);
    return p.def.run(p.params,{signal:new AbortController().signal,actor:'human:typed'});
  },
  active,
  // Windows named by the person: "закрой хром", "сверни всё кроме телеграма", "сверни это окно"
  async match({match,except,active:front}){
    if(front){const w=await active();return w?[w]:[]}
    return (await list()).filter(w=>(match==null||core.windowMatches(w,match))&&(except==null||!core.windowMatches(w,except)));
  },
  async processWindows(){return (await hands.call('windows.list',{exclude_pids:env.excludePids})).map(w=>({hwnd:w.hwnd,pid:w.pid,process:w.process,title:w.title,active:!!w.active}))},
  music:({query})=>keep('music.search',{query}),
  telegramWindow:()=>core.telegramWindow(env),
  telegram({window,action,chat,text}){return keep('telegram.'+action,{...window,chat,text})},
};
let buffer='';
process.stdin.setEncoding('utf8');
process.stdin.on('data',chunk=>{
  buffer+=chunk;
  for(let i;(i=buffer.indexOf('\n'))>=0;){
    const line=buffer.slice(0,i);buffer=buffer.slice(i+1);
    if(line.trim())void handle(line);
  }
});
process.stdin.on('end',()=>{hands?.dispose();process.exit(0)});
async function handle(line){
  let m;
  try{m=JSON.parse(line)}catch{return}
  const answer=a=>process.stdout.write(JSON.stringify({id:m.id,...a})+'\n');
  try{
    if(!hands&&m.op!=='route'&&m.op!=='folder')throw Error('Управление компьютером пока есть только в Windows');
    if(Array.isArray(m.args?.exclude))env.excludePids=m.args.exclude;
    if(!ops[m.op])throw Error('unknown op '+m.op);
    answer({ok:true,result:await ops[m.op](m.args||{})??null});
  }catch(e){answer({ok:false,error:String(e?.message??e)})}
}
process.stdout.write('{"ready":true}\n');
