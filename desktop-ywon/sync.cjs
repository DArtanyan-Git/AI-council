const {join,resolve}=require('node:path');
const fs=require('node:fs');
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
buildSync({entryPoints:windows.map(n=>join(src,'renderer',n,n+'.ts')),outdir:out,entryNames:'[name]',
  chunkNames:'shared-[hash]',splitting:true,bundle:true,minify:true,platform:'browser',format:'esm',legalComments:'inline'});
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
const core=pkg('core').replaceAll('\\','/')+'/src/',guard=pkg('guard').replaceAll('\\','/')+'/src/';
(async()=>{
for(const [entry,name] of [[join(src,'main/voice-entry.ts'),'voice'],[join(src,'main/wake-worker.ts'),'wake-worker'],
  [join(src,'main/stt-worker.ts'),'stt-worker'],[join(src,'main/unpack-worker.ts'),'unpack-worker'],
  [join(pkg('voice'),'src/vosk-onnx-worker.ts'),'vosk-worker'],[join(pkg('voice'),'src/supertonic-worker.ts'),'supertonic-worker']])
  await build({...node,entryPoints:[entry],outfile:join(out,name+'.cjs')});
await build({...node,outfile:join(out,'pc-core.cjs'),stdin:{resolveDir:join(root,'src/main'),loader:'ts',contents:`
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
for(const d of ['hands','keys'])if(fs.existsSync(join(src,d)))for(const f of fs.readdirSync(join(src,d)).filter(f=>f.endsWith('.cs')))fs.copyFileSync(join(src,d,f),join(hands,f));
for(const f of ['ywon-hands.exe','ywon-keys.exe'])fs.copyFileSync(join(root,'dist',f),join(hands,f));
