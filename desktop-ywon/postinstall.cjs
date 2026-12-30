// Downloads Electron and drops native binaries that this computer never loads (other systems, GPU builds of llama.cpp).
const fs=require('node:fs');
const {join}=require('node:path');
const {execFileSync}=require('node:child_process');
const modules=join(__dirname,'node_modules');
execFileSync(process.execPath,[join(modules,'electron','install.js')],{stdio:'inherit'});
const drop=p=>fs.rmSync(p,{recursive:true,force:true});
const own=`${process.platform==='win32'?'win':process.platform==='darwin'?'mac':'linux'}-${process.arch}`;
const llama=join(modules,'@node-llama-cpp');
for(const d of fs.existsSync(llama)?fs.readdirSync(llama):[])if(d!==own&&!(process.platform==='darwin'&&d.startsWith(own)))drop(join(llama,d));
const ort=join(modules,'onnxruntime-node','bin');
for(const v of fs.existsSync(ort)?fs.readdirSync(ort):[]){
  for(const os of fs.readdirSync(join(ort,v)))if(os!==process.platform)drop(join(ort,v,os));
    else for(const arch of fs.readdirSync(join(ort,v,os)))if(arch!==process.arch)drop(join(ort,v,os,arch));
}
