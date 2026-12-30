// The Vosk voice, twice as fast and ready in seconds. The model draws the sound in 10 steps, and each step runs the network
// twice: with the text and without it. All of them are unrolled in the file, so the short way is made by editing the graph:
// 5 steps of double length, the second run only in the first two. The recogniser hears the same words, the spectrum differs
// by 1.4 dB. The result is prepared once and kept in the cache; a model of another shape is used as it is.
import {createHash} from 'node:crypto';
import {existsSync,mkdirSync,readFileSync,readdirSync,renameSync,rmSync,statSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';

const STEPS=10,KEEP=[0,2,4,6,8],GUIDED=2;
const OUT=k=>`/matcha/decoder/Add_${2*k+1}_output_0`;

// ---------- Protobuf, only what the graph needs ----------
function varint(b,at){let v=0,m=1;for(;;){const c=b[at++];v+=(c&127)*m;if(c<128)return [v,at];m*=128}}
function* fields(b,from=0,to=b.length){
  while(from<to){
    const start=from;let tag,n;[tag,from]=varint(b,from);
    const kind=tag&7;let body=from;
    if(kind===0)[,from]=varint(b,from);
    else if(kind===1)from+=8;else if(kind===5)from+=4;
    else if(kind===2){[n,body]=varint(b,from);from=body+n}
    else throw Error('protobuf');
    yield {no:Math.floor(tag/8),kind,start,body,end:from};
  }
}
function number(v){const out=[];while(v>127){out.push(v%128|128);v=Math.floor(v/128)}out.push(v);return Buffer.from(out)}
const piece=(no,body)=>[number(no*8+2),number(body.length),body];
function node(b,f){
  const n={f,inputs:[],outputs:[],attributes:[]};
  for(const x of fields(b,f.body,f.end)){
    if(x.no===1)n.inputs.push(b.toString('utf8',x.body,x.end));
    else if(x.no===2)n.outputs.push(b.toString('utf8',x.body,x.end));
    else if(x.no===5)n.attributes.push(x);
  }
  return n;
}
// Names used inside the branches of a node
function inner(b,n,out=[]){
  for(const a of n.attributes)for(const x of fields(b,a.body,a.end))if(x.no===6||x.no===11)
    for(const y of fields(b,x.body,x.end))if(y.no===1){const m=node(b,y);out.push(...m.inputs);inner(b,m,out)}
  return out;
}
// The value of a constant, multiplied in place
function scale(b,n,by){
  for(const a of n.attributes)for(const t of fields(b,a.body,a.end))if(t.no===5){
    let type=0,raw=null;
    for(const x of fields(b,t.body,t.end)){if(x.no===2)[type]=varint(b,x.body);if(x.no===9)raw=x}
    if(raw&&type===1&&raw.end-raw.body===4){b.writeFloatLE(b.readFloatLE(raw.body)*by,raw.body);return true}
    if(raw&&type===11&&raw.end-raw.body===8){b.writeDoubleLE(b.readDoubleLE(raw.body)*by,raw.body);return true}
  }
  return false;
}
/** The same model with fewer steps, as pieces to write one after another. null: the model is not the one this was made for. */
export function shorten(b){
  const top=[...fields(b)],graph=top.find(f=>f.no===7);
  if(!graph)return null;
  const parts=[...fields(b,graph.body,graph.end)],nodes=parts.filter(f=>f.no===1).map(f=>node(b,f)),made=new Map();
  for(const n of nodes)for(const o of n.outputs)made.set(o,n);
  if(!made.has(OUT(STEPS-1))||made.has(OUT(STEPS)))return null;
  const instead=new Map();
  for(let i=0;i<KEEP.length;i++){
    const k=KEEP[i],next=KEEP[i+1]??STEPS,step=made.get(OUT(k)),move=step&&made.get(step.inputs[1]);
    const from=move?.inputs.map(x=>made.get(x));
    if(!from||from.length!==2||from.some(n=>!n))return null;
    const size=from.find(n=>!n.inputs.length),guide=from.find(n=>n.inputs.length===2);
    const plain=guide?.inputs.find(x=>x.includes('/estimator'));
    if(!size||!guide||!plain||!scale(b,size,next-k))return null;
    if(next-1!==k)instead.set(OUT(next-1),OUT(k));
    if(i>=GUIDED)instead.set(guide.outputs[0],plain);
  }
  const need=parts.filter(f=>f.no===12).map(f=>{const x=[...fields(b,f.body,f.end)].find(y=>y.no===1);return b.toString('utf8',x.body,x.end)});
  const live=new Set(),seen=new Set();
  while(need.length){
    const name=need.pop(),real=instead.get(name)??name;
    if(seen.has(real))continue;
    seen.add(real);
    const n=made.get(real);
    if(n&&!live.has(n)){live.add(n);need.push(...n.inputs,...inner(b,n))}
  }
  const body=[],byField=new Map(nodes.map(n=>[n.f,n]));
  for(const f of parts){
    const n=byField.get(f);
    if(!n){body.push(b.subarray(f.start,f.end));continue}
    if(!live.has(n))continue;
    if(!n.inputs.some(x=>instead.has(x))){body.push(b.subarray(f.start,f.end));continue}
    const changed=[];
    for(const x of fields(b,f.body,f.end))
      if(x.no===1)changed.push(...piece(1,Buffer.from(instead.get(b.toString('utf8',x.body,x.end))??b.toString('utf8',x.body,x.end))));
      else changed.push(b.subarray(x.start,x.end));
    body.push(...piece(1,Buffer.concat(changed)));
  }
  const size=body.reduce((n,p)=>n+p.length,0);
  return [...top.filter(f=>f!==graph).map(f=>b.subarray(f.start,f.end)),number(7*8+2),number(size),...body];
}

/** The path of the prepared model and how to open it. Without a cache folder, or for another model: the original. */
export async function fastVoice(path,cache,ort,options,log=()=>{}){
  const plain={path,options};
  if(!cache)return plain;
  const s=statSync(path),name=`vosk-${createHash('sha256').update(JSON.stringify([path,s.size,s.mtimeMs,KEEP,GUIDED,ort.env?.versions?.web??'',ort.env?.versions?.node??''])).digest('hex').slice(0,20)}.onnx`;
  const ready=join(cache,name),open={path:ready,options:{...options,graphOptimizationLevel:'disabled'}};
  if(existsSync(ready))return open;
  try{
    const short=shorten(readFileSync(path));
    if(!short){log('unknown voice model, used as it is');return plain}
    mkdirSync(cache,{recursive:true});
    for(const f of readdirSync(cache))if(/^vosk-.*\.onnx/.test(f))rmSync(join(cache,f),{force:true});
    const raw=ready+'.raw',tmp=ready+'.tmp';
    writeFileSync(raw,Buffer.concat(short));
    const session=await ort.InferenceSession.create(raw,{...options,graphOptimizationLevel:'extended',optimizedModelFilePath:tmp});
    rmSync(raw,{force:true});renameSync(tmp,ready);
    return {session};
  }catch(e){log('the voice was not prepared: '+(e?.message??e));return plain}
}

/** The pronunciation dictionary: two million sorted lines. Looking a word up takes microseconds, reading them all takes
 *  ten seconds and half a gigabyte. */
export class Dictionary{
  constructor(b){this.b=b}
  static from(b){
    // Sorted? A thousand places tell enough
    const d=new Dictionary(b);let last=null;
    for(let i=0;i<1000;i++){const at=d.line(Math.floor(b.length*i/1000)),w=d.word(at);if(last&&Buffer.compare(last,w)>0)return null;last=w}
    return d;
  }
  line(at){return at<=0?0:this.b.lastIndexOf(10,at-1)+1}
  word(at){let e=at;while(e<this.b.length&&this.b[e]!==32&&this.b[e]!==10)e++;return this.b.subarray(at,e)}
  get(word){
    const key=Buffer.from(word),b=this.b;let lo=0,hi=b.length;
    while(lo<hi){
      const at=this.line((lo+hi)>>>1);
      if(Buffer.compare(this.word(at),key)<0){const e=b.indexOf(10,at);lo=e<0?b.length:e+1}else hi=at;
    }
    let best=0,said;
    while(lo<b.length&&this.word(lo).equals(key)){
      let e=b.indexOf(10,lo);if(e<0)e=b.length;
      const m=/^\s*(\S+)\s+(\S+)\s+([\s\S]*)$/.exec(b.toString('utf8',lo,e)+'\n');
      if(m&&Number(m[2])>best){best=Number(m[2]);said=m[3]}
      lo=e+1;
    }
    return said;
  }
  has(word){return this.get(word)!==undefined}
}
