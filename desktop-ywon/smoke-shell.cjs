// The window, the tray and who stays when something is closed. Run through desktop-ywon/smoke.py: a disposable server and profile.
const {app,BrowserWindow,screen}=require('electron');
if(process.env.COUNCIL_SMOKE!=='1')throw Error('Run python desktop-ywon/smoke.py');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {firstBounds,savedBounds}=require('./shell.cjs');
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const find=part=>BrowserWindow.getAllWindows().find(w=>w.webContents.getURL().includes(part));
const check=async (fn,seconds=20)=>{
  for(let i=0;i<seconds*7;i++){const result=await fn();if(result)return result;await wait(150)}
  throw Error('Timeout: '+fn);
};
const main=require('./main.cjs');
const page=(method,url,body)=>main.shell().main.webContents.executeJavaScript(
  `fetch(${JSON.stringify(url)},{method:${JSON.stringify(method)},headers:{'Content-Type':'application/json'},body:${body?`JSON.stringify(${JSON.stringify(body)})`:'undefined'}}).then(r=>r.status)`);
const character=()=>find('overlay.html');
app.whenReady().then(async()=>{
  // Places: moderate and centred at first, back on the screen when the display is gone
  const area={x:0,y:0,width:1366,height:728};
  const first=firstBounds(area);
  assert(Math.abs(first.x*2+first.width-1366)<=1&&Math.abs(first.y*2+first.height-728)<=1);
  assert.equal(savedBounds({x:3000,y:100,width:900,height:700},[{workArea:area}]),null);
  const back=savedBounds({x:700,y:300,width:1000,height:700},[{workArea:area}]);
  assert(back.x+back.width<=1366&&back.y+back.height<=728);

  await check(()=>main.shell()?.windowOpen());
  const shell=main.shell(),w=shell.main,wa=screen.getPrimaryDisplay().workArea,b=w.getBounds();
  console.error('window',b,'work area',wa);
  assert(Math.abs(b.x*2+b.width-wa.x*2-wa.width)<=12&&Math.abs(b.y*2+b.height-wa.y*2-wa.height)<=12); // a scaled display rounds the size
  assert(b.width<=1280&&b.height<=840&&b.width<wa.width&&b.height<wa.height);
  await check(character);
  await check(()=>w.webContents.executeJavaScript('!!document.querySelector(".app-shell")'));
  await wait(1500);
  fs.writeFileSync(path.join(process.env.COUNCIL_YWON_PROFILE,'window.png'),(await w.webContents.capturePage()).toPNG());

  // Maximized is remembered, the close button goes to the tray, and the character stays: AI Council still runs
  w.maximize();
  await check(()=>shell.state.maximized);
  w.close();
  await check(()=>!w.isDestroyed()&&!w.isVisible());
  await wait(3000);
  assert(character()?.isVisible(),'the character must stay while AI Council is in the tray');
  assert(shell.tray&&!shell.tray.isDestroyed());
  shell.open();
  await check(()=>w.isVisible()&&w.isMaximized());
  await check(character);

  // A section asked by the server opens in the same window
  assert.equal(await page('POST','/api/assistant/overlay/open-main?section=settings:character'),200);
  await check(()=>w.webContents.executeJavaScript('!!document.querySelector("dialog.settings-dialog")'));
  await wait(1200);
  fs.writeFileSync(path.join(process.env.COUNCIL_YWON_PROFILE,'settings.png'),(await w.webContents.capturePage()).toPNG());

  // Settings from the server reach the character, and back
  assert.equal(await page('PUT','/api/assistant/character',{size:'small',mode:'reactor'}),200);
  await check(()=>find('reactor.html')&&main.settings().size==='small');
  assert.equal(await page('PUT','/api/assistant/character',{mode:'character'}),200);
  await check(()=>character()?.isVisible());
  // Another size is another window. There is no moment without a character on the screen
  await check(()=>character().arrived);
  let empty=0,looks=0;const seen=[];
  const eye=setInterval(()=>{looks++;if(!BrowserWindow.getAllWindows().some(x=>/overlay\.html/.test(x.webContents.getURL())&&x.isVisible()))empty++;
    const now=BrowserWindow.getAllWindows().filter(x=>/overlay\.html/.test(x.webContents.getURL())).map(x=>`${x.id}${x.isVisible()?'+':'-'}`).join(' ');if(seen.at(-1)!==now)seen.push(now)},30);
  const before=character().id;
  assert.equal(await page('PUT','/api/assistant/character',{size:'large'}),200);
  await check(()=>{const c=BrowserWindow.getAllWindows().filter(x=>/overlay\.html/.test(x.webContents.getURL()));return c.length===1&&c[0].id!==before&&c[0].arrived});
  clearInterval(eye);
  assert(looks>5&&!empty,`the character was away ${empty} times of ${looks}: ${seen.join(' | ')}`);

  assert.equal(await page('PUT','/api/assistant/permissions',{target_mode:process.env.COUNCIL_SMOKE_TARGET}),200);
  await check(()=>shell.desk.attached&&shell.desk.alive);
  // The window goes to the tray, and the attached program is closed long ago: AI Council runs, so the character stays
  {
    w.close();
    await check(()=>!w.isDestroyed()&&!w.isVisible());
    const {since,aliveAt,hosted}=shell;
    Object.assign(shell,{since:0,aliveAt:0,hosted:()=>false});
    shell.refresh();
    await wait(1500);
    assert(shell.characterAllowed()&&character()?.isVisible(),'the character must not leave together with the window');
    Object.assign(shell,{since,aliveAt});delete shell.hosted;
    shell.open();
    await check(()=>w.isVisible());
  }

  // Attached to an open program: the window is closed for good, the character stays
  assert.equal(await page('PUT','/api/desktop/settings',{close_to_tray:false}),200);
  await check(()=>shell.desk.attached&&shell.desk.alive&&!shell.desk.close_to_tray);
  w.close();
  await check(()=>w.isDestroyed());
  await wait(4000);
  assert(character(),'the character must stay with the attached program');
  assert(shell.alone()&&!shell.tray,'without AI Council there is only the character');
  // The program is closed: the character leaves after a moment and not after half a minute
  const {since,aliveAt}=shell;
  Object.assign(shell,{since:0,aliveAt:Date.now()-1000});shell.desk.alive=false;
  assert(shell.characterAllowed(),'a program may swap its windows');
  shell.aliveAt=Date.now()-3000;
  assert(!shell.characterAllowed());
  Object.assign(shell,{since,aliveAt});shell.desk.alive=true;
  // From the tray the window comes back, and after detaching the app closes completely
  shell.open('settings:character');
  await check(()=>shell.windowOpen());
  await check(()=>shell.main.webContents.executeJavaScript('!!document.querySelector("dialog.settings-dialog")'));
  assert(shell.main.isMaximized());
  assert.equal(await page('PUT','/api/assistant/permissions',{target_mode:'ai_council'}),200);
  await check(()=>!shell.desk.attached);
  fs.writeFileSync(path.join(process.env.COUNCIL_YWON_PROFILE,'shell-ok'),'');
  setTimeout(()=>{console.error('the app must close with its window');app.exit(1)},8000).unref();
  shell.main.close();
}).catch(e=>{console.error(e.stack);app.exit(1)});
