// What the page of AI Council gets when it runs in its own window: the hearing and the voice of the character.
const {contextBridge,ipcRenderer}=require('electron');
contextBridge.exposeInMainWorld('councilShell',{
  voice:()=>ipcRenderer.invoke('shell:voice'),
  say:text=>ipcRenderer.invoke('shell:say',String(text)),
  dictate:()=>ipcRenderer.invoke('shell:dictate'),
  onDictation(fn){
    const listener=(_,state)=>fn(state);
    ipcRenderer.on('shell:dictation',listener);
    return ()=>ipcRenderer.off('shell:dictation',listener);
  },
});
