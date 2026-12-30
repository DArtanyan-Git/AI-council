const {app,BrowserWindow,ipcMain,Menu,protocol,screen}=require('electron');
const {join}=require('node:path');

const fs=require('node:fs');
const {QuickBar}=require('./vendor/quickbar-window.cjs');
const {ConfirmCards}=require('./vendor/confirm-card.cjs');
const {computePlacement,clampInto}=require('./vendor/placement.cjs');
const vendor=join(__dirname,'vendor');
const assets=join(__dirname,'..','characters','ywon_original');
const profile=process.env.COUNCIL_YWON_PROFILE;
fs.mkdirSync(profile,{recursive:true});
app.setPath('userData',profile);
protocol.registerSchemesAsPrivileged([{scheme:'ywon',privileges:{standard:true,secure:true,supportFetchAPI:true}}]);
const configFile=join(profile,'view.json');
let settings={mode:'character',size:'medium',placement:'corner',corner:'bottom-right',characterId:'ywon',
  bubbleShow:true,bubbleChat:false,lookAtCursor:true,quickBar:true};
try{Object.assign(settings,JSON.parse(fs.readFileSync(configFile,'utf8')))}catch{}
let overlay,bubble,controller,quick,cards,drag,hit=false,composing=false,hover=false;
let state='idle',height=140,memo={history:[],draft:''},locale='ru',lastActivity=Date.now();
const pending=new Map();
const preload=n=>join(vendor,'preload-'+n+'.cjs');
const area=o=>screen.getDisplayMatching(o).workArea;
const anchor=()=>overlay && !overlay.isDestroyed()?overlay.getBounds():null;
const send=(w,...args)=>{if(w&&!w.isDestroyed())w.webContents.send(...args)};
const action=(...args)=>send(controller,'council:action',...args);
const event=ev=>send(overlay,'ywon:event',ev);
function lock(w){
  w.webContents.setWindowOpenHandler(()=>({action:'deny'}));
  w.webContents.on('will-navigate',e=>e.preventDefault());
  w.webContents.on('preload-error',(_,file,error)=>console.error(file,error.message));
  w.webContents.on('console-message',d=>{if(d.level==='error')console.error(d.message)});
}
function floating(n,width,h){
  const w=new BrowserWindow({width,height:h,transparent:true,frame:false,resizable:false,skipTaskbar:true,
    alwaysOnTop:true,hasShadow:false,focusable:false,show:false,backgroundColor:'#00000000',
    webPreferences:{preload:preload(n),contextIsolation:true,sandbox:true,nodeIntegration:false,backgroundThrottling:false}});
  lock(w);
  w.setAlwaysOnTop(true,'screen-saver');
  w.setIgnoreMouseEvents(true,{forward:true});
  return w;
}
function position(){
  const point=settings.freePos;
  const display=point?screen.getDisplayNearestPoint(point):screen.getPrimaryDisplay();
  const {effective,...bounds}=computePlacement({settings,workArea:display.workArea});
  return bounds;
}
function place(){
  const o=anchor(); if(!o)return;
  quick.place(); cards.place();
  const wa=area(o),width=Math.min(320,wa.width);
  const left=o.x+Math.round(o.width*.22)-width;
  const side=left>=wa.x?'left':'right';
  const x=side==='left'?left:o.x+Math.round(o.width*.78);
  bubble.setBounds(clampInto({x,y:o.y+Math.round(o.height*.3)-height,width,height},wa));
  send(bubble,'bubble:side',side);
}
function showCharacter(){
  drag=null;hit=false;
  const old=overlay,bounds=position();
  overlay=floating('overlay',bounds.width,bounds.height);
  overlay.setBounds(bounds);
  quick.setAnchors(null);
  old?.destroy();
  const w=overlay;
  w.webContents.once('did-finish-load',()=>{if(w===overlay){w.showInactive();place()}});
  w.loadURL('ywon://app/'+(settings.mode==='reactor'?'reactor':'overlay')+'.html');
}
function change(patch){
  Object.assign(settings,patch);
  fs.writeFileSync(configFile,JSON.stringify(settings));
  if(patch.size||patch.mode)showCharacter();
  else{
    if(patch.placement)overlay.setBounds(position());
    event({type:'settings',settings});
    if(!settings.bubbleShow&&!composing)bubble.hide();
    place();
  }
}
function compose(){
  composing=true;
  bubble.setFocusable(true);bubble.setIgnoreMouseEvents(false);
  send(bubble,'bubble:compose',true);place();bubble.show();bubble.focus();
}
function menu(w,at,viewOnly=false){
  const radio=(label,key,value)=>({label,type:'radio',checked:settings[key]===value,click:()=>change({[key]:value})});
  const check=(label,key)=>({label,type:'checkbox',checked:settings[key],click:()=>change({[key]:!settings[key]})});
  const items=[radio('Персонаж','mode','character'),radio('Реактор — только знак Y','mode','reactor'),
    {type:'separator'},radio('Маленький','size','small'),radio('Средний','size','medium'),radio('Большой','size','large')];
  if(!viewOnly)items.push({type:'separator'},{label:'Открыть AI Council',click:()=>action('home')},
    {label:'Написать YouWon…',click:compose},check('Показывать облачко','bubbleShow'),check('Показывать кнопку меню','quickBar'),
    check('Следить за курсором','lookAtCursor'),{label:'Вернуть в угол',click:()=>change({placement:'corner',freePos:null})},
    {label:'Стоп',click:()=>action('stop')},{label:'Скрыть до следующего запуска',click:()=>app.quit()});
  Menu.buildFromTemplate(items).popup({window:w,...at});
}
function interact(){bubble.setFocusable(composing);bubble.setIgnoreMouseEvents(!composing&&!hover,{forward:true})}
function applyHit(){overlay.setIgnoreMouseEvents(!hit&&!drag,{forward:true})}
function finishDrag(){
  if(!drag)return;
  const c=screen.getCursorScreenPoint(),start=drag;
  drag=null;applyHit();
  if(Math.hypot(c.x-start.x,c.y-start.y)>4){
    const b=anchor();
    change({placement:'free',freePos:{x:b.x,y:b.y}});
  }else event({type:'char-event',event:'wave'});
}
function cursor(){
  const b=anchor();if(!b)return;
  const c=screen.getCursorScreenPoint();
  if(drag){
    if(Date.now()-drag.time>30000)finishDrag();
    else if(c.x!==drag.last.x||c.y!==drag.last.y){
      drag.last=c;overlay.setBounds({...drag.bounds,x:c.x-drag.dx,y:c.y-drag.dy});place();
    }
  }
  const d=screen.getDisplayMatching(b).bounds;
  send(overlay,'overlay:cursor',{cx:c.x,cy:c.y,bx:b.x,by:b.y,bw:b.width,bh:b.height,dw:d.width,dh:d.height});
  if(state==='idle'&&Date.now()-lastActivity>120000)setState('sleeping');
}
function setState(next){
  state=next;lastActivity=Date.now();
  event({type:'state',state:pending.size?'waiting-confirm':state});
  send(bubble,'bubble:thinking',settings.bubbleShow&&state==='thinking');
}
function notice(text){
  if(!text)return;
  const ev={type:'speech',text,id:String(Date.now()),durationMs:Math.max(2400,text.length*65)};
  if(settings.bubbleShow||composing)send(bubble,'ywon:event',ev);
}
function from(name,window,fn){
  ipcMain.on(name,(e,...args)=>{if(e.sender===window()?.webContents)fn(...args)});
}
function setup(){
  ipcMain.handle('ui:locale',()=>locale);
  ipcMain.handle('ywon:snapshot',()=>({settings,state:pending.size?'waiting-confirm':state,character:null}));
  from('overlay:anchors',()=>overlay,a=>quick.setAnchors(a));
  from('overlay:hit',()=>overlay,h=>{hit=h;applyHit()});
  from('overlay:activity',()=>overlay,()=>{lastActivity=Date.now();if(state==='sleeping')setState('idle')});
  from('overlay:menu',()=>overlay,()=>menu(overlay,{}));
  from('overlay:stats',()=>overlay,s=>{if(s.error){console.error(s.error);if(settings.mode==='character')change({mode:'reactor'})}});
  from('overlay:drag',()=>overlay,phase=>{
    if(phase==='start'&&!drag){
      const c=screen.getCursorScreenPoint(),bounds=anchor();
      drag={...c,time:Date.now(),bounds,last:c,dx:c.x-bounds.x,dy:c.y-bounds.y};applyHit();
    }else if(phase==='end')finishDrag();
  });
  ipcMain.on('quickbar:hover',(e,on)=>{if(quick.isFrom(e.sender.id))quick.setHover(on)});
  ipcMain.on('quickbar:press',(e,id,x,y)=>{if(quick.isFrom(e.sender.id))quick.press(id,{x,y})});
  ipcMain.handle('bubble:memo',()=>memo);
  ipcMain.handle('bubble:chat-state',()=>({on:false}));
  ipcMain.handle('bubble:utter',(e,text)=>{
    if(e.sender!==bubble.webContents||!text.trim()||state==='thinking')return false;
    action('send',text);return true;
  });
  ipcMain.handle('dictate:start',e=>{
    if(e.sender!==bubble.webContents)return {ok:false};
    action('dictate');return {ok:true};
  });
  from('bubble:memo',()=>bubble,m=>Object.assign(memo,m));
  from('bubble:compose',()=>bubble,on=>{composing=on;interact()});
  from('bubble:hover',()=>bubble,on=>{hover=on;interact()});
  from('bubble:size',()=>bubble,h=>{height=Math.max(48,Math.ceil(h));place()});
  from('bubble:visible',()=>bubble,on=>{
    if(on&&(settings.bubbleShow||composing)){place();bubble.showInactive()}
    else {bubble.hide();hover=false;interact()}
  });
  from('council:event',()=>controller,(kind,data)=>{
    if(kind==='state')setState(data);
    if(kind==='notice')notice(data);
    if(kind==='level'||kind==='mouth')send(overlay,'overlay:'+kind,data);
    if(kind==='event')event(data);
    if(kind==='dictation')send(bubble,'dictate:state',data);
    if(kind==='locale')locale=data;
    if(kind==='hide')app.quit();
    if(kind==='approval'){
      pending.set(data.id,data.room_id);
      cards.push({kind:'permit',key:data.id,agent:data.seat_id,summary:[data.folder,data.command,data.reason,data.send?.connection,data.send?.tool,data.send?.files?.join(', ')].filter(Boolean).join('\n'),
        who:'AI Council · '+data.room_id,expiresAt:data.expires_at||Date.now()+900000});
      setState(state);
    }
    if(kind==='closed'){pending.delete(data);cards.remove(data);setState(state)}
  });
}
async function start(){
  protocol.handle('ywon',async req=>{
    const u=new URL(req.url),file=u.pathname.slice(1);
    if(u.host!=='app')return new Response(null,{status:403});
    let path;
    if(/^[a-zA-Z0-9_-]+\.(js|html)$/.test(file))path=join(vendor,file);
    else if(/^ui\/(tokens\.css|theme\.js|Rubik-(Latin|Cyrillic)\.woff2)$/.test(file))path=join(vendor,file.slice(3));
    else if(/^characters\/ywon\/(face\/)?[\w-]+\.(glb|json|png)$/.test(file))path=join(assets,file.slice(16));
    else if(file==='brand/logo_y_owner_2026-10-25.png')path=join(assets,'logo_y.png');
    if(!path||!fs.existsSync(path))return new Response(null,{status:404});
    const mime={'.css':'text/css','.woff2':'font/woff2','.js':'text/javascript','.html':'text/html','.json':'application/json','.png':'image/png','.glb':'model/gltf-binary'};
    return new Response(fs.readFileSync(path),{headers:{'Content-Type':mime[require('node:path').extname(path)]}});
  });
  setup();
  controller=new BrowserWindow({show:false,webPreferences:{preload:join(__dirname,'controller.cjs'),partition:'council',sandbox:true,contextIsolation:true,nodeIntegration:false,backgroundThrottling:false}});
  lock(controller);
  quick=new QuickBar({preload:preload('quickbar'),lock,overlay:anchor,workArea:area,settings:()=>settings,
    wanted:()=>settings.quickBar&&!!overlay?.isVisible(),glow:()=>'#9a7be0',
    act:(id,at,w)=>{
      if(id==='write')compose();
      else if(id==='bubble')change({bubbleShow:!settings.bubbleShow});
      else if(id==='home'||id==='stop')action(id);
      else menu(w,at,id==='view');
    }});
  cards=new ConfirmCards({preload:preload('confirm'),anchor,lock,onPermitAnswer:(id,allow)=>{
    const room=pending.get(id);
    if(room)action('answer',{room,id,verdict:allow?'once':'deny'});
  }});
  bubble=floating('bubble',320,height);
  await bubble.loadURL('ywon://app/bubble.html');
  await controller.loadURL(process.env.COUNCIL_YWON_URL);
  delete process.env.COUNCIL_YWON_URL;
  showCharacter();
  fs.writeFileSync(join(profile,'active'),String(process.pid));
  app.on('will-quit',()=>{
    fs.rmSync(join(profile,'active'),{force:true});
    fs.rmSync(join(profile,'stop-'+process.pid),{force:true});
  });
  setInterval(cursor,16);
  for(const name of ['display-removed','display-metrics-changed'])screen.on(name,()=>{overlay.setBounds(position());place()});
}
app.whenReady().then(start).catch(e=>{console.error(e.message.split('?')[0]);app.exit(1)});
// Electron on Windows can expose an already closed stdin. Monitor the owner instead.
const owner=Number(process.env.COUNCIL_YWON_OWNER);
if(owner)setInterval(()=>{
  try{process.kill(owner,0)}catch{app.quit();return}
  if(fs.existsSync(join(profile,'stop-'+process.pid)))app.quit();
},500);
