// How the character listens: long phrases, unfinished ones, corrections, and speaking over the answer. Needs downloaded models
// (COUNCIL_MODELS) and no microphone: the person speaks with another voice of the same engine, and the loudspeaker of the
// character is mixed into the "microphone", as in a room. Run through desktop-ywon/smoke.py talk.
const {app,MessageChannelMain}=require('electron');
if(process.env.COUNCIL_SMOKE!=='1')throw Error('Run python desktop-ywon/smoke.py talk');
const assert=require('node:assert');
const {VoiceHost}=require('./voice-host.cjs');
const RATE=16000,PIECE=1600,ECHO=Number(process.env.COUNCIL_ECHO||.05);
const wait=ms=>new Promise(r=>setTimeout(r,ms)),began=Date.now();
const log=(...a)=>console.log(((Date.now()-began)/1000).toFixed(1).padStart(6),...a);
const until=async(fn,seconds,what)=>{for(let i=0;i<seconds*20;i++){const v=fn();if(v)return v;await wait(50)}throw Error('Timeout: '+what)};

const settings={voiceEnabled:true,voiceId:'vosk-male_1',voiceIdEn:'',wakeName:true,wakeSensitivity:'normal',wakeReply:false,bargeIn:true,keepListening:false,
  punctuation:true,listenPauseMs:900,mode:'normal',pttKey:'off',sayStress:{},address:'',userName:'',characterId:'ywon'};
let port,open=false,playing=null,queue=new Float32Array(0),kept=null,heard=[],spoken=[],replies=[];
const thin=(samples,rate)=>{ // to the rate of the microphone
  const out=new Float32Array(Math.floor(samples.length*RATE/rate));
  for(let i=0;i<out.length;i++){const p=i*rate/RATE,k=Math.floor(p);out[i]=samples[k]+(p-k)*((samples[k+1]??0)-samples[k])}
  return out;
};
const join=parts=>{const all=new Float32Array(parts.reduce((n,p)=>n+p.length,0));let at=0;for(const p of parts){all.set(p,at);at+=p.length}return all};

class Host extends VoiceHost{
  openAudio(){
    const {port1,port2}=new MessageChannelMain();
    port=port2;port.start();
    port.on('message',({data:m})=>{
      if(m.t==='mic'){open=m.on;this.setMic(m.on,false)}
      else if(m.t==='play'){
        const samples=thin(m.samples,m.sampleRate);
        kept?.push(samples);
        playing={id:m.id,samples,at:0,quick:!!kept};
      }else if(m.t==='stop-play'&&playing){const id=playing.id;playing=null;port.postMessage({t:'played',id,interrupted:true})}
    });
    this.post({t:'audio-port'},[port1]);
  }
  onMessage(m){
    if(m.t==='over'||m.t==='wake-heard')log(m.t,JSON.stringify(m));
    super.onMessage(m);
  }
}
const nothing=()=>{};
const host=new Host({profile:process.env.COUNCIL_YWON_PROFILE,folders:[process.env.COUNCIL_MODELS],settings:()=>settings,language:()=>'ru',lock:nothing,mic:nothing,
  heard:(text,over)=>{heard.push({text,over});log('HEARD',over?'(over the answer)':'',text)},reply:a=>{replies.push(a.text);log('ANSWER COMES BACK',a.text)},
  speaking:(on,text)=>log(on?'speaks':'silent',text??''),listening:on=>log(on?'listens':'does not listen'),
  timing:nothing,failed:t=>log('failed',t),notice:t=>log('notice',t),noVoice:nothing,ready:nothing});

function tick(){ // the microphone: a tenth of a second
  const piece=new Float32Array(PIECE);
  for(let i=0;i<PIECE;i++)piece[i]=(Math.random()-.5)*.0008;
  piece.forEach((_,i)=>{piece[i]+=queue[i]??0});
  queue=queue.slice(PIECE);
  if(playing){
    if(!playing.quick)for(let i=0;i<PIECE;i++)piece[i]+=(playing.samples[playing.at+i]??0)*ECHO;
    playing.at+=PIECE;
    if(playing.quick||playing.at>=playing.samples.length){const id=playing.id;playing=null;port.postMessage({t:'played',id,interrupted:false})}
  }
  if(open)port.postMessage({t:'pcm',samples:piece});
}
const say=(...parts)=>{queue=join([queue,...parts])};
const pause=seconds=>new Float32Array(Math.round(RATE*seconds));
async function record(text){
  kept=[];
  host.say(text);
  await until(()=>!host.lines.size,60,'a recording of '+text);
  const all=join(kept);kept=null;
  return all;
}
async function phrase(name,sound,seconds,options={}){
  const n=heard.length;
  log('---',name,(sound.length/RATE).toFixed(1)+'s');
  host.listen('talk',options);
  say(pause(.3),sound);
  await until(()=>heard.length>n,sound.length/RATE+seconds,name);
  return heard.at(-1).text.toLowerCase();
}
const ANSWER='Борщ варят так. Сначала нарезают свёклу и морковь соломкой, затем обжаривают их на медленном огне. Картофель кладут в кипящую воду, через десять минут добавляют капусту. В самом конце кладут чеснок и зелень, накрывают крышкой и дают настояться полчаса.';

app.whenReady().then(async()=>{
  setInterval(tick,100);
  host.sync(true);
  await until(()=>host.hears()&&host.speaks()&&host.status().wake,60,'models');
  log('ready',JSON.stringify(host.caps));
  const long=join([await record('Мне нужно, чтобы ты нашёл в интернете хорошие рецепты борща без мяса, сравнил их между собой и выбрал самый простой'),pause(.6),
    await record('а потом записал его в отдельный документ на рабочем столе и напомнил мне завтра вечером купить все продукты.')]);
  const open_=await record('Запиши в заметки, что завтра надо купить молоко и'),fix=await record('Напомни мне завтра позвонить маме, точнее послезавтра, и купить хлеб.');
  const add=await record('И добавь ещё погоду на завтра в Москве.'),hold=await record('Подожди, без капусты.'),nod=await record('Угу.');
  settings.voiceId='vosk-female_1';host.sync();
  await until(()=>host.speaks(),30,'the voice');
  settings.voiceId='vosk-female_1';

  if(process.env.COUNCIL_OVER_ONLY!=='1')await phrases(long,open_,fix);
  await answers(add,hold,nod,fix);
  log('OK');app.exit(0);
}).catch(e=>{console.error(e.message);console.log(JSON.stringify(host.status()));app.exit(1)});

async function phrases(long,open_,fix){
  let text=await phrase('longer than the old limit of 12 seconds',long,15);
  assert(/рецепт/.test(text)&&/продукты/.test(text),'the whole phrase');
  text=await phrase('without an end',open_,12);
  assert(/молоко/.test(text));
  text=await phrase('a correction inside',fix,12);
  assert(/маме/.test(text)&&/послезавтра/.test(text)&&/хлеб/.test(text));
}
async function answers(add,hold,nod,fix){
  const speak=async()=>{await wait(8200);host.fromVoice=true;host.say(ANSWER);await until(()=>playing,20,'the answer');await wait(1500)};
  log('--- the answer alone, with its echo');
  await speak();
  say(nod);
  await wait(6000);
  assert(host.lines.size&&!host.turn,'its own voice and "угу" must not stop it');
  log('--- speaking over the answer');
  for(const [name,sound,word] of [['add',add,/погод/],['hold',hold,/капуст/]]){
    if(!host.lines.size)await speak();
    const n=heard.length,at=Date.now();
    say(sound);
    await until(()=>!playing,8,'it falls silent: '+name);
    log('fell silent after',Date.now()-at,'ms');
    await until(()=>heard.length>n,15,'heard over: '+name);
    assert(heard.at(-1).over,'it belongs to the last request');
    assert(word.test(heard.at(-1).text.toLowerCase()),name);
  }
  log('--- one more thing while the model is thinking');
  await phrase('first',fix,12);
  host.waiting();
  await wait(1500);
  say(add);
  await until(()=>host.turn?.over,8,'listens again');
  assert(host.hold({text:'Ответ на первую просьбу'}),'the answer waits');
  await until(()=>heard.at(-1).over&&/погод/.test(heard.at(-1).text),15,'heard while thinking');
  assert(!replies.length);
}
