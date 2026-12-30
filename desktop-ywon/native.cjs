// The small programs that touch the computer: C# on Windows (hands/*.cs), Swift on a Mac (hands/mac). The same questions and answers.
const {join}=require('node:path');
const fs=require('node:fs');
const own=name=>{const path=join(__dirname,'hands',name);return fs.existsSync(path)?path:null};
const mac=process.platform==='darwin',windows=process.platform==='win32';
const hands=windows?own('ywon-hands.exe'):mac?own('ywon-hands'):null;
// Push-to-talk: the program and its arguments for a key (a code of Windows, both know them)
const keys=windows?own('ywon-keys.exe'):hands;
module.exports={mac,windows,hands,keys,keyArgs:code=>mac?['--keys',String(code)]:[String(code)]};
