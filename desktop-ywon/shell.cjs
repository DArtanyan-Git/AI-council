// The window of AI Council, its tray icon and the rules of who stays when something is closed.
//   app        the shortcut: window + tray + character. Minimized or in the tray the app is still open, and the character stays
//   companion  started by the bridge of an attached AI app: only the character. AI Council itself opens when asked
//   widget     only the character: the window belongs to a browser or to Tauri
const {app,BrowserWindow,Menu,Notification,Tray,nativeImage,nativeTheme,screen,shell:os}=require('electron');
const fs=require('node:fs');
const {join}=require('node:path');
const GRACE=20000,GONE=2500;
const mac=process.platform==='darwin';

function firstBounds(area){
  const width=Math.min(1280,Math.round(area.width*.8)),height=Math.min(840,Math.round(area.height*.86));
  return {x:area.x+Math.round((area.width-width)/2),y:area.y+Math.round((area.height-height)/2),width,height};
}
// The saved place, unless that display is gone or the title bar would be out of reach
function savedBounds(saved,displays){
  if(!saved||![saved.x,saved.y,saved.width,saved.height].every(Number.isFinite))return null;
  const area=displays.map(d=>d.workArea).find(a=>saved.x+saved.width/2>=a.x&&saved.x+saved.width/2<a.x+a.width&&saved.y>=a.y-8&&saved.y<a.y+a.height-40);
  if(!area)return null;
  const width=Math.max(480,Math.min(saved.width,area.width)),height=Math.max(400,Math.min(saved.height,area.height));
  return {width,height,x:Math.min(Math.max(saved.x,area.x),area.x+area.width-width),y:Math.min(Math.max(saved.y,area.y),area.y+area.height-height)};
}

class Shell{
  // deps: mode, profile, origin(), text(ru,en), settings(), menu() -> items about the character, home(), changed()
  constructor(deps){
    this.deps=deps;
    this.main=null;this.tray=null;this.quitting=false;
    this.desk={close_to_tray:true,remote_active:false,attached:false,alive:false,target_name:'',character:true};
    this.since=Date.now();this.aliveAt=0;
    this.council=deps.mode==='app'; // AI Council is open: a window or an icon in the tray
    this.file=join(deps.profile,'window-state.json');
    try{this.state=JSON.parse(fs.readFileSync(this.file,'utf8'))}catch{this.state={}}
    this.icon=nativeImage.createFromPath(mac?join(__dirname,'icons','app.png'):join(__dirname,'..','assets','ai-council.ico'));
    // The menu bar of a Mac paints a template black or white by itself
    this.trayIcon=mac?nativeImage.createFromPath(join(__dirname,'icons','trayTemplate.png')):this.icon;
    if(mac){this.trayIcon.setTemplateImage(true);if(deps.mode!=='app')app.dock?.hide()}
  }
  save(patch){Object.assign(this.state,patch);try{fs.writeFileSync(this.file,JSON.stringify(this.state))}catch{}}
  windowOpen(){return !!this.main&&!this.main.isDestroyed()&&this.main.isVisible()}
  // The app the character is attached to is open. A gap of a moment (it swaps its windows) does not count
  hosted(){return this.desk.attached&&(this.desk.alive||Date.now()-this.aliveAt<GONE)}
  inTray(){return !this.main||this.main.isDestroyed()||!this.main.isVisible()&&!this.main.isMinimized()}
  // The character belongs to AI Council while it runs, also in the tray. An attached one leaves with its app, unless the window is here
  characterAllowed(){return this.deps.mode==='widget'||this.hosted()||this.council&&!(this.desk.attached&&this.inTray())||Date.now()-this.since<GRACE}
  // Only the character of an attached app is here
  alone(){return this.deps.mode!=='widget'&&!this.council}
  update(state){
    this.desk={...this.desk,...state};
    if(this.desk.attached&&this.desk.alive)this.aliveAt=Date.now();
    this.refresh();
  }
  refresh(){
    this.deps.changed();
    this.drawTray();
    if(this.deps.mode==='widget'||this.quitting)return;
    // Nobody is left to serve: AI Council is closed, and so is the program the character was attached to
    if(!this.council&&!(this.hosted()&&this.desk.character)&&Date.now()-this.since>GRACE)this.quit();
  }
  quit(){this.quitting=true;app.quit()}

  // ---------- Window ----------
  open(section='',room=''){
    this.council=true;
    if(this.main&&!this.main.isDestroyed()){
      if(this.main.isMinimized())this.main.restore();
      if(!this.main.isVisible())this.reveal();
      this.main.focus();
      this.refresh();
      return; // the page itself goes to the section
    }
    const bounds=savedBounds(this.state.bounds,screen.getAllDisplays())??firstBounds(screen.getPrimaryDisplay().workArea);
    const w=new BrowserWindow({...bounds,minWidth:480,minHeight:400,show:false,title:'AI Council',icon:this.icon,
      backgroundColor:nativeTheme.shouldUseDarkColors?'#15161b':'#f4f3f8',
      webPreferences:{preload:join(__dirname,'shell-preload.cjs'),partition:'council',sandbox:true,contextIsolation:true,nodeIntegration:false,spellcheck:false}});
    this.main=w;
    w.setMenuBarVisibility(false);
    w.once('ready-to-show',()=>{if(!w.isDestroyed()){this.reveal();this.refresh()}});
    const own=url=>{try{return new URL(url).origin===this.deps.origin()}catch{return false}};
    const outside=url=>{if(/^https?:/.test(url))void os.openExternal(url)};
    w.webContents.setWindowOpenHandler(({url})=>{
      if(own(url))return {action:'allow',overrideBrowserWindowOptions:{icon:this.icon,autoHideMenuBar:true,webPreferences:{preload:undefined}}};
      outside(url);
      return {action:'deny'};
    });
    w.webContents.on('will-navigate',(e,url)=>{if(!own(url)){e.preventDefault();outside(url)}});
    w.webContents.on('context-menu',(_,p)=>{
      const t=this.deps.text,items=[];
      if(p.isEditable)items.push({role:'undo',label:t('Отменить','Undo')},{type:'separator'},{role:'cut',label:t('Вырезать','Cut'),enabled:p.editFlags.canCut});
      if(p.isEditable||p.selectionText)items.push({role:'copy',label:t('Копировать','Copy'),enabled:p.editFlags.canCopy});
      if(p.isEditable)items.push({role:'paste',label:t('Вставить','Paste'),enabled:p.editFlags.canPaste},{role:'selectAll',label:t('Выделить всё','Select all')});
      if(p.linkURL&&!own(p.linkURL))items.push({label:t('Открыть ссылку в браузере','Open the link in the browser'),click:()=>outside(p.linkURL)});
      if(items.length)Menu.buildFromTemplate(items).popup({window:w});
    });
    w.webContents.on('render-process-gone',(_,d)=>{console.error('main window:',d.reason);if(!w.isDestroyed()&&d.reason!=='clean-exit')w.reload()});
    // On a scaled display the window comes out a few pixels larger than asked. Without this it would grow at every start
    const made=w.getNormalBounds(),extra={width:made.width-bounds.width,height:made.height-bounds.height};
    const remember=()=>{
      if(w.isDestroyed()||w.isMinimized()||!w.isVisible())return;
      const b=w.getNormalBounds();
      this.save({bounds:{...b,width:b.width-extra.width,height:b.height-extra.height},maximized:w.isMaximized()});
    };
    let timer;
    for(const event of ['resize','move','maximize','unmaximize'])w.on(event,()=>{clearTimeout(timer);timer=setTimeout(remember,400)});
    for(const event of ['minimize','restore','show','hide'])w.on(event,()=>this.refresh());
    w.on('close',e=>{
      remember();
      if(this.quitting)return;
      e.preventDefault();
      if(this.desk.close_to_tray||this.desk.remote_active)this.hide();
      else this.leave();
    });
    w.on('query-session-end',()=>{remember();this.quitting=true}); // Windows is shutting down
    w.on('closed',()=>{if(this.main===w)this.main=null});
    void w.loadURL(this.deps.origin()+'/'+(section?'?open='+encodeURIComponent(section)+(room?'&room='+encodeURIComponent(room):''):''));
  }
  // The window comes back as it was: maximized or not
  reveal(){if(mac)void app.dock?.show();if(this.state.maximized&&!this.main.isMaximized())this.main.maximize();this.main.show()}
  hide(){
    if(!this.main||this.main.isDestroyed())return;
    this.main.hide();
    if(mac)app.dock?.hide(); // in the menu bar only, as in the tray of Windows
    this.refresh();
    if(this.state.told)return;
    this.save({told:true});
    const body=mac?this.deps.text('Приложение осталось в строке меню. Закрыть его совсем можно там же, а поменять это — в «Настройки → Персонаж».',
      'The app is still in the menu bar. Close it completely there, or change this in Settings → Character.')
      :this.deps.text('Приложение осталось в трее. Закрыть его совсем можно там же, а поменять это — в «Настройки → Персонаж».',
      'The app is still in the tray. Close it completely there, or change this in Settings → Character.');
    if(process.platform==='win32')this.tray?.displayBalloon({icon:this.icon,title:'AI Council',content:body});
    else if(Notification.isSupported())new Notification({title:'AI Council',body}).show();
  }
  // Close the app. The character stays only with the program it is attached to
  leave(){
    if(!(this.hosted()&&this.desk.character)){this.quit();return}
    this.since=Date.now()-GRACE;this.council=false;
    this.main?.destroy();this.main=null;
    if(mac)app.dock?.hide();
    this.refresh();
  }

  // ---------- Tray ----------
  drawTray(){
    const s=this.deps.settings();
    // Without AI Council there is only the character, and its own menu is enough. The quiet mode has nothing else but the icon
    if((this.deps.mode==='widget'||this.alone())&&s.mode!=='quiet'){this.tray?.destroy();this.tray=null;return}
    if(!this.tray){
      this.tray=new Tray(this.trayIcon);this.trayKey='';
      this.tray.on('click',()=>this.deps.mode==='widget'?this.deps.home():this.open());
    }
    const t=this.deps.text,host=this.hosted();
    const items=[{label:t('Открыть AI Council','Open AI Council'),click:()=>this.deps.mode==='widget'?this.deps.home():this.open()},{type:'separator'},...this.deps.menu(),{type:'separator'}];
    if(this.deps.mode!=='widget'){
      if(host&&this.desk.character&&this.council)items.push({label:t(`Закрыть AI Council (персонаж останется с ${this.desk.target_name})`,`Close AI Council (the character stays with ${this.desk.target_name})`),click:()=>this.leave()},
        {label:t('Закрыть вместе с персонажем','Close together with the character'),click:()=>this.quit()});
      else items.push({label:t('Выйти полностью','Quit'),click:()=>this.quit()});
    }
    const key=JSON.stringify([items,host&&this.desk.target_name]);
    if(key===this.trayKey)return;
    this.trayKey=key;
    this.tray.setToolTip(this.alone()?t(`Ювон · ${this.desk.target_name}`,`Ywon · ${this.desk.target_name}`):host?`AI Council · ${this.desk.target_name}`:'AI Council');
    this.tray.setContextMenu(Menu.buildFromTemplate(items));
  }
}
// Hidden menu: without it the page would lose reload, zoom and full screen
function applicationMenu(){
  Menu.setApplicationMenu(Menu.buildFromTemplate([...(mac?[{role:'appMenu'}]:[]),{role:'editMenu'},{label:'View',submenu:[{role:'reload'},{role:'forceReload'},{role:'toggleDevTools'},
    {type:'separator'},{role:'resetZoom'},{role:'zoomIn'},{role:'zoomIn',accelerator:'CommandOrControl+=',visible:false},{role:'zoomOut'},{type:'separator'},{role:'togglefullscreen'}]}]));
}
module.exports={Shell,applicationMenu,firstBounds,savedBounds};
