// The whole way of a spoken phrase: the name, hearing, the server, the voice. A recording stands in for the microphone.
// Run through desktop-ywon/smoke.py voice: needs downloaded models (COUNCIL_MODELS) and COUNCIL_SMOKE_WAV,
// for example tests/fixtures/wake/e2e-call.wav of the original project with a few seconds of silence added ("Ювон, который час?").
const {app}=require('electron');
if(process.env.COUNCIL_SMOKE!=='1')throw Error('Run python desktop-ywon/smoke.py');
app.commandLine.appendSwitch('use-fake-device-for-media-stream');
app.commandLine.appendSwitch('use-file-for-fake-audio-capture',process.env.COUNCIL_SMOKE_WAV);
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const started=Date.now(),log=(...a)=>console.error(((Date.now()-started)/1000).toFixed(1)+'s',...a);
const main=require('./main.cjs');
const check=async (fn,seconds)=>{
  for(let i=0;i<seconds*10;i++){if(fn())return;await wait(100)}
  throw Error('Timeout: '+fn);
};
app.whenReady().then(async()=>{
  await check(()=>main.voice()?.proc,20);
  const voice=main.voice(),seen={};
  const inner=voice.onMessage.bind(voice);
  voice.onMessage=m=>{
    if(m.t!=='speak-chunk')log(m.t,JSON.stringify(m.text??m.mode??m.speaking??(m.caps?{speaks:voice.speaks(),kws:m.caps.kws}:'')));
    (seen[m.t]??=[]).push(m);
    inner(m);
  };
  await check(()=>voice.hears(),40);
  await check(()=>voice.status().wake,20);
  await check(()=>seen['wake-heard'],60);
  await check(()=>seen.heard?.some(m=>m.text),30);
  await check(()=>voice.speaks()&&seen['speak-start'],60);
  await check(()=>seen['speak-done']?.some(m=>m.played),30);
  log('OK');
  app.exit(0);
}).catch(e=>{console.error(e.stack,JSON.stringify(main.voice()?.status()));app.exit(1)});
