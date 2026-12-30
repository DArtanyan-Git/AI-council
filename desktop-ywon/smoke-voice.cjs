// The whole way of a spoken phrase: the name, hearing, the server, the voice. A recording stands in for the microphone.
// Run through desktop-ywon/smoke.py voice: needs downloaded models (COUNCIL_MODELS) and COUNCIL_SMOKE_WAV,
// for example tests/fixtures/wake/e2e-call.wav of the original project with a few seconds of silence added ("Ювон, который час?").
const {app}=require('electron');
if(process.env.COUNCIL_SMOKE!=='1')throw Error('Run python desktop-ywon/smoke.py');
if(process.platform==='darwin')app.commandLine.appendSwitch('no-sandbox'); // else the sound process may not read the recording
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
    (seen[m.t]??=[]).push(m);
    inner(m);
    if(m.t!=='speak-chunk')log(m.t,JSON.stringify(m.text??m.mode??m.speaking??(m.caps?{speaks:voice.speaks(),kws:m.caps.kws}:m.ttsMs?{ttsMs:m.ttsMs}:'')));
  };
  // What the character feels like: from the last sound of the phrase to the first sound of the answer
  const timing=voice.deps.timing;
  voice.deps.timing=t=>{log('TIMING',JSON.stringify(t));timing(t)};
  for(const name of ['say','sayMore','sayEnd']){const own=voice[name].bind(voice);voice[name]=(...a)=>{const r=own(...a);log(name,JSON.stringify(a).slice(0,90),r);return r}}
  await check(()=>voice.hears(),40);
  await check(()=>voice.status().wake,20);
  await check(()=>seen['wake-heard'],60);
  await check(()=>seen.heard?.some(m=>m.text),30);
  await check(()=>voice.speaks()&&seen['speak-start'],60);
  await check(()=>seen['speak-done']?.some(m=>m.played),30);
  log('OK');
  app.exit(0);
}).catch(e=>{console.error(e.stack,JSON.stringify(main.voice()?.status()));app.exit(1)});
