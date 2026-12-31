// Hearing and voice of the character: the original voice process (vendor/voice.cjs) and its hidden sound window.
// This file only decides when to listen and to whom the heard phrase goes. Sound never leaves the computer.
const {BrowserWindow,MessageChannelMain,systemPreferences,utilityProcess}=require('electron');
const {spawn}=require('node:child_process');
const fs=require('node:fs');
const {join}=require('node:path');
const rules=require('./vendor/rules.cjs');
const native=require('./native.cjs');
const vendor=join(__dirname,'vendor');
// These two engines take about a gigabyte each, and the voice process never unloads one
const heavy=voice=>/^(vosk|supertonic)-/.exec(voice||'')?.[1]??'';
const ANSWER=60000,SILENCE=12000,LONGEST=90000,DICTATION_SILENCE=30000,FOLLOW_UP=8000;
// What plain commands answer: ready beforehand, so that "громче" is answered at once
const READY={ru:['Готово.','Свернула.','Закрыла.','Громче.','Тише.','Звук выключен.','Звук включён.','Следующий.','Предыдущий.','Остановила.','Я здесь.'],
  en:['Done.','Closed.','Louder.','Quieter.']};
const plain=text=>text.replace(/```[\s\S]*?```/g,' ').replace(/https?:\/\/\S+/g,' ').replace(/[*_`#>|]+/g,'').trim();

class VoiceHost{
  // deps: profile, folders, settings(), language(), lock(window), heard(text,over), reply(answer), mic({open,speaking,wake}),
  //       speaking(on,text), listening(on), timing({pause,hearing,voice,sound}), failed(text), notice(text), noVoice(), ready(status)
  constructor(deps){
    this.deps=deps;
    this.proc=null;this.audio=null;this.caps=null;this.crashes=0;this.closed=false;
    this.mode='off';this.shownMode='answer';this.micState='';this.open=false;
    this.turn=null; // {id,kind:'talk'|'dict',to,hold,timer,until,over}; over: said over the answer, so it belongs to the last request
    this.talking=false;this.later=null; // an answer that came while the person was speaking over it
    this.lines=new Map();this.seq=0;this.wakeSent=null;this.sent={};
    this.locked=false;this.enabled=false;this.fromVoice=false;this.flushed=null;
    this.ptt={proc:null,key:null,held:false};
    this.stream=null; // the answer that is spoken while it is being written: {id,line}
    this.silent=0;this.took=null;this.usual=1000; // the clock: when the person fell silent, and how long an answer takes here
  }
  log(text){try{fs.appendFileSync(join(this.deps.profile,'voice.log'),text)}catch{}}
  voiceId(){const s=this.deps.settings();return this.deps.language()==='en'?s.voiceIdEn:s.voiceId}
  hears(){return !!(this.proc&&this.caps?.vad&&this.caps.stt)}
  speaks(){return rules.canSpeak(this.deps.settings().voiceEnabled,rules.ttsStateOf(this.caps,this.voiceId(),!!this.proc))}
  status(){return {running:!!this.proc,caps:this.caps,hears:this.hears(),speaks:this.speaks(),wake:!!this.wakeSent?.startsWith('true'),
    open:this.open,mode:this.mode,listening:this.turn?.kind??null}}
  // Follow the settings: `on` is whether the character is here at all
  sync(on=this.enabled){
    this.enabled=on;
    const s=this.deps.settings();
    if(!on||!s.voiceEnabled)this.stopProcess();
    else if(!this.proc)this.start();
    else this.sendChoice();
    this.syncWake();
    this.syncPtt(on&&s.voiceEnabled);
  }
  post(message,ports){try{this.proc?.postMessage(message,ports)}catch{}}
  sendChoice(){
    const s=this.deps.settings(),next={language:this.deps.language(),punct:s.punctuation,voice:this.voiceId()};
    const loaded=heavy(this.sent.voice);
    if(loaded&&heavy(next.voice)!==loaded){this.stopProcess();this.start();return}
    if(next.language!==this.sent.language)this.post({t:'set-language',language:next.language});
    if(next.punct!==this.sent.punct)this.post({t:'set-punct',on:next.punct});
    if(next.voice!==this.sent.voice||next.language!==this.sent.language)this.post({t:'set-voice',voice:next.voice});
    this.sent=next;
  }
  start(){
    const [own,second]=this.deps.folders,s=this.deps.settings();
    if(!own&&!second)return;
    const p=utilityProcess.fork(join(vendor,'voice.cjs'),[],{serviceName:'Ywon Voice',stdio:'pipe',
      env:{...process.env,COUNCIL_VOICE_CACHE:join(this.deps.profile,'cache','voice-fast')}});
    p.stdout?.on('data',d=>this.log(d));p.stderr?.on('data',d=>this.log(d));
    this.proc=p;this.caps=null;this.wakeSent=null;this.mode='off';
    this.sent={language:this.deps.language(),punct:s.punctuation,voice:this.voiceId()};
    p.on('message',m=>{if(p===this.proc)this.onMessage(m)});
    p.on('exit',code=>{
      this.log(`[${new Date().toISOString()}] voice process exit code ${code}\n`);
      if(p!==this.proc)return;
      this.forget();
      if(this.closed||!this.enabled)return;
      if(++this.crashes>5){this.deps.notice('Голос не запускается, подробности в voice.log. Ответы будут текстом.');return}
      setTimeout(()=>{if(!this.closed&&!this.proc)this.sync()},2000*this.crashes);
    });
    this.post({t:'init',modelsDir:own??second,bundledDir:own?second??null:null,voice:this.sent.voice,language:this.sent.language,punctuation:s.punctuation,
      voskWorker:join(vendor,'vosk-worker.cjs'),supertonicWorker:join(vendor,'supertonic-worker.cjs'),cacheDir:join(this.deps.profile,'cache','vosk-tts')});
    this.openAudio();
  }
  stopProcess(){
    const p=this.proc;
    this.endTurn();
    this.forget();
    p?.kill();
  }
  forget(){
    this.proc=null;this.caps=null;this.wakeSent=null;this.mode='off';this.talking=false;
    for(const text of this.lines.values())this.deps.failed(text);
    this.lines.clear();
    // Chromium surely closes the microphone together with the window
    if(this.audio&&!this.audio.isDestroyed())this.audio.destroy();
    this.audio=null;
    this.setMic(false,false);
    this.deps.speaking(false);
  }
  openAudio(){
    if(this.audio&&!this.audio.isDestroyed())return;
    // macOS asks the user once. Without this question the page would hear only silence
    if(native.mac&&process.env.COUNCIL_SMOKE!=='1'&&systemPreferences.getMediaAccessStatus('microphone')==='not-determined')void systemPreferences.askForMediaAccess('microphone');
    const w=new BrowserWindow({show:false,width:200,height:100,skipTaskbar:true,focusable:false,title:'AI Council — звук',
      webPreferences:{preload:join(vendor,'preload-audio.cjs'),contextIsolation:true,sandbox:true,nodeIntegration:false,backgroundThrottling:false}});
    this.audio=w;
    this.deps.lock(w);
    w.webContents.on('render-process-gone',()=>{if(this.audio===w){this.audio=null;w.destroy();this.setMic(false,false);if(this.proc)this.openAudio()}});
    // Headphones were unplugged or the sound of Windows restarted: a broken context never comes back by itself, the
    // character would stay deaf. A new window gets the device that is there now
    w.webContents.on('console-message',e=>{
      if(this.audio!==w||!/AudioContext encountered an error/.test(e.message))return;
      this.audio=null;w.destroy();this.setMic(false,false);
      this.log(`[${new Date().toISOString()}] sound restarted\n`);
      setTimeout(()=>{if(this.proc&&!this.closed)this.openAudio()},1000);
    });
    w.webContents.once('did-finish-load',()=>{
      if(!this.proc||this.audio!==w)return;
      const {port1,port2}=new MessageChannelMain();
      this.post({t:'audio-port'},[port1]);
      w.webContents.postMessage('audio:port',null,[port2]);
    });
    void w.loadURL('ywon://app/audio.html'+(process.env.COUNCIL_MUTE==='1'?'?mute=1':''));
  }
  isAudio(wc){return !!wc&&!!this.audio&&!this.audio.isDestroyed()&&wc.id===this.audio.webContents.id}
  setMic(open,speaking){
    if(this.mode!=='off')this.shownMode=this.mode;
    this.open=open;
    const now={open,speaking:open&&speaking,wake:open&&this.shownMode==='wake'},key=JSON.stringify(now);
    if(key===this.micState)return;
    this.micState=key;
    this.deps.mic(now);
  }
  // ---------- The name ----------
  wakeAllowed(){const s=this.deps.settings();return this.enabled&&s.wakeName&&s.voiceEnabled&&s.mode!=='quiet'&&!this.locked&&!!this.caps?.kws}
  syncWake(){
    if(!this.proc||!this.caps)return;
    const s=this.deps.settings(),on=this.wakeAllowed();
    const reply=s.wakeReply?rules.wakeReplies({language:this.deps.language(),address:s.address,userName:s.userName}):[];
    const key=`${on}:${s.bargeIn}:${s.wakeSensitivity}:${s.listenPauseMs}:${reply.join('|')}:${Object.values(s.sayStress).join(',')}`;
    if(key===this.wakeSent)return;
    this.wakeSent=key;
    this.post({t:'stress',words:s.sayStress});
    this.post({t:'wake',on,sensitivity:s.wakeSensitivity,reply});
    this.post({t:'barge',on:s.bargeIn});
    this.post({t:'set-pause',ms:s.listenPauseMs});
  }
  // ---------- Listening ----------
  listen(kind,{to=null,wake=false,hold=false,silence=SILENCE,over=false}={}){
    this.endTurn(false);
    const id=(kind==='dict'?'d':'t')+(++this.seq).toString(36);
    this.turn={id,kind,to,hold,silence,over,until:Date.now()+LONGEST,timer:null};
    this.post({t:'listen',on:true,id,wake,hold});
    this.alive();
    this.deps.listening(true);
  }
  alive(){
    const t=this.turn;
    if(!t)return;
    clearTimeout(t.timer);
    if(t.hold||this.talking&&t.kind==='dict')return;
    // Nobody is hurried while speaking. A television would speak forever
    t.timer=setTimeout(()=>this.finish(t),this.talking?Math.max(1000,t.until-Date.now()):t.silence);
  }
  // Silence for too long. What has been said by now still is the phrase, and only without any words the turn is over
  finish(t){
    if(this.turn!==t)return;
    this.flushed=t.id;
    this.post({t:'finish',id:t.id});
    t.timer=setTimeout(()=>{if(this.turn===t)this.endTurn()},15000);
  }
  endTurn(tell=true){
    const t=this.turn;
    if(!t)return;
    this.turn=null;
    clearTimeout(t.timer);
    if(tell)this.post({t:'listen',on:false,id:null});
    if(t.kind==='dict')t.to({on:false,text:null});
    this.deps.listening(false);
    const later=this.later;
    this.later=null;
    if(later&&tell)this.deps.reply(later); // nothing was said after all
  }
  // The answer waits while the person is speaking over the character. True: it is kept
  hold(answer){
    if(!this.turn?.over)return false;
    this.later=answer;
    return true;
  }
  // "Talk": one phrase to the character. False: there is nothing to hear with
  talk(options={}){
    if(!this.hears())return false;
    if(this.turn&&!options.hold){this.endTurn();return true}
    this.quiet();
    this.listen('talk',options);
    return true;
  }
  // The attached app has asked: listen as soon as the question has been said
  expect(){
    this.fromVoice=true;
    if(!this.hears())return;
    if(this.lines.size)this.asked=true;
    else this.listen('talk',{silence:ANSWER});
  }
  // Text into a field: phrase after phrase until it is stopped or 30 seconds of silence
  dictate(to){
    if(this.turn?.kind==='dict'){this.endTurn();return {ok:false,reason:'stopped'}}
    if(!this.hears())return {ok:false,reason:'voice'};
    this.quiet();
    this.listen('dict',{to,silence:DICTATION_SILENCE});
    to({on:true});
    return {ok:true};
  }
  // ---------- Speech ----------
  say(text){
    const clean=plain(text);
    if(!clean||!this.speaks())return false;
    clearTimeout(this.ack);
    const id='s'+(++this.seq).toString(36);
    this.lines.set(id,text);
    this.post({t:'speak',id,text:clean});
    return true;
  }
  // One more sentence of the answer that is still being written. True: it will be heard
  sayMore(id,text){
    if(this.turn?.over)this.dropped=id;
    if(this.stream?.id!==id){
      if(this.dropped===id||!this.speaks())return false;
      this.stream={id,line:'s'+(++this.seq).toString(36)};
      clearTimeout(this.ack);
      this.lines.set(this.stream.line,'');
    }
    const line=this.stream.line,clean=plain(text);
    if(!this.lines.has(line))return true; // stopped by the person: the rest is not spoken either
    this.lines.set(line,(this.lines.get(line)+' '+text).trim());
    if(clean)this.post({t:'speak-more',id:line,text:clean,last:false});
    return true;
  }
  // The answer is complete. True: it has been spoken this way
  sayEnd(id){
    if(!id||this.dropped===id)return !!id;
    if(this.stream?.id!==id)return false;
    this.post({t:'speak-more',id:this.stream.line,text:'',last:true});
    this.stream=null;
    return true;
  }
  // The answer takes long: a short word, so that the person knows they were heard. Where answers come in a second, it would
  // only get in the way of the answer
  waiting(){
    clearTimeout(this.ack);this.asking=Date.now();
    if(this.fromVoice&&this.speaks())this.ack=setTimeout(()=>this.post({t:'ack'}),this.usual>2000?500:1800);
  }
  answered(){
    if(!this.asking)return;
    this.usual=this.usual*.6+(Date.now()-this.asking)*.4;
    this.asking=0;
  }
  quiet(){
    clearTimeout(this.ack);
    if(this.stream){this.dropped=this.stream.id;this.stream=null}
    this.lines.clear();this.asked=false;this.took=null;
    this.post({t:'cancel'});
    if(this.audio&&!this.audio.isDestroyed())this.audio.webContents.send('audio:stop');
    this.deps.speaking(false);
  }
  stop(){this.fromVoice=false;this.later=null;this.endTurn();this.quiet()}
  rescan(){if(this.proc)this.post({t:'rescan'});else{this.crashes=0;this.sync()}}
  onMessage(m){
    const s=this.deps.settings();
    if(m.t==='ready'){
      this.caps=m.caps;this.crashes=0;
      this.syncWake();
      if(this.speaks()){
        const male=s.characterId==='ignis'; // the same rule as in commands.py
        this.post({t:'phrases',list:READY[this.deps.language()==='en'?'en':'ru'].map(p=>male?p.replace(/ла\./,'л.'):p)});
      }
      this.deps.ready?.(this.status());
    }else if(m.t==='wake-heard'){
      if(!this.wakeAllowed()||this.turn?.kind==='dict'){this.post({t:'wake-cancel'});return}
      const over=!!(m.over||this.lines.size||this.stream||this.asking);
      if(this.stream){this.dropped=this.stream.id;this.stream=null}
      this.lines.clear();clearTimeout(this.ack);this.deps.speaking(false);
      this.listen('talk',{wake:true,over});
    }else if(m.t==='mic-mode'){
      this.mode=m.mode;
      try{this.setMic(this.open,JSON.parse(this.micState||'{}').speaking===true)}catch{}
    }else if(m.t==='error'){
      this.log(`[${new Date().toISOString()}] ${m.text}\n`);
      this.deps.notice(String(m.text).slice(0,300));
    }else if(m.t==='vad'){
      this.setMic(this.open,m.speaking);
      this.talking=m.speaking;
      this.alive();
    }else if(m.t==='heard'){
      const t=this.turn;
      if(!t||m.id!==t.id)return;
      if(!m.text){
        // The key was released and nothing was said: the conversation is over. Otherwise it was a noise
        if(this.flushed===m.id){this.flushed=null;this.endTurn()}
        else this.post({t:'listen',on:true,id:t.id,wake:false});
        return;
      }
      this.flushed=null;
      if(t.kind==='dict'){t.to({on:true,text:m.text});this.alive();this.post({t:'listen',on:true,id:t.id});return}
      this.turn=null;this.later=null;clearTimeout(t.timer);
      this.fromVoice=true;
      this.silent=Date.now()-(m.sinceMs||0);
      this.took=m.sinceMs?{pause:Math.max(0,m.sinceMs-m.sttMs),hearing:m.sttMs}:null;
      this.deps.listening(false);
      this.post({t:'thinking',ms:8000}); // "...and one more thing" right after the phrase
      this.deps.heard(m.text,!!t.over);
    }else if(m.t==='speak-start'){
      this.answered();
      if(this.took){this.deps.timing({...this.took,voice:m.ttsMs,sound:Date.now()-this.silent});this.took=null}
      this.deps.speaking(true,this.lines.get(m.id));
    }
    else if(m.t==='speak-done'){
      const text=this.lines.get(m.id);
      this.lines.delete(m.id);
      if(text&&!m.interrupted&&m.played===false)this.deps.failed(text);
      else if(text&&!m.interrupted&&m.remainder)this.deps.failed(m.remainder);
      if(this.lines.size)return;
      this.deps.speaking(false);
      if(this.asked){this.asked=false;if(this.hears())this.listen('talk',{silence:ANSWER});return}
      // A conversation goes on without the name
      if(text&&!m.interrupted&&this.fromVoice&&s.keepListening&&this.hears()&&!this.turn)this.listen('talk',{silence:FOLLOW_UP});
    }
  }
  // ---------- Hold a key and talk ----------
  syncPtt(on){
    const key=this.deps.settings().pttKey,want=on&&key!=='off'&&!!native.keys&&process.env.COUNCIL_SMOKE!=='1'?key:null;
    if(want===this.ptt.key&&(this.ptt.proc||!want))return;
    this.ptt.proc?.kill();
    this.ptt={proc:null,key:want,held:false};
    if(!want)return;
    const p=spawn(native.keys,native.keyArgs(rules.PTT_VK[want]),{stdio:['pipe','pipe','ignore'],windowsHide:true}),ptt=this.ptt;
    ptt.proc=p;
    let buffer='';
    p.stdout.on('data',d=>{
      buffer+=d;
      for(let i;(i=buffer.indexOf('\n'))>=0;){const line=buffer.slice(0,i).trim();buffer=buffer.slice(i+1);if(ptt===this.ptt)this.onKey(line)}
    });
    p.on('error',()=>{});p.stdin.on('error',()=>{});
    p.on('exit',()=>{if(ptt===this.ptt)this.ptt={proc:null,key:null,held:false}});
  }
  onKey(line){
    if(line==='down'&&!this.ptt.held){
      this.ptt.held=true;
      if(this.turn?.kind==='dict')return;
      if(!this.talk({hold:true}))this.deps.noVoice();
    }else if(line==='up'&&this.ptt.held){
      this.ptt.held=false;
      const t=this.turn;
      if(t?.hold){t.hold=false;this.flushed=t.id;this.post({t:'flush',id:t.id});this.alive()}
    }
  }
  setLocked(on){this.locked=on;if(on)this.endTurn();this.syncWake()}
  dispose(){this.closed=true;this.enabled=false;this.ptt.proc?.kill();this.ptt.proc=null;this.stopProcess()}
}
module.exports={VoiceHost};
