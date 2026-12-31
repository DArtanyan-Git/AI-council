// Invoke only against a disposable local server and a temporary desktop profile.
const {app,BrowserWindow,ipcMain,Menu,screen}=require('electron');
if(process.env.COUNCIL_SMOKE!=='1')throw Error('Run python desktop-ywon/smoke.py');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const find=part=>BrowserWindow.getAllWindows().find(w=>w.webContents.getURL().includes(part));
const check=async fn=>{
  for(let i=0;i<100;i++){const result=await fn();if(result)return result;await wait(150)}
  throw Error('Timeout: '+fn);
};
const js=(w,code)=>w.webContents.executeJavaScript(code);
require('./main.cjs');
app.whenReady().then(async()=>{
  const overlay=await check(()=>find('overlay.html'));
  const bar=await check(()=>find('quickbar.html'));
  const bubble=find('bubble.html'),controller=find('widget=1');
  assert(controller&&!controller.isVisible());
  assert(await js(bubble,'!!getComputedStyle(document.documentElement).getPropertyValue("--surface")'));
  await check(()=>js(overlay,'!!window.__ywonView'));
  await wait(1700);
  const shot=await overlay.webContents.capturePage();
  const rgba=shot.toBitmap();
  let transparent=0,opaque=0;
  for(let i=3;i<rgba.length;i+=4){if(rgba[i]===0)transparent++;if(rgba[i]>245)opaque++}
  console.log('alpha',transparent,opaque,overlay.getBounds());
  fs.writeFileSync(path.join(process.env.COUNCIL_YWON_PROFILE,'model.png'),shot.toPNG());
  assert(transparent>opaque&&opaque>100&&rgba[3]===0);
  const toggle=()=>js(bar,'document.getElementById("toggle").getBoundingClientRect().x');
  const before=await toggle();
  overlay.setPosition(10,50);
  ipcMain.emit('overlay:anchors',{sender:overlay.webContents},null);
  await wait(450);
  const after=await toggle();
  console.log('menu',before,after);
  assert(before>after);
  // Dragged by hand: the same window of the same size all the way, the listening ring stays, the button goes along
  overlay.webContents.send('ywon:event',{type:'mic',open:true,speaking:false,wake:true});
  await check(()=>js(overlay,'document.getElementById("mic").classList.contains("on")'));
  await js(overlay,'dispatchEvent(new Event("resize"))'); // the button gets its real place back
  await wait(6000);
  const real=screen.getCursorScreenPoint,from=overlay.getBounds(),hand={x:from.x+60,y:from.y+90},distance=async()=>bar.getBounds().x+await toggle()-overlay.getBounds().x;
  screen.getCursorScreenPoint=()=>({...hand});
  ipcMain.emit('overlay:drag',{sender:overlay.webContents},'start');
  let away=0;
  const eye=setInterval(()=>{if(overlay.isDestroyed()||!overlay.isVisible())away++},20);
  for(let i=0;i<25;i++){hand.x+=12;hand.y+=2;await wait(30)}
  await wait(100);
  const gap=await distance();
  ipcMain.emit('overlay:drag',{sender:overlay.webContents},'end');
  await wait(6000); // the page has measured itself again
  clearInterval(eye);
  screen.getCursorScreenPoint=real;
  assert(!away&&find('overlay.html')===overlay,'the character must not disappear after dragging');
  const to=overlay.getBounds(),rest=await distance();
  console.log('dragged',from,to,'button',gap,rest);
  assert(Math.abs(to.x-from.x-300)<=2&&Math.abs(to.width-from.width)<=3&&Math.abs(to.height-from.height)<=3); // a scaled display rounds the size
  assert(Math.abs(rest-gap)<=3,'the button must not jump');
  assert(await js(overlay,'document.getElementById("mic").classList.contains("on")'),'the ring must stay');
  overlay.setPosition(10,50);
  ipcMain.emit('overlay:anchors',{sender:overlay.webContents},null);
  await wait(300);
  await js(bar,'document.getElementById("toggle").click();document.querySelector("[data-act=write]").click()');
  await check(()=>bubble.isVisible());
  assert(bubble.getBounds().x>overlay.getBounds().x);
  console.log('bubble',bubble.getBounds());
  fs.writeFileSync(path.join(process.env.COUNCIL_YWON_PROFILE,'bubble.png'),(await bubble.webContents.capturePage()).toPNG());
  await js(bubble,'document.querySelector("textarea").value="замолчи";document.querySelector("form").requestSubmit()');
  await check(()=>js(bubble,'document.body.innerText.includes("Озвучка остановлена")'));
  const card=await check(()=>find('confirm.html'));
  await check(()=>card.isVisible());
  await wait(750);
  assert(await js(card,'document.body.innerText.includes("Тест интерфейса")'));
  await js(card,'Array.from(document.querySelectorAll("button")).find(b=>b.innerText==="Нет").click()');
  await check(()=>!card.isVisible());
  // Use the actual quickbar and menu callbacks without taking over the physical mouse.
  let menu;
  Menu.prototype.popup=function(){menu=this};
  const select=async label=>{
    menu=null;
    ipcMain.emit('quickbar:press',{sender:bar.webContents},'view',10,10);
    assert(menu);
    menu.items.find(item=>item.label.startsWith(label)).click();
  };
  await select('Реактор');
  const reactor=await check(()=>find('reactor.html'));
  await check(()=>js(reactor,'!!window.__ywonReactor'));
  await check(()=>overlay.isDestroyed());
  await select('Большой');
  await check(()=>reactor.isDestroyed());
  await select('Персонаж');
  const large=await check(()=>find('overlay.html'));
  await check(()=>js(large,'!!window.__ywonView'));
  await check(()=>bar.isVisible());
  const b=large.getBounds(),wa=screen.getDisplayMatching(b).workArea;
  assert(Math.abs(b.width-380)<=2);
  await js(bar,'document.querySelector("[data-act=write]").click()');
  await check(()=>bubble.isVisible());
  await wait(300);
  const bounds=bubble.getBounds();
  assert(bounds.x>=wa.x-1&&bounds.x+bounds.width<=wa.x+wa.width+1);
  assert(bounds.y>=wa.y-1&&bounds.y+bounds.height<=wa.y+wa.height+1);
  console.log('large',b,'bubble',bounds);
  // The small one: thin lines of the face, the ring is small. Then the man: his own model, and the voice follows from the server
  const settings=require('./main.cjs').settings;
  const picture=async(w,name)=>{
    w.webContents.send('ywon:event',{type:'mic',open:true,speaking:false,wake:true});
    await wait(2500);
    fs.writeFileSync(path.join(process.env.COUNCIL_YWON_PROFILE,name),(await w.webContents.capturePage()).toPNG());
    assert(await js(w,'document.getElementById("mic").getBoundingClientRect().width')<=7,'the ring must be small');
  };
  await select('Маленький');
  await check(()=>large.isDestroyed());
  const small=await check(()=>find('overlay.html'));
  await check(()=>js(small,'!!window.__ywonView'));
  await picture(small,'small.png');
  await select('Мужской');
  await check(()=>small.isDestroyed());
  const man=await check(()=>find('overlay.html'));
  await check(()=>js(man,'!!window.__ywonView'));
  assert.deepEqual(await js(man,'__ywonView.chains.map(c=>c.name)'),['tail'],'he has a tail and no long ears');
  await check(()=>/-male_|-m\d$/.test(settings().voiceId));
  await picture(man,'man.png');
  console.log('man',settings().characterId,settings().voiceId,man.getBounds());
  console.log('OK');app.exit(0);
}).catch(e=>{console.error(e.message);app.exit(1)});
