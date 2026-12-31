// The desktop side of AI Council: the character with its bubble, cards and marks. The window and the tray live in
// shell.cjs, hearing and speech in voice-host.cjs. Everything the character knows comes from the server through the
// hidden page (frontend/src/components/Desktop.svelte), which holds an ordinary signed-in session.
const {app,BrowserWindow,globalShortcut,ipcMain,Menu,powerMonitor,protocol,screen,session}=require('electron');
const {join,extname,delimiter}=require('node:path');
const fs=require('node:fs');
const {QuickBar}=require('./vendor/quickbar-window.cjs');
const {ConfirmCards}=require('./vendor/confirm-card.cjs');
const {MarksWindow}=require('./vendor/marks-window.cjs');
const {computePlacement,clampInto}=require('./vendor/placement.cjs');
const {glowHex}=require('./vendor/rules.cjs');
const {Shell,applicationMenu}=require('./shell.cjs');
const {VoiceHost}=require('./voice-host.cjs');
const native=require('./native.cjs');
const vendor=join(__dirname,'vendor');
const assets=who=>join(__dirname,'..','characters',who+'_original');
const profile=process.env.COUNCIL_YWON_PROFILE;
const mode=process.env.COUNCIL_SHELL_MODE||'widget';
const smoke=process.env.COUNCIL_SMOKE==='1';
fs.mkdirSync(profile,{recursive:true});
app.setPath('userData',profile);
if(native.windows)app.setAppUserModelId('AI.Council');
if(native.mac)app.setName('AI Council'); // the menu in the bar
// Without this Electron stops everything behind a window with the text of the error, also when the app is closing
process.on('uncaughtException',e=>console.error('shell:',e?.stack??e));
protocol.registerSchemesAsPrivileged([{scheme:'ywon',privileges:{standard:true,secure:true,supportFetchAPI:true}}]);
const configFile=join(profile,'view.json');
// The server keeps the settings (backend/assistant_core/character.py). This copy shows the character before it answers.
let settings={characterId:'ywon',mode:'character',size:'medium',placement:'corner',corner:'bottom-right',freePos:null,opacity:100,glow:'brand',energy:50,
  bubbleShow:true,lookAtCursor:true,quickBar:true,fullscreen:'hide',sleepAfterSec:120,lowPower:false,
  voiceEnabled:true,voiceId:'vosk-female_1',voiceIdEn:'en_US-ljspeech',wakeName:true,wakeSensitivity:'normal',wakeReply:true,bargeIn:true,keepListening:true,
  listenPauseMs:1500,punctuation:true,sayStress:{},pttKey:process.platform==='darwin'?'ralt':'capslock',talkHotkey:'Ctrl+Alt+Y',stopHotkey:'Ctrl+Alt+Q',address:'ty',userName:'',greet:true,celebrate:true};
try{Object.assign(settings,JSON.parse(fs.readFileSync(configFile,'utf8')))}catch{}
const characters=Object.fromEntries(['ywon','ignis'].map(who=>[who,JSON.parse(fs.readFileSync(join(assets(who),'character.json'),'utf8'))]));
const character=()=>characters[settings.characterId]??characters.ywon;
let origin='',overlay,leaving,overlayKind='',own={width:0,height:0},bubble,controller,quick,cards,marks,shell,voice,hands,drag,hit=false,composing=false,hover=false;
let wanted=process.env.COUNCIL_CHARACTER!=='',fullscreen=false,greeted=false,asking=false,crashes=[];
let base='idle',speaking=false,height=140,memo={history:[],draft:''},locale='ru',lastActivity=Date.now(),mic={open:false,speaking:false,wake:false};
const pending=new Map(),timers=[];
const preload=n=>join(vendor,'preload-'+n+'.cjs');
const area=o=>screen.getDisplayMatching(o).workArea;
const alive=w=>!!w&&!w.isDestroyed();
// The size asked for and not the one of the system: on a scaled display the window comes out a pixel or two larger, and a window
// moved with its real size would grow a little with every step
const anchor=()=>alive(overlay)&&overlay.isVisible()?{...overlay.getBounds(),...own}:alive(leaving)?leaving.getBounds():null;
const send=(w,...args)=>{if(alive(w))w.webContents.send(...args)};
const action=(...args)=>send(controller,'council:action',...args);
const event=ev=>send(overlay,'ywon:event',ev);
const text=(ru,en)=>locale==='en'?en:ru;
// What the windows of the original expect: the glow and the energy are kept per character there
const viewSettings=()=>({...settings,opacity:settings.opacity/100,characterAddons:{},bubbleChat:false,
  characterTweaks:{[character().id]:{glow:settings.glow,energy:settings.energy}}});
const glow=()=>glowHex(settings.glow)??character().appearance.palette.glow;
const state=()=>pending.size?'waiting-confirm':speaking?'speaking':voice?.turn?.kind==='talk'?'listening':base;
// The character is here: switched on, its owner is open, and it is not the quiet mode
const present=()=>wanted&&!!shell?.characterAllowed();
const visible=()=>present()&&settings.mode!=='quiet'&&!fullscreen;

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
  // On a Mac every desktop and every full-screen program is a space of its own. The character goes along
  if(native.mac)w.setVisibleOnAllWorkspaces(true,{visibleOnFullScreen:true,skipTransformProcessType:true});
  w.setIgnoreMouseEvents(true,{forward:true});
  return w;
}

// ---------- The character on the screen ----------
function position(){
  const display=settings.placement==='free'&&settings.freePos?screen.getDisplayNearestPoint(settings.freePos):screen.getPrimaryDisplay();
  const {effective,...bounds}=computePlacement({settings,workArea:display.workArea});
  return bounds;
}
function place(){
  const o=anchor();
  quick.place();cards.place();
  if(!o)return;
  const wa=area(o),width=Math.min(320,wa.width);
  const left=o.x+Math.round(o.width*.22)-width;
  const side=left>=wa.x?'left':'right';
  const x=side==='left'?left:o.x+Math.round(o.width*.78);
  bubble.setBounds(clampInto({x,y:o.y+Math.round(o.height*.3)-height,width,height},wa));
  send(bubble,'bubble:side',side);
}
const kind=()=>settings.mode==='reactor'?'reactor':'overlay-'+settings.characterId+(settings.lowPower?'-low':'');
function removeCharacter(){
  const old=[overlay,leaving];
  overlay=leaving=undefined;overlayKind='';drag=null;hit=false;
  quick.setAnchors(null);
  for(const w of old)if(alive(w))w.destroy();
}
// Another size or look is another window. The old one stays on the screen until the new one has drawn itself
function arrived(){
  overlay.setOpacity(settings.opacity/100);
  if(alive(leaving))leaving.destroy();
  leaving=undefined;
  event({type:'mic',...mic}); // what was sent while the page was loading is lost
  setState(false);
}
function createCharacter(){
  // Changed again before the new one has drawn itself: the one on the screen still stays
  const ready=alive(overlay)&&overlay.isVisible()&&(overlay.arrived||!alive(leaving)),old=ready?overlay:alive(leaving)?leaving:undefined;
  for(const w of [overlay,leaving])if(alive(w)&&w!==old)w.destroy();
  overlay=undefined;leaving=old;drag=null;hit=false;
  const bounds=position(),w=overlay=floating('overlay',bounds.width,bounds.height);
  overlayKind=kind();own={width:bounds.width,height:bounds.height};
  w.arrived=false;
  w.setBounds(bounds);
  w.setOpacity(old?0:settings.opacity/100); // two characters at once would be seen as a flicker
  w.webContents.on('did-finish-load',()=>{w.measured=false}); // another character is another page
  w.webContents.once('did-finish-load',()=>{
    if(w!==overlay)return;
    if(!fullscreen)w.showInactive();
    place();
    setTimeout(()=>{if(w===overlay&&!w.arrived){w.arrived=true;arrived()}},overlayKind==='reactor'?500:4000); // the reactor does not report itself
    if(!greeted&&settings.greet){greeted=true;setTimeout(()=>event({type:'char-event',event:'wave'}),900)}
  });
  // The window of the character can fall together with the video driver. Three times a minute it comes back
  w.webContents.on('render-process-gone',(_,d)=>{
    if(w!==overlay)return;
    removeCharacter();
    console.error('character window:',d.reason);
    crashes=crashes.filter(t=>Date.now()-t<60000).concat(Date.now());
    if(crashes.length>3){change({mode:'reactor'});notice(text('Видеокарта не справляется с 3D, включён реактор.','The graphics card cannot draw 3D, switched to the reactor.'))}
    else createCharacter();
  });
  w.loadURL('ywon://app/'+(settings.mode==='reactor'?'reactor.html':'overlay.html?low='+(settings.lowPower?1:0)));
}
// Bring the screen, the microphone and the keys in line with the settings and with who is open
function refresh(){
  if(!bubble||!voice)return;
  const here=present();
  if(here&&settings.mode!=='quiet'){
    if(!alive(overlay)||overlayKind!==kind())createCharacter();
    else if(fullscreen)overlay.hide();
    else if(!overlay.isVisible()&&!overlay.webContents.isLoading())overlay.showInactive();
  }else if(overlay)removeCharacter();
  if(!visible()&&!composing)bubble.hide();
  if(!here){marks.clear();if(composing)closeBubble()}
  voice.sync(here);
  hotkeys(here);
  place();
}
function apply(next){
  const before=settings;
  settings={...settings,...next};
  try{fs.writeFileSync(configFile,JSON.stringify(settings))}catch{}
  if(alive(overlay)&&overlayKind===kind()&&!drag){
    if(['size','placement','corner','freePos'].some(k=>JSON.stringify(before[k])!==JSON.stringify(settings[k]))){
      const b=position();
      if(b.width!==own.width||b.height!==own.height)createCharacter();
      else overlay.setBounds(b);
    }
    if(!alive(leaving))overlay.setOpacity(settings.opacity/100);
  }
  event({type:'settings',settings:viewSettings()});
  if(!settings.bubbleShow&&!composing)bubble?.hide();
  refresh();
  shell?.refresh();
  if(!voice.status().running)warm();
}
// A change made here, in a menu or by hand: at once on the screen, then to the server for every window
function change(patch){apply(patch);action('patch',patch)}
function hideCharacter(){
  if(mode==='widget'){app.quit();return}
  wanted=false;voice.stop();refresh();action('character',false);
}

// ---------- Bubble ----------
function compose(){
  if(!present())return;
  composing=true;
  bubble.setFocusable(true);bubble.setIgnoreMouseEvents(false);
  send(bubble,'bubble:compose',true);
  if(!anchor()){const wa=screen.getPrimaryDisplay().workArea;bubble.setBounds({x:wa.x+wa.width-340,y:wa.y+wa.height-height-20,width:320,height})}
  place();bubble.show();bubble.focus();
}
function closeBubble(){composing=false;send(bubble,'bubble:compose',false);interact();bubble.hide()}
function interact(){bubble.setFocusable(composing||asking);bubble.setIgnoreMouseEvents(!composing&&!asking&&!hover,{forward:true})}
function notice(line,note){
  if(!line||!present()||settings.mode==='quiet')return;
  send(bubble,'ywon:event',{type:'speech',text:line,note,id:'s'+Date.now(),durationMs:Math.max(2400,Math.min(60000,line.length*65))});
}
const shown=()=>settings.bubbleShow||composing||!voice.fromVoice;
// A sentence of an answer that is still being written: it is spoken at once, and the bubble grows
let growing={id:'',text:''};
function say({id,text:line}){
  if(!present()||settings.mode==='quiet')return;
  growing=growing.id===id?{id,text:growing.text+' '+line}:{id,text:line};
  const said=voice.sayMore(id,line);
  if(!said||shown())notice(growing.text);
}
// An answer is spoken. The text is shown when the user wants the bubble, has typed the question, or there is no voice
function reply({text:line,said:id}){
  base='idle';
  if(voice.hold({text:line}))return;
  const s=voice.status(),here=present()&&settings.mode!=='quiet',said=here&&(voice.sayEnd(id)||voice.say(line));
  voice.answered();
  const loading=!said&&settings.voiceEnabled&&s.running&&!s.caps;
  if(!said||shown())notice(line,loading?text('Голос ещё загружается','The voice is still loading'):undefined);
  if(!said&&!loading&&settings.voiceEnabled&&here)action('speak',line);
  setState();
}
// The attached app has asked something and waits
function question(on){
  if(on===asking)return;
  asking=on;
  send(bubble,'ywon:event',on?{type:'listen',phase:'start',id:'ask'}:{type:'listen',phase:'end',id:'ask',result:'heard'});
  interact();
  if(on)voice.expect();
  else if(voice.turn?.kind==='talk')voice.endTurn();
}

// ---------- Menus ----------
function viewItems(){
  const radio=(label,key,value)=>({label,type:'radio',checked:settings[key]===value,click:()=>change({[key]:value})});
  return [radio(text('Персонаж','Character'),'mode','character'),radio(text('Реактор — только знак Y','Reactor — only the Y sign'),'mode','reactor'),
    radio(text('Тихий — только значок в трее','Quiet — only the tray icon'),'mode','quiet'),
    {type:'separator'},radio(text('Женский, с женским голосом','Woman, with her voice'),'characterId','ywon'),radio(text('Мужской, с мужским голосом','Man, with his voice'),'characterId','ignis'),
    {type:'separator'},radio(text('Маленький','Small'),'size','small'),radio(text('Средний','Medium'),'size','medium'),radio(text('Большой','Large'),'size','large')];
}
function talk(){if(!voice.talk())noVoice()}
function noVoice(){
  if(settings.voiceEnabled&&voice.proc&&!voice.caps)notice(text('Слух ещё загружается, несколько секунд.','Hearing is still loading, a few seconds.'));
  else notice(settings.voiceEnabled?text('Пока не слышу: скачайте слух в «Настройки → Персонаж».','I cannot hear yet: download hearing in Settings → Character.')
    :text('Голос выключен в «Настройки → Персонаж».','The voice is off in Settings → Character.'));
  compose();
}
// Hearing and voice are loaded (or there are none): now the built-in model may take the processor
function warm(){if(present())action('warm')}
function stopAll(){voice.stop();marks.clear();action('stop')}
function characterItems(){
  const check=(label,key)=>({label,type:'checkbox',checked:settings[key],click:()=>change({[key]:!settings[key]})});
  return [{label:text('Говорить','Talk'),click:talk},{label:text('Написать Ювону…','Write to Ywon…'),click:compose},{type:'separator'},
    {label:text('Вид и размер','Look and size'),submenu:viewItems()},
    check(text('Голос и слух','Voice and hearing'),'voiceEnabled'),check(text('Откликаться на имя','Answer to the name'),'wakeName'),
    check(text('Показывать облачко','Show the bubble'),'bubbleShow'),check(text('Показывать кнопку меню','Show the menu button'),'quickBar'),
    check(text('Следить за курсором','Follow the cursor'),'lookAtCursor'),
    {label:text('Вернуть в угол','Back to the corner'),click:()=>change({placement:'corner',freePos:null})},
    {label:text('Настройки персонажа…','Character settings…'),click:()=>action('open','settings:character')}];
}
function menu(w,at,viewOnly=false){
  const items=viewOnly?viewItems():[...characterItems(),{type:'separator'},{label:text('Открыть AI Council','Open AI Council'),click:()=>action('open','assistant')},
    {label:text('Стоп','Stop'),click:stopAll},{label:shell.alone()?text(`Закрыть до следующего запуска ${shell.desk.target_name||''}`.trim(),`Close until the next start of ${shell.desk.target_name||'the app'}`)
      :text('Скрыть до следующего запуска','Hide until the next start'),click:hideCharacter}];
  Menu.buildFromTemplate(items).popup({window:w,...at});
}
// The same items in the tray, and the character itself: on or off
function trayItems(){
  if(!present())return shell.characterAllowed()?[{label:text('Показать персонажа','Show the character'),click:()=>{wanted=true;refresh();action('character',true)}}]:[];
  return [...characterItems(),{label:text('Скрыть персонажа','Hide the character'),click:hideCharacter}];
}
let keys='',busyTold=false;
function hotkeys(on){
  const next=on&&!smoke?`${settings.talkHotkey}|${settings.stopHotkey}`:'';
  if(next===keys)return;
  keys=next;
  globalShortcut.unregisterAll();
  if(!next)return;
  const busy=[];
  for(const [combo,fn] of [[settings.talkHotkey,talk],[settings.stopHotkey,stopAll]]){
    if(!combo)continue;
    try{if(!globalShortcut.register(combo.replace('Win+','Super+'),fn))busy.push(combo)}catch{busy.push(combo)}
  }
  if(busy.length&&!busyTold){busyTold=true;notice(text(`Сочетание ${busy.join(', ')} занято другой программой. Другое можно выбрать в настройках персонажа.`,
    `${busy.join(', ')} is taken by another program. Choose another one in the character settings.`))}
}

// ---------- Mouse, sleep, full screen ----------
function applyHit(){if(alive(overlay))overlay.setIgnoreMouseEvents(!hit&&!drag,{forward:true})}
function finishDrag(){
  if(!drag)return;
  const c=screen.getCursorScreenPoint(),start=drag;
  drag=null;applyHit();
  const b=anchor();
  if(b&&Math.hypot(c.x-start.x,c.y-start.y)>4)change({placement:'free',freePos:{x:b.x,y:b.y}});
  else event({type:'char-event',event:'wave'});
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
  if(state()==='idle'&&Date.now()-lastActivity>settings.sleepAfterSec*1000){base='sleeping';setState(false)}
}
function setState(active=true){
  if(active)lastActivity=Date.now();
  event({type:'state',state:state()});
  send(bubble,'bubble:thinking',visible()&&(settings.bubbleShow||composing)&&state()==='thinking');
}
// A film or a game over the whole screen: the character steps aside
async function watchFullscreen(){
  let on=false;
  if(native.hands&&settings.fullscreen==='hide'&&present()&&settings.mode!=='quiet'){
    hands??=new (require('./vendor/pc-core.cjs').HandsClient)(native.hands);
    const front=await hands.call('foreground',{exclude_pids:[process.pid]}).catch(()=>null);
    if(front?.fullscreen&&overlay){
      const [x,y]=front.monitor,at={x:x+1,y:y+1},there=screen.getDisplayNearestPoint(native.windows?screen.screenToDipPoint(at):at);
      on=there.id===screen.getDisplayMatching(overlay.getBounds()).id;
    }
  }
  if(on!==fullscreen){fullscreen=on;refresh()}
}

// ---------- Messages of the windows and of the server ----------
function from(name,window,fn){
  ipcMain.on(name,(e,...args)=>{if(alive(window())&&e.sender===window().webContents)fn(...args)});
}
function command(ev){
  const c=ev.command;
  if(c==='open'&&mode!=='widget')shell.open(ev.section,ev.room_id);
  if(c==='discussion'&&shell.alone())shell.open('council',ev.room_id); // the user has asked for the council, and it is closed
  else if(c==='hide_main')shell.hide();
  else if(c==='character'){wanted=!!ev.on;if(!wanted)voice.stop();refresh();shell.update({character:wanted})}
  else if(c==='mark')marks.show(ev.mark);
  else if(c==='listen')question(!!ev.on);
  else if(c==='rescan')voice.rescan();
}
const handlers={
  state(value){base=value;if(value==='thinking')voice.waiting();setState()},
  notice:value=>notice(value),
  reply,say,
  event,
  level:value=>{if(!voice.speaks())send(overlay,'overlay:level',value)},
  mouth:value=>{if(!voice.speaks())send(overlay,'overlay:mouth',value)},
  dictation:value=>send(bubble,'dictate:state',value),
  locale(value){
    locale=value==='en'?'en':'ru';
    for(const w of BrowserWindow.getAllWindows())if(w.webContents.getURL().startsWith('ywon:'))send(w,'ui:locale',locale);
    voice.sync();shell.refresh();
  },
  quiet:()=>voice.stop(),
  done(){if(settings.celebrate)event({type:'char-event',event:'success'})}, // the council has finished
  hide:hideCharacter,
  settings:apply,
  desktop(value){wanted=mode==='widget'||value.character;shell.update(value)},
  command,
  approval(data){
    pending.set(data.id,data.room_id);
    cards.push({kind:'permit',key:data.id,agent:data.seat_id,summary:[data.folder,data.command,data.reason,data.send?.connection,data.send?.tool,data.send?.files?.join(', ')].filter(Boolean).join('\n'),
      who:'AI Council · '+data.room_id,expiresAt:data.expires_at||Date.now()+900000});
    setState();
  },
  closed(data){pending.delete(data);cards.remove(data);setState()},
};
function setup(){
  ipcMain.handle('ui:locale',()=>locale);
  ipcMain.handle('ywon:snapshot',()=>({settings:viewSettings(),state:state(),character:character()}));
  // On a scaled display a moved window is a pixel larger or smaller, and the page measures itself again, while the character still
  // leans after the flight. The button would jump after every drag, so the points taken at rest hold until the page is another one
  from('overlay:anchors',()=>overlay,a=>{
    if(!a||!overlay.measured)quick.setAnchors(a);
    if(!drag)overlay.measured=!!a;
    if(!overlay.arrived){overlay.arrived=true;arrived()}
  });
  from('overlay:hit',()=>overlay,h=>{hit=h;applyHit()});
  from('overlay:activity',()=>overlay,()=>{lastActivity=Date.now();if(base==='sleeping'){base='idle';setState()}});
  from('overlay:menu',()=>overlay,()=>menu(overlay,{}));
  from('overlay:stats',()=>overlay,s=>{if(s.error){console.error(s.error);if(settings.mode==='character')change({mode:'reactor'})}});
  from('overlay:drag',()=>overlay,phase=>{
    if(phase==='start'&&!drag){
      const c=screen.getCursorScreenPoint(),bounds=anchor();
      if(bounds){drag={...c,time:Date.now(),bounds,last:c,dx:c.x-bounds.x,dy:c.y-bounds.y};applyHit()}
    }else if(phase==='end')finishDrag();
  });
  ipcMain.on('quickbar:hover',(e,on)=>{if(quick.isFrom(e.sender.id))quick.setHover(on)});
  ipcMain.on('quickbar:press',(e,id,x,y)=>{if(quick.isFrom(e.sender.id))quick.press(id,{x,y})});
  // Bubble
  const typed=line=>{voice.fromVoice=false;voice.quiet();action('send',line)};
  ipcMain.handle('bubble:memo',()=>memo);
  ipcMain.handle('bubble:chat-state',()=>({on:false}));
  ipcMain.handle('bubble:utter',(e,line)=>{
    if(e.sender!==bubble.webContents||!line.trim())return false;
    typed(line);return true;
  });
  ipcMain.handle('bubble:reply',(e,_,line)=>{
    if(e.sender!==bubble.webContents||!asking||!line.trim())return false;
    typed(line);return true;
  });
  ipcMain.handle('dictate:start',e=>{
    if(e.sender!==bubble.webContents)return {ok:false};
    const r=voice.dictate(s=>send(bubble,'dictate:state',s));
    if(!r.ok&&r.reason==='voice'){action('dictate');return {ok:true}}
    return r;
  });
  from('bubble:memo',()=>bubble,m=>Object.assign(memo,m));
  from('bubble:compose',()=>bubble,on=>{composing=on;interact()});
  from('bubble:hover',()=>bubble,on=>{hover=on;interact()});
  from('bubble:size',()=>bubble,h=>{height=Math.max(48,Math.ceil(h));place()});
  from('bubble:visible',()=>bubble,on=>{
    if(on&&(visible()||composing)){place();bubble.showInactive()}
    else if(!on){bubble.hide();hover=false;interact()}
  });
  // Sound: the mouth moves with the real voice
  const sound=(name,fn)=>ipcMain.on(name,(e,value)=>{if(voice.isAudio(e.sender))fn(value)});
  sound('audio:level',v=>send(overlay,'overlay:level',Math.max(0,Math.min(1,Number(v)||0))));
  sound('audio:mouth',v=>send(overlay,'overlay:mouth',v));
  sound('audio:viseme',v=>send(overlay,'overlay:viseme',v));
  sound('audio:mic',on=>voice.setMic(on===true,false));
  // The page of the server and the main window
  from('council:event',()=>controller,(name,data)=>handlers[name]?.(data));
  const main=(name,fn)=>ipcMain.handle(name,(e,...args)=>{
    if(!alive(shell.main)||e.sender!==shell.main.webContents||!e.senderFrame||new URL(e.senderFrame.url).origin!==origin)return null;
    return fn(...args);
  });
  main('shell:voice',()=>{const {caps,...s}=voice.status();return {...s,ready:!!caps,voices:caps?.tts??[],loading:caps?.loading??[]}});
  main('shell:say',line=>{voice.quiet();return voice.say(String(line).slice(0,400))});
  main('shell:dictate',()=>voice.dictate(s=>send(shell.main,'shell:dictation',s)));
}

async function start(){
  const link=process.env.COUNCIL_YWON_URL;
  delete process.env.COUNCIL_YWON_URL;
  origin=new URL(link).origin;
  protocol.handle('ywon',async req=>{
    const u=new URL(req.url),file=u.pathname.slice(1);
    if(u.host!=='app')return new Response(null,{status:403});
    let path;
    if(/^[a-zA-Z0-9_-]+\.(js|html)$/.test(file))path=join(vendor,file);
    else if(/^ui\/(tokens\.css|theme\.js|Rubik-(Latin|Cyrillic)\.woff2)$/.test(file))path=join(vendor,file.slice(3));
    else if(/^characters\/(ywon|ignis)\/(face\/)?[\w-]+\.(glb|json|png)$/.test(file)){const [,who,...rest]=file.split('/');path=join(assets(who),...rest)}
    else if(file==='brand/logo_y_owner_2026-10-25.png')path=join(assets('ywon'),'logo_y.png');
    if(!path||!fs.existsSync(path))return new Response(null,{status:404});
    const mime={'.css':'text/css','.woff2':'font/woff2','.js':'text/javascript','.html':'text/html','.json':'application/json','.png':'image/png','.glb':'model/gltf-binary'};
    return new Response(fs.readFileSync(path),{headers:{'Content-Type':mime[extname(path)]}});
  });
  // The microphone: for the sound window and for the pages of the app. Nothing else asks for anything
  const allowed=new Set(['media','notifications','clipboard-read','clipboard-sanitized-write','fullscreen']);
  const council=session.fromPartition('council'),same=url=>{try{return new URL(url).origin===origin}catch{return false}};
  council.setPermissionRequestHandler((wc,name,done,d)=>done(allowed.has(name)&&same(d.requestingUrl)&&!d.mediaTypes?.includes('video')));
  council.setPermissionCheckHandler((wc,name,from)=>allowed.has(name)&&same(from));
  session.defaultSession.setPermissionRequestHandler((wc,name,done,d)=>done(name==='media'&&voice.isAudio(wc)&&!d.mediaTypes?.includes('video')));
  session.defaultSession.setPermissionCheckHandler((wc,name)=>name==='media'&&voice.isAudio(wc));
  applicationMenu();
  voice=new VoiceHost({profile,folders:(process.env.COUNCIL_MODELS||'').split(delimiter).filter(Boolean),settings:()=>settings,language:()=>locale,lock,
    heard:(line,over)=>action(over?'more':'send',line),reply,
    mic:now=>{mic=now;event({type:'mic',...now})},
    speaking(on,line=''){
      speaking=on;
      event(on?{type:'speech',emotion:line.includes('!')?'happy':line.includes('?')?'curious':'neutral'}:{type:'speech-end'});
      setState();
    },
    // Whoever answers gets ready while the person is still speaking
    listening(on){if(on)action('ready');setState()},
    timing:took=>action('timing',took),
    failed:line=>notice(line,text('Не получилось сказать вслух','Could not be spoken')),
    notice,noVoice,ready:s=>{shell.refresh();if(!s.caps.loading.length&&s.caps.punct!=='loading')warm()}});
  shell=new Shell({mode,profile,origin:()=>origin,text,settings:()=>settings,menu:trayItems,home:()=>action('open','assistant'),changed:refresh});
  setup();
  controller=new BrowserWindow({show:false,webPreferences:{preload:join(__dirname,'controller.cjs'),partition:'council',sandbox:true,contextIsolation:true,nodeIntegration:false,backgroundThrottling:false}});
  lock(controller);
  quick=new QuickBar({preload:preload('quickbar'),lock,overlay:anchor,workArea:area,settings:viewSettings,
    wanted:()=>settings.quickBar&&!!anchor(),glow,
    act:(id,at,w)=>{
      if(id==='write')compose();
      else if(id==='bubble')change({bubbleShow:!settings.bubbleShow});
      else if(id==='home')action('open','assistant');
      else if(id==='stop')stopAll();
      else menu(w,at,id==='view');
    }});
  cards=new ConfirmCards({preload:preload('confirm'),anchor,lock,onPermitAnswer:(id,allow)=>{
    const room=pending.get(id);
    if(room)action('answer',{room,id,verdict:allow?'once':'deny'});
  }});
  marks=new MarksWindow({preload:preload('marks'),lock,anchor,changed:applyHit,color:glow,point(dir,aim){
    event({type:'char-event',event:'point_'+dir});
    if(aim)send(overlay,'overlay:aim',aim);
  }});
  const face=floating('bubble',320,height);
  await face.loadURL('ywon://app/bubble.html');
  bubble=face;
  controller.webContents.on('render-process-gone',(_,d)=>{console.error('hidden page:',d.reason);if(!shell.quitting)controller.reload()});
  await controller.loadURL(link);
  if(mode==='app')shell.open();
  refresh();
  shell.refresh();
  fs.writeFileSync(join(profile,'active'),String(process.pid));
  timers.push(setInterval(cursor,16),setInterval(()=>void watchFullscreen(),1500),setInterval(()=>shell.refresh(),2000));
  for(const name of ['display-removed','display-metrics-changed'])screen.on(name,()=>{if(alive(overlay))overlay.setBounds(position());place()});
  powerMonitor.on('lock-screen',()=>voice.setLocked(true));
  powerMonitor.on('unlock-screen',()=>voice.setLocked(false));
}
app.on('activate',()=>{if(mode!=='widget')shell?.open()}); // a click on the icon in the Dock
app.on('before-quit',()=>{if(shell)shell.quitting=true});
app.on('will-quit',()=>{
  timers.forEach(clearInterval);
  globalShortcut.unregisterAll();
  voice?.dispose();hands?.dispose();
  fs.rmSync(join(profile,'active'),{force:true});
  fs.rmSync(join(profile,'stop-'+process.pid),{force:true});
});
app.whenReady().then(start).catch(e=>{console.error(e.message.split('?')[0]);app.exit(1)});
// Electron on Windows can expose an already closed stdin. Monitor the owner instead.
const owner=Number(process.env.COUNCIL_YWON_OWNER);
if(owner)timers.push(setInterval(()=>{
  try{process.kill(owner,0)}catch{app.quit();return}
  if(fs.existsSync(join(profile,'stop-'+process.pid)))app.quit();
},500));
module.exports={voice:()=>voice,shell:()=>shell,settings:()=>settings}; // for the smoke check
