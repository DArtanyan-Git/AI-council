const {join,resolve}=require('node:path');
const fs=require('node:fs');
const {execFileSync}=require('node:child_process');
const root=resolve(process.argv[2],'apps/desktop');
const {build,buildSync}=require(join(root,'node_modules/esbuild'));
const out=join(__dirname,'vendor');
fs.mkdirSync(out,{recursive:true});
const src=join(root,'src');
function bundle(entry,name,node=false){
  buildSync({entryPoints:[join(src,entry)],outfile:join(out,name),bundle:true,minify:true,
    platform:node?'node':'browser',format:node?'cjs':'esm',external:['electron'],legalComments:'inline'});
}
for(const f of ['tokens.css','theme.js','Rubik-Latin.woff2','Rubik-Cyrillic.woff2'])
  fs.copyFileSync(resolve(root,'../../packages/ui/src',f),join(out,f));
const windows=['overlay','reactor','quickbar','bubble','confirm'];
// The original draws 60 frames a second while the character listens and thinks: exactly when hearing and the model need
// the processor. On four threads that alone doubles the time of a local answer.
const OVERLAY=[[`state === 'sleeping' ? 20 : state !== 'idle' || near || performance.now() < eventUntil ? 60 : 30);`,
  `weak ? (state === 'sleeping' ? 10 : state === 'thinking' ? 12 : state === 'speaking' || near || performance.now() < eventUntil ? 30 : 20)
    : state === 'sleeping' ? 20 : state === 'thinking' ? 30 : state !== 'idle' || near || performance.now() < eventUntil ? 60 : 30);`],
  [`  let demo = false;\n`,`  let demo = false;\n  const weak = navigator.hardwareConcurrency <= 4;\n`]];
function patched(file,places,head=''){
  let code=fs.readFileSync(file,'utf8').replaceAll('\r\n','\n');
  for(const [from,to] of places){
    if(code.split(from).length!==2)throw new Error(file+' has changed, look at: '+from.slice(0,90));
    code=code.replace(from,()=>to);
  }
  return {contents:head+code,loader:'ts',resolveDir:resolve(file,'..')};
}
for(const n of windows){
  fs.copyFileSync(join(src,'renderer',n,n+'.html'),join(out,n+'.html'));
  if(n!=='reactor')bundle('preload/'+n+'.ts','preload-'+n+'.cjs',true);
}
for(const n of ['placement','quickbar-window','confirm-card']){
  let code=fs.readFileSync(join(src,'main',n+'.ts'),'utf8').replace('./placement.ts','./placement.cjs');
  if(n==='placement'){
    const shared=fs.readFileSync(resolve(root,'../../packages/shared/src/settings.ts'),'utf8');
    const sizes=shared.match(/export const SIZE_PX: .*? = (\{[^;]+\});/)[1];
    code=code.replace(/^import .*@ywon\/shared.*$/m,'const SIZE_PX = '+sizes+';');
  }
  fs.writeFileSync(join(out,n+'.cjs'),require(join(root,'node_modules/esbuild')).transformSync(code,{loader:'ts',format:'cjs',target:'node22'}).code);
}

// --- Voice, screen marks and computer control: the original modules, bundled as they are ---
const pkg=n=>resolve(root,'../../packages',n);
const audio=join(src,'renderer/audio');
buildSync({entryPoints:[join(audio,'audio.ts')],outfile:join(out,'audio.js'),bundle:true,minify:true,platform:'browser',format:'esm',legalComments:'inline'});
for(const f of ['audio.html','pcm-worklet.js'])fs.copyFileSync(join(audio,f),join(out,f));
buildSync({entryPoints:[join(src,'renderer/marks/marks.ts')],outfile:join(out,'marks.js'),bundle:true,minify:true,platform:'browser',format:'esm',legalComments:'inline'});
fs.copyFileSync(join(src,'renderer/marks/marks.html'),join(out,'marks.html'));
bundle('preload/audio.ts','preload-audio.cjs',true);
bundle('preload/marks.ts','preload-marks.cjs',true);
fs.writeFileSync(join(out,'marks-window.cjs'),require(join(root,'node_modules/esbuild')).transformSync(
  fs.readFileSync(join(src,'main/marks-window.ts'),'utf8'),{loader:'ts',format:'cjs',target:'node22'}).code);
// The entries read import.meta.url only to locate packages of the monorepo. Here node_modules is one level up.
// Modules of the monorepo have no side effects: without that mark every bundle would carry the texts of the whole panel.
const pure={name:'pure',setup(b){b.onResolve({filter:/./},async a=>{
  if(a.pluginData==='seen'||a.kind==='entry-point')return;
  const r=await b.resolve(a.path,{importer:a.importer,resolveDir:a.resolveDir,kind:a.kind,pluginData:'seen'});
  if(!r.external&&!r.errors.length&&/[\\/]packages[\\/][^\\/]+[\\/]src[\\/]/.test(r.path))r.sideEffects=false;
  return r;
})}};
const node={bundle:true,minify:true,platform:'node',format:'cjs',target:'node22',legalComments:'inline',plugins:[pure],
  external:['electron','sherpa-onnx-node','onnxruntime-node'],define:{'import.meta.url':'__file'},
  banner:{js:'const __file=require("node:url").pathToFileURL(__filename).href;'}};
// What the character of AI Council needs beyond the original voice process: an answer that goes on while it is spoken,
// the end of a phrase by its words, and the same for the ordinary recogniser. Every place must be found exactly once.
const VOICE=[
  [`from '../../../../packages/core/src/voice-quick.ts'`,`from 'council-turn-end'`],
  // --- An answer by sentences
  [`useSupertonic: boolean; sp: Speaker | null; remainder?: string; rest: string } | null = null;`,
    `useSupertonic: boolean; sp: Speaker | null; remainder?: string; rest: string; more?: boolean } | null = null;\nlet cutId = '';
/** The next sentences of the answer that is being spoken. last: there will be no more of them. */
function speakMore(id: string, text: string, last: boolean): void {
  if (id === cutId) return;
  const u = utter;
  if (!u || u.id !== id) { if (text) { startUtterance(id, text); if (utter?.id === id) utter.more = !last; } return; }
  u.more = !last;
  if (u.remainder !== undefined) { u.remainder += ' ' + text; }
  else if (text) {
    const { pieces, rest } = forSpeech(text);
    for (const p of pieces) { u.parts.push(p.say); u.raw.push(p.raw); u.stopWords.push(SAYS_STOP.test(p.say) || SAYS_STOP.test(p.raw)); u.ready.push(null); }
    u.rest = [u.rest, rest].filter(Boolean).join(' ');
    if (speaking === id && pieces.some((p) => SAYS_NAME.test(p.say) || SAYS_NAME.test(p.raw))) speakingSaysName = true;
    synthNext();
  }
  if (last && u.started && u.playing < 0 && u.pos >= u.parts.length) endUtterance(false, true);
}`],
  [`    if (next >= u.parts.length) { endUtterance(false, true); return; }`,`    if (next >= u.parts.length) { if (u.more) u.waiting = next; else endUtterance(false, true); return; }`],
  [`  const u = utter;\n  if (!u) return;\n  if (u.playing >= 0) toAudio({ t: 'stop-play' });`,`  const u = utter;\n  if (!u) return;\n  cutId = u.id;\n  if (u.playing >= 0) toAudio({ t: 'stop-play' });`],
  [`      startUtterance(m.id, m.text);\n      break;`,`      startUtterance(m.id, m.text);\n      break;\n    case 'speak-more':\n      speakMore(m.id, m.text, m.last);\n      break;\n    case 'phrases':\n      buildReady(m.list);\n      break;`],
  // --- What was said once sounds at once: "Готово.", "Громче.", "Открываю Chrome.". Only in the memory of this process
  [`async function synth(text: string, e: { useVosk: boolean; useSupertonic: boolean; sp: Speaker | null }): Promise<Synth> {`,
    `const said = new Map<string, Synth>();
let saidSamples = 0;
async function synth(text: string, e: { useVosk: boolean; useSupertonic: boolean; sp: Speaker | null }): Promise<Synth> {
  const key = voice + '|' + text, ready = said.get(key);
  if (ready) { said.delete(key); said.set(key, ready); return { ...ready, ms: 0 }; }
  const a = await synthNew(text, e);
  if (text.length <= 60) {
    said.set(key, a); saidSamples += a.samples.length;
    for (const [k, old] of said) { if (saidSamples < 3_000_000) break; said.delete(k); saidSamples -= old.samples.length; }
  }
  return a;
}
/** The answers of plain commands get ready while nothing else is going on. */
let readyFor = '';
function buildReady(phrases: string[]): void {
  const mine = voice + phrases.join();
  if (readyFor === mine) return;
  readyFor = mine;
  const parts = phrases.flatMap((p) => forSpeech(p).pieces.map((x) => x.say));
  const step = (i: number): void => {
    if (readyFor !== mine || i >= parts.length) return;
    const e = engine();
    if (!e || utter || listening || wakeCapture || decoding) { setTimeout(() => step(i), 1_500); return; }
    synth(parts[i]!, e).then(() => setTimeout(() => step(i + 1), 400), () => undefined);
  };
  setTimeout(() => step(0), 4_000);
}
async function synthNew(text: string, e: { useVosk: boolean; useSupertonic: boolean; sp: Speaker | null }): Promise<Synth> {`],
  // --- The end of a phrase
  [`!decoding && !preview.busy && !punctPending.size && pauseMs >= 800 && useV3() && punctWorker &&
      segments.length === 1 && turnPieces === 1 && segments[0]!.length < SAMPLE_RATE * 5.9) {`,
    `!decoding && !preview.busy && !punctPending.size && pauseMs >= 800 && canHear() &&
      segments.length === 1 && segments[0]!.length < SAMPLE_RATE * 5.9) {`],
  [`  turnPieces += segments.length;`,`  turnPieces += segments.length;\n  if (now && preview.draft) preview.clear(); // the person goes on: that draft was not the whole phrase`],
  [`    punctWorker.postMessage({ t:'rec', n, samples:segments[0] });`,`    if (useV3() && punctWorker) punctWorker.postMessage({ t:'rec', n, samples:segments[0] });
    else { const r = rec()?.recognize(segments[0]!); if (preview.finish(n, r?.text ?? '', r?.ms ?? 0)) scheduleQuick(); }`],
  [`if (!d || lang !== 'ru' || pauseMs >= 3_000`,`if (!d || pauseMs >= 3_000`],
  [`  const phrase = finishPhrase(d.text, 'ru');\n  const need = quickPause(phrase);`,`  const phrase = lang === 'ru' ? finishPhrase(d.text, 'ru') : d.text;\n  const need = quickPause(phrase, originalQuickPause);`],
  [`lastFastSpeechAt !== spokeAt || turnPieces !== 1 || decoding`,`lastFastSpeechAt !== spokeAt || decoding`],
  [`    const silence = Date.now() - spokeAt + 350;\n    preview.clear();`,`    const silence = Date.now() - spokeAt + 350;\n    preview.clear();
    const whole = turnPieces === 1 ? [] : segmenter!.flush();
    segmenter?.reset(); // after a flush the detector still thinks it is inside of the speech and gives a broken piece
    if (whole.length) { // short pauses inside: the draft is only the last part, so hear the whole of it
      const all = new Float32Array(whole.reduce((n, p) => n + p.length, 0));
      let at = 0; for (const p of whole) { all.set(p, at); at += p.length; }
      if (vadSpeaking) { vadSpeaking = false; send({ t: 'vad', speaking: false }); }
      finishHeard(all);
      return;
    }`],
  // "Yes?" after the name makes the character deaf while it sounds and drops what was said. The detector has just been reset and
  // knows nothing of the speech yet: the silence is counted from here, otherwise "Ywon, what time is it" loses its question
  [`if (fastSpeaking || Date.now() - lastFastSpeechAt < 300) return;`,`if (fastSpeaking || Date.now() - Math.max(lastFastSpeechAt, t0) < 600) return;`],
  // The recogniser with punctuation is a separate thread. If it keeps silent, the ordinary one hears the phrase: nothing is lost
  [`      else punctPending.set(early.n,{id,audioMs,seg});`,`      else { punctPending.set(early.n,{id,audioMs,seg}); late(early.n); }`],
  [`    punctPending.set(n, { id, audioMs, seg, ...(clip ? { clip } : {}) });`,`    punctPending.set(n, { id, audioMs, seg, ...(clip ? { clip } : {}) }); late(n);`],
  [`function recognizeAndSend(`,`function late(n: number): void {
  setTimeout(() => {
    const p = punctPending.get(n);
    if (!p || !recognizers.ru) return;
    punctPending.delete(n); preview.fail(n);
    const r = recognizers.ru.recognize(p.seg);
    sendText(p, finishPhrase(r.text, 'ru'), r.ms, p.seg);
  }, 2_500);
}
function recognizeAndSend(`],
  // --- The clock: how long ago the person fell silent
  [`  else send({ t: 'heard', id: p.id, text, sttMs, audioMs: p.audioMs });`,`  else send({ t: 'heard', id: p.id, text, sttMs, audioMs: p.audioMs, sinceMs: lastFastSpeechAt ? Date.now() - lastFastSpeechAt + 350 : 0 });`],
];
// The Vosk voice: half of the work for the same words, and no reading of the whole dictionary (voice-fast.mjs)
const VOSK=[
  [`    const modelP = ort.InferenceSession.create(existsSync(sim) ? sim : join(modelDir, 'model.onnx'), { ...opts, ...MAIN_SESSION_OPTS })`,
    `    const modelP = fastVoice(existsSync(sim) ? sim : join(modelDir, 'model.onnx'), process.argv[3], ort, { ...opts, ...MAIN_SESSION_OPTS }, log)
      .then((f: any): Promise<Session> => f.session ?? ort.InferenceSession.create(f.path, f.options))`],
  [`    const dic = parseDictionary(readFileSync(join(modelDir, 'dictionary'), 'utf8'));`,
    `    const words = readFileSync(join(modelDir, 'dictionary'));\n    const dic = (Dictionary.from(words) ?? parseDictionary(words.toString('utf8'))) as Map<string, string>;`],
];
const CLIENT=[[`fork(workerScript, [modelDir], {`,`fork(workerScript, [modelDir, process.env.COUNCIL_VOICE_CACHE ?? ''], {`]];
const council={name:'council',setup(b){
  b.onResolve({filter:/^council-/},a=>({path:join(__dirname,a.path.slice(8)+'.mjs')}));
  const change=(filter,places,head)=>b.onLoad({filter},a=>patched(a.path,places,head));
  change(/[\\/]main[\\/]voice-entry\.ts$/,VOICE,`import {quickPause as originalQuickPause} from '${pkg('core').replaceAll('\\','/')}/src/voice-quick.ts';\n`);
  change(/[\\/]vosk-onnx\.ts$/,VOSK,`import {fastVoice, Dictionary} from 'council-voice-fast';\n`);
  change(/[\\/]vosk-onnx-client\.ts$/,CLIENT,'');
}};
// The same rule for the programs of a Mac: there a click on a row may open or start something
const CLICKS=[[`const CLICK_ASK = new Set(['chrome',`,`const CLICK_ASK = new Set(['safari', 'arc', 'dock', 'spotlight', 'controlcenter', 'chrome',`]];
// Closed in the middle of a request: the pipe breaks, and an error nobody listens to stops the whole program
const PIPE=[[`p.stderr.on('data', () => {});`,`p.stderr.on('data', () => {}); p.stdin.on('error', () => {});`]];
const clicks={name:'clicks',setup(b){b.onLoad({filter:/[\\/]protected\.ts$/},a=>patched(a.path,CLICKS));
  b.onLoad({filter:/[\\/]core[\\/]src[\\/]hands\.ts$/},a=>patched(a.path,PIPE))}};
const core=pkg('core').replaceAll('\\','/')+'/src/',guard=pkg('guard').replaceAll('\\','/')+'/src/';
(async()=>{
await build({entryPoints:windows.map(n=>join(src,'renderer',n,n+'.ts')),outdir:out,entryNames:'[name]',
  chunkNames:'shared-[hash]',splitting:true,bundle:true,minify:true,platform:'browser',format:'esm',legalComments:'inline',
  plugins:[{name:'frames',setup(b){b.onLoad({filter:/[\\/]overlay[\\/]overlay\.ts$/},a=>patched(a.path,OVERLAY))}}]});
for(const [entry,name] of [[join(src,'main/voice-entry.ts'),'voice'],[join(src,'main/wake-worker.ts'),'wake-worker'],
  [join(src,'main/stt-worker.ts'),'stt-worker'],[join(src,'main/unpack-worker.ts'),'unpack-worker'],
  [join(pkg('voice'),'src/vosk-onnx-worker.ts'),'vosk-worker'],[join(pkg('voice'),'src/supertonic-worker.ts'),'supertonic-worker']])
  await build({...node,plugins:/^(voice|vosk-worker)$/.test(name)?[council,pure]:[pure],entryPoints:[entry],outfile:join(out,name+'.cjs')});
await build({...node,plugins:[clicks,...(node.plugins??[])],outfile:join(out,'pc-core.cjs'),stdin:{resolveDir:join(root,'src/main'),loader:'ts',contents:`
export {route} from '${core}router.ts';
export {folderPath} from '${core}quick-commands.ts';
export {HandsClient} from '${core}hands.ts';
export {computerActions,prepareComputer,telegramWindow} from '${core}computer.ts';
export {describeAction} from '${guard}describe.ts';
export {parseAgentArgs,appQueryVariants,cleanAppName,windowMatches,wakeReplies} from '@ywon/shared';
`}});
await build({...node,outfile:join(out,'catalog.tmp.cjs'),stdin:{resolveDir:join(root,'src/main'),loader:'ts',contents:
  `export {VOICE_MODEL_CATALOG,MODEL_CATALOG,GLOW_PRESETS} from '@ywon/shared';`}});
// Small rules shared by the voice and the look: what can speak now, what to answer to the name, colours
await build({...node,outfile:join(out,'rules.cjs'),stdin:{resolveDir:join(root,'src/main'),loader:'ts',contents:
  `export {ttsStateOf,canSpeak,wakeReplies,cleanReply,glowHex,PTT_VK} from '@ywon/shared';`}});
const catalog=require(join(out,'catalog.tmp.cjs'));
fs.rmSync(join(out,'catalog.tmp.cjs'));
fs.writeFileSync(join(out,'packs.json'),JSON.stringify({voice:catalog.VOICE_MODEL_CATALOG,brain:catalog.MODEL_CATALOG,glow:catalog.GLOW_PRESETS},null,1).replaceAll('docs/LICENSES.md','THIRD_PARTY_LICENSES.md')+'\n');
})();
// Computer control and push-to-talk: C# sources and the programs built from them by the original project
const hands=join(__dirname,'hands');
fs.mkdirSync(hands,{recursive:true});
// Alt lifts the ban of Windows on taking the front. Pressed alone it also opens the menu of a window that is already there, and the menu
// swallows the shortcut that follows. So a window in front is left alone, and otherwise a key that means nothing goes together with Alt
const ALT='keybd_event(0x12, 0, 0, UIntPtr.Zero); keybd_event(0xE8, 0, 0, UIntPtr.Zero); keybd_event(0xE8, 0, 2, UIntPtr.Zero); keybd_event(0x12, 0, 2, UIntPtr.Zero);';
const CS={
  'Screen.cs':[[`        keybd_event(0x12, 0, 0, UIntPtr.Zero); keybd_event(0x12, 0, 2, UIntPtr.Zero);
        SetForegroundWindow(h);`,`        if (GetForegroundWindow() == h) return;
        ${ALT}
        SetForegroundWindow(h);`]],
  'Hands.cs':[[`        keybd_event(VK_MENU, 0, 0, UIntPtr.Zero);
        keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
        bool ok = SetForegroundWindow(h);`,`        bool ok = GetForegroundWindow() == h;
        if (!ok) { ${ALT} ok = SetForegroundWindow(h); }`]],
};
for(const d of ['hands','keys'])if(fs.existsSync(join(src,d)))for(const f of fs.readdirSync(join(src,d)).filter(f=>f.endsWith('.cs')))
  fs.writeFileSync(join(hands,f),CS[f]?patched(join(src,d,f),CS[f]).contents:fs.readFileSync(join(src,d,f)));
fs.copyFileSync(join(root,'dist','ywon-keys.exe'),join(hands,'ywon-keys.exe'));
// The compiler and everything it needs are a part of Windows. The list is from build.mjs of the original
const net=join(process.env.WINDIR,'Microsoft.NET','Framework64','v4.0.30319'),meta=join(process.env.WINDIR,'System32','WinMetadata');
execFileSync(join(net,'csc.exe'),['-nologo','-optimize+','-target:exe','-lib:'+join(net,'WPF'),
  ...['System.Web.Extensions','System.Drawing','System.Windows.Forms','System.Runtime','System.Runtime.WindowsRuntime','UIAutomationClient','UIAutomationTypes','WindowsBase'].map(n=>`-r:${n}.dll`),
  ...['Foundation','Media','Graphics','Storage','Globalization'].map(n=>'-r:'+join(meta,`Windows.${n}.winmd`)),
  '-out:'+join(hands,'ywon-hands.exe'),...['Hands','Screen','Area','Remote','Telegram'].map(n=>join(hands,n+'.cs'))],{stdio:'inherit'});
