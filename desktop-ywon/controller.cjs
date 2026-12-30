const {contextBridge,ipcRenderer}=require('electron');
contextBridge.exposeInMainWorld('councilDesktop',{
  send: (kind,data)=>ipcRenderer.send('council:event',kind,data),
  onAction: fn=>ipcRenderer.on('council:action',(_,kind,data)=>fn(kind,data))
});
