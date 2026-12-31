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
  [`  let demo = false;\n`,`  let demo = false;\n  const weak = navigator.hardwareConcurrency <= 4;\n`],
  ['(p.x + 7).toFixed(2)}px, ${(p.y - 7)','(p.x + 5).toFixed(2)}px, ${(p.y - 3)']];
// The ring of the open microphone is less than a half of the original one: at a small size it was as large as an ear
const mic=(size,pulse)=>[[`width: ${size}px; height: ${size}px; border-radius: 50%; background: #ff5d6c;`,`width: 6px; height: 6px; border-radius: 50%; background: #ff5d6c;`],
  [`box-shadow: 0 0 0 3px rgba(255,93,108,.25)`,`box-shadow: 0 0 0 1.5px rgba(255,93,108,.25)`],[`border: 2.5px solid #ff5d6c`,`border: 1.5px solid #ff5d6c`],
  [`box-shadow: 0 0 0 ${pulse}px`,`box-shadow: 0 0 0 3.5px`]];
const MIC={overlay:mic(14,8),reactor:mic(12,7)};
function patched(file,places,head=''){
  let code=fs.readFileSync(file,'utf8').replaceAll('\r\n','\n');
  for(const [from,to] of places){
    if(code.split(from).length!==2)throw new Error(file+' has changed, look at: '+from.slice(0,90));
    code=code.replace(from,()=>to);
  }
  return {contents:head+code,loader:'ts',resolveDir:resolve(file,'..')};
}
for(const n of windows){
  fs.writeFileSync(join(out,n+'.html'),patched(join(src,'renderer',n,n+'.html'),MIC[n]??[]).contents);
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
  }, 2_500 + (punctPending.get(n)?.audioMs ?? 0) / 2);
}
function recognizeAndSend(`],
  // --- Nothing that was said gets lost. An unfinished phrase ("открой мне на") waited for its end and was thrown away together with
  // the whole request, when the end did not come. After 3.5 seconds of silence it goes on as it is
  [`function sendText(p:`,`let lastCall: string | null = null, more: ReturnType<typeof setInterval> | null = null;
function clearMore(): void { if (more) { clearInterval(more); more = null; } }
function waitMore(id: string): void {
  clearMore();
  const since = Date.now();
  more = setInterval(() => {
    if (turnId !== id || !listening || listening.id !== id) { clearMore(); return; }
    if (fastSpeaking || vadSpeaking || decoding || Date.now() - Math.max(lastFastSpeechAt, since - 1_500) < 3_500) return;
    if (turn.waiting) endWith(id); else clearMore();
  }, 200);
}
function endWith(id: string): void {
  const text = turn.soFar;
  clearMore(); lastCall = null; decoding = null; continued.length = 0;
  turn.begin(null); turnId = null;
  setListening(false, null);
  send({ t: 'heard', id, text: text && normalizeSttText(text, lang), sttMs: 0, audioMs: 0 });
}
/** The shell waits no longer: whatever has been said by now is the phrase. */
function finishTurn(id: string): void {
  if (decoding === id || [...punctPending.values()].some((p) => p.id === id)) { lastCall = id; return; }
  if (!listening || listening.id !== id || !segmenter) { send({ t: 'heard', id, text: '', sttMs: 0, audioMs: 0 }); return; }
  const parts = segmenter.flush();
  segmenter.reset();
  if (!parts.length) { endWith(id); return; }
  const all = new Float32Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0; for (const p of parts) { all.set(p, at); at += p.length; }
  lastCall = id;
  finishHeard(all);
}
function sendText(p:`],
  [`    if (result.wait || !text) {\n      if (!held)`,`    if (lastCall === p.id && (result.wait || !text)) { endWith(p.id); return; }\n    if (result.wait || !text) {\n      waitMore(p.id);\n      if (!held)`],
  [`    case 'listen':\n`,`    case 'finish':\n      finishTurn(m.id);\n      break;\n    case 'barge':\n      bargeOn = m.on;\n      break;
    case 'thinking':\n      thinkingUntil = Date.now() + m.ms;\n      break;\n    case 'listen':\n      lastCall = null; clearMore();\n`],
  // --- The person speaks over the answer, without the name. The microphone hears the character too, although Chromium takes its
  // voice away: so a short piece is recognised, and only words that the character is not saying itself stop it
  [`function onFastAudio(samples: Float32Array): void {`,`let bargeOn = false, thinkingUntil = 0, over: Float32Array[] = [], overSize = 0, overFrom = 0, overNext = 0, overFor = '', overMisses = 0;
const bare = (text: string) => text.toLowerCase().replaceAll('ё', 'е').replace(/[^\\p{L}\\d ]+/gu, ' ').split(/\\s+/).filter(Boolean);
const NOD = new Set('да ага угу ну так хорошо понятно ясно окей ок спасибо мм эм э yes yeah ok okay uh mm right thanks'.split(' '));
const HOLD_ON = /^(?:подожди|погоди|постой|стой|нет|неправильно|секунду|минуту|wait|no|hold)$/;
/** Whose words are these? A word cut in half ("ленном") is still a word of the character. */
function saidOver(text: string): 'person' | 'own' | '' {
  const own = [...(utter ? [...utter.parts, ...utter.raw] : []), 'сейчас секунду минутку момент'].flatMap(bare), starts = new Set(own.filter((w) => w.length > 2).map((w) => w.slice(0, 3))), all = own.join(' ');
  const words = bare(text).filter((w) => !NOD.has(w) && w.length > 2), fresh = words.filter((w) => !starts.has(w.slice(0, 3)) && !all.includes(w));
  if (words.some((w) => HOLD_ON.test(w) && !own.includes(w)) || fresh.length >= 2 && fresh.length >= words.length * 0.5) return 'person';
  return words.length >= 2 && !fresh.length ? 'own' : '';
}
function listenOver(samples: Float32Array): void {
  const now = Date.now();
  if (!bargeOn || !wakeOn || listening || wakeCapture || !(speaking || now < thinkingUntil) || !canHear()) { over = []; overSize = overFrom = 0; return; }
  if (overFor !== (speaking ?? '')) { overFor = speaking ?? ''; overMisses = 0; }
  over.push(samples.slice()); overSize += samples.length;
  if (!overFrom) {
    while (overSize - over[0]!.length > SAMPLE_RATE * 0.6) overSize -= over.shift()!.length;
    if (!fastSpeaking) return;
    overFrom = overSize; overNext = overFrom + SAMPLE_RATE * 0.5;
    return;
  }
  if (fastSpeaking && overSize < overNext) return;
  const all = new Float32Array(overSize);
  let at = 0; for (const p of over) { all.set(p, at); at += p.length; }
  overNext = overSize + SAMPLE_RATE * (overMisses > 5 ? 1.5 : 0.5);
  const text = rec()?.recognize(all).text ?? '', whose = saidOver(text);
  if (process.env.COUNCIL_SMOKE === '1') send({ t: 'over', text, whose });
  if (whose !== 'person') {
    if (whose === 'own') { // its own words do not belong to the phrase of the person that may have begun right now
      while (overSize - over[0]!.length > SAMPLE_RATE) overSize -= over.shift()!.length;
      overNext = overSize + SAMPLE_RATE * 0.5;
    }
    if (!fastSpeaking || overSize > SAMPLE_RATE * 5) { overFrom = 0; overMisses++; }
    return;
  }
  over = []; overSize = overFrom = 0;
  followup = null; attention.clear(); replyExpected = null; backgroundMisses = 0; thinkingUntil = 0;
  if (utter) interruptSpeech();
  if (ackPlaying) { ackPlaying = false; toAudio({ t: 'stop-play' }); }
  wakeCapture = { until: now + WAKE_CAPTURE_MS, segs: [] };
  segmenter?.reset(); fastVad?.reset(); fastSpeaking = false; turnPieces = 0;
  preRoll.clear(); spotter?.postMessage({ t: 'reset' });
  if (fastVad) { const fed = feedWakeAudio(fastVad, all); fastSpeaking = fed.speaking; turnPieces = fed.segments.length; lastFastSpeechAt = now; }
  if (segmenter) { const { segments } = feedWakeAudio(segmenter, all.subarray(0, all.length - samples.length)); if (segments[0]) wakeCapture.segs.push(segments[0]); }
  send({ t: 'wake-heard', over: true });
}
function onFastAudio(samples: Float32Array): void {`],
  [`  if (now) lastFastSpeechAt = Date.now();\n`,`  if (now) lastFastSpeechAt = Date.now();\n  listenOver(samples);\n`],
  // "Подожди" only stops the speech. What the person says next belongs to the same request
  [`listening || wakeCapture) return;\n    interruptSpeech();`,`listening || wakeCapture) return;\n    if (bargeOn) thinkingUntil = Date.now() + 5_000;\n    interruptSpeech();`],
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
// The words of a request that is not finished yet can be asked for, a correction inside of a long phrase does not erase it
// ("...завтра, точнее послезавтра, и ещё"), and a very long phrase is not dropped
const TURN=[
  [`  get waiting() { return !!this.draft; }`,`  private undo = false;\n  get waiting() { return !!this.draft; }\n  get soFar() { return this.undo ? '' : this.draft; }`],
  [`    const part = raw.trim();\n`,`    const part = raw.trim();\n    this.undo = false;\n`],
  [`    if (continuing) {\n`,`    if (text.length > 1700) { this.begin(null); return { wait:false, text }; }\n    if (continuing) {\n`],
  [`      if (!next || !/^`,`      if (!next) { this.draft = text.replace(/[\\s,.?!…]+$/,''); this.undo = true; return { wait:true, text:'' }; }\n      const command = /^`],
  [`(?= |$)/i.test(next)) {\n        this.draft = '';\n        return { wait:true, text:'' };\n      }\n      text = next;`,`(?= |$)/i.test(next);\n      if (command) text = next; // the rest is understood by whoever answers`],
];
const CLIENT=[[`fork(workerScript, [modelDir], {`,`fork(workerScript, [modelDir, process.env.COUNCIL_VOICE_CACHE ?? ''], {`]];
const council={name:'council',setup(b){
  b.onResolve({filter:/^council-/},a=>({path:join(__dirname,a.path.slice(8)+'.mjs')}));
  const change=(filter,places,head)=>b.onLoad({filter},a=>patched(a.path,places,head));
  change(/[\\/]main[\\/]voice-entry\.ts$/,VOICE,`import {quickPause as originalQuickPause} from '${pkg('core').replaceAll('\\','/')}/src/voice-quick.ts';\n`);
  change(/[\\/]attention\.ts$/,TURN,'');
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
// The same sources: the programs stay as they are. They may be running now, and a new build differs in its bytes only
let fresh=!fs.existsSync(join(hands,'ywon-hands.exe'));
const lf=b=>b.toString('latin1').replaceAll('\r\n','\n');
function put(name,data){
  const file=join(hands,name);
  if(fs.existsSync(file)&&(name.endsWith('.cs')?lf(fs.readFileSync(file))===lf(data):fs.readFileSync(file).equals(data)))return;
  fs.writeFileSync(file,data);
  if(name.endsWith('.cs'))fresh=true;
}
for(const d of ['hands','keys'])if(fs.existsSync(join(src,d)))for(const f of fs.readdirSync(join(src,d)).filter(f=>f.endsWith('.cs')))
  put(f,Buffer.from(CS[f]?patched(join(src,d,f),CS[f]).contents:fs.readFileSync(join(src,d,f))));
put('ywon-keys.exe',fs.readFileSync(join(root,'dist','ywon-keys.exe')));
// The compiler and everything it needs are a part of Windows. The list is from build.mjs of the original
const net=join(process.env.WINDIR,'Microsoft.NET','Framework64','v4.0.30319'),meta=join(process.env.WINDIR,'System32','WinMetadata');
if(fresh)execFileSync(join(net,'csc.exe'),['-nologo','-optimize+','-target:exe','-lib:'+join(net,'WPF'),
  ...['System.Web.Extensions','System.Drawing','System.Windows.Forms','System.Runtime','System.Runtime.WindowsRuntime','UIAutomationClient','UIAutomationTypes','WindowsBase'].map(n=>`-r:${n}.dll`),
  ...['Foundation','Media','Graphics','Storage','Globalization'].map(n=>'-r:'+join(meta,`Windows.${n}.winmd`)),
  '-out:'+join(hands,'ywon-hands.exe'),...['Hands','Screen','Area','Remote','Telegram'].map(n=>join(hands,n+'.cs'))],{stdio:'inherit'});
