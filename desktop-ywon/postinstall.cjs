// Downloads Electron and drops native binaries that this computer never loads (other systems, GPU builds of llama.cpp).
const fs=require('node:fs');
const {join}=require('node:path');
const {execFileSync}=require('node:child_process');
const modules=join(__dirname,'node_modules');
execFileSync(process.execPath,[join(modules,'electron','install.js')],{stdio:'inherit'});
// The Mac asks for the microphone, the screen and the keys by the name of the program, so it has to be ours and to say why
if(process.platform==='darwin'){
  const bundle=join(modules,'electron','dist','Electron.app'),plist=join(bundle,'Contents','Info.plist');
  const tool=(name,...args)=>execFileSync('/usr/bin/'+name,args,{stdio:'inherit'});
  for(const [key,value] of Object.entries({CFBundleName:'AI Council',CFBundleDisplayName:'AI Council',CFBundleIdentifier:'io.github.ai-council.shell',
    NSMicrophoneUsageDescription:'Ювон слушает команды и речь. Звук обрабатывается на этом компьютере. / Ywon listens to your commands. The sound stays on this computer.'}))
    tool('plutil','-replace',key,'-string',value,plist);
  fs.copyFileSync(join(__dirname,'..','desktop-tauri','src-tauri','icons','icon.icns'),join(bundle,'Contents','Resources','electron.icns'));
  tool('codesign','--force','--deep','--sign','-',bundle);
  // The hands of the character (hands/mac). On Windows they lie ready next to the sources
  const folder=join(__dirname,'hands','mac'),out=join(__dirname,'hands','ywon-hands');
  try{
    tool('xcrun','swiftc','-O','-swift-version','5','-target',(process.arch==='arm64'?'arm64':'x86_64')+'-apple-macos12.0','-o',out,
      ...fs.readdirSync(folder).filter(n=>n.endsWith('.swift')).map(n=>join(folder,n)));
    tool('codesign','--force','--sign','-','--identifier','io.github.ai-council.hands',out);
  }catch(e){
    if(process.env.CI)throw e;
    console.warn('The character will not control this Mac: install the tools with xcode-select --install and repeat npm ci');
  }
}
const drop=p=>fs.rmSync(p,{recursive:true,force:true});
const own=`${process.platform==='win32'?'win':process.platform==='darwin'?'mac':'linux'}-${process.arch}`;
const llama=join(modules,'@node-llama-cpp');
// The graphics build works on any card through Vulkan. CUDA would add 176 MB for the same answer
const keep=new Set([own,own+'-vulkan']);
for(const d of fs.existsSync(llama)?fs.readdirSync(llama):[])if(!keep.has(d)&&!(process.platform==='darwin'&&d.startsWith(own)))drop(join(llama,d));
const ort=join(modules,'onnxruntime-node','bin');
for(const v of fs.existsSync(ort)?fs.readdirSync(ort):[]){
  for(const os of fs.readdirSync(join(ort,v)))if(os!==process.platform)drop(join(ort,v,os));
    else for(const arch of fs.readdirSync(join(ort,v,os)))if(arch!==process.arch)drop(join(ort,v,os,arch));
}
// onnxruntime asks Windows for the names of the video cards when it starts. Windows looks them up in the text file of the
// driver, and for the 12 MB file of NVIDIA that takes 33 seconds of processor time, in each process that hears or speaks.
// Nothing here runs on a card through onnxruntime, so the question goes to a neighbour function that has no such answer.
const ASK='SetupDiGetDeviceRegistryPropertyW\0',QUIET='SetupDiGetDeviceInstanceIdW\0'.padEnd(ASK.length,'\0');
function quicken(dir){
  for(const e of fs.readdirSync(dir,{withFileTypes:true})){
    const path=join(dir,e.name);
    if(e.isDirectory())quicken(path);
    else if(e.name==='onnxruntime.dll'){
      const dll=fs.readFileSync(path),at=dll.indexOf(ASK);
      if(at<0||dll.indexOf(ASK,at+1)>=0){if(dll.indexOf(QUIET)<0)console.warn('onnxruntime has changed, hearing may start slowly: '+path);continue}
      dll.write(QUIET,at,'latin1');
      fs.writeFileSync(path,dll);
    }
  }
}
if(process.platform==='win32')for(const m of ['sherpa-onnx-win-x64','onnxruntime-node'])if(fs.existsSync(join(modules,m)))quicken(join(modules,m));
