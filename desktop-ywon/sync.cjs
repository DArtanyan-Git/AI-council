const {join,resolve}=require('node:path');
const fs=require('node:fs');
const root=resolve(process.argv[2],'apps/desktop');
const {buildSync}=require(join(root,'node_modules/esbuild'));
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
