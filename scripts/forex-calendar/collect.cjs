'use strict';
// Independent calendar collector: no publishing, no billing, no database or secrets.
const fs=require('node:fs/promises');
const path=require('node:path');
const {PAGE,parsePage,mergeActual}=require('./actual.cjs');
const FEED='https://nfs.faireconomy.media/ff_calendar_thisweek.json';
const OUTPUT=path.resolve(__dirname,'../../data/forex-calendar.json');
const MAX_BYTES=1024*1024, WEEK=7*86400000;
function text(v,n=200){return typeof v==='string'||typeof v==='number'?String(v).trim().slice(0,n):'';}
function normalize(raw,now=Date.now()){
  if(!Array.isArray(raw)||!raw.length||raw.length>2000)throw Error('Invalid or empty weekly feed');
  const out=[],seen=new Set();
  for(const item of raw){
    if(!item||typeof item!=='object')continue;
    const title=text(item.title),currency=text(item.country,8).toUpperCase(),date=text(item.date,48);
    if(!title||!(/^[A-Z]{3}$/.test(currency))||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})$/i.test(date))continue;
    const ms=Date.parse(date);if(!Number.isFinite(ms))continue;
    const impactRaw=text(item.impact,24).toLowerCase();
    const impact=['high','medium','low','holiday'].includes(impactRaw)?impactRaw:impactRaw==='non-economic'?'holiday':'unknown';
    const time=new Date(ms).toISOString(),key=JSON.stringify([title,currency,time]);
    if(seen.has(key))continue;seen.add(key);
    const actual=ms<=now?text(item.actual,40)||null:null;
    out.push({title,currency,time,impact,forecast:text(item.forecast,40)||null,previous:text(item.previous,40)||null,actual,...(actual?{actualSource:'Forex Factory feed',actualFetchedAt:new Date(now).toISOString()}: {})});
  }
  if(!out.length||!out.some(e=>Math.abs(Date.parse(e.time)-now)<=WEEK))throw Error('No current calendar events');
  return out.sort((a,b)=>a.time.localeCompare(b.time));
}
async function read(fetcher,url,accept,limit){
  const r=await fetcher(url,{headers:{Accept:accept},redirect:'error',signal:AbortSignal.timeout(12000)});
  if(!r.ok)throw Error('HTTP '+r.status);
  if(Number(r.headers.get('content-length'))>limit)throw Error('Response too large');
  const reader=r.body.getReader(),chunks=[];let size=0;
  try{while(true){const {done,value}=await reader.read();if(done)break;size+=value.byteLength;if(size>limit){await reader.cancel();throw Error('Response too large');}chunks.push(Buffer.from(value));}}finally{reader.releaseLock();}
  return Buffer.concat(chunks).toString('utf8');
}
const key=e=>JSON.stringify([e.currency,e.title,e.time]);
async function collect({fetcher=globalThis.fetch,now=Date.now(),previous=null,logger=console}={}){
  const [feed,html]=await Promise.allSettled([read(fetcher,FEED,'application/json',MAX_BYTES),read(fetcher,PAGE,'text/html',4*MAX_BYTES)]);
  if(feed.status!=='fulfilled')throw Error('Calendar feed: '+feed.reason.message);
  let events=normalize(JSON.parse(feed.value),now),matched=0,actualFetchedAt=null,htmlOk=false;
  const stamp=new Date(now).toISOString();
  if(html.status==='fulfilled'){
    try{const merged=mergeActual(events,parsePage(html.value),now);events=merged.events.map(e=>e.actualSource==='Forex Factory calendar'?{...e,actualFetchedAt:stamp}:e);matched=merged.matched;htmlOk=true;actualFetchedAt=stamp;}
    catch(error){logger.warn('Actual parser: '+error.message);}
  }else logger.warn('Actual page: '+html.reason.message);
  // Keep previous verified values for the EXACT same timed event, including on partial HTML success.
  const old=new Map((previous?.source==='Forex Factory'&&Array.isArray(previous.events)?previous.events:[]).filter(e=>e.actual&&e.actualSource&&Number.isFinite(Date.parse(e.actualFetchedAt))&&Date.parse(e.actualFetchedAt)<=now&&now-Date.parse(e.actualFetchedAt)<=WEEK).map(e=>[key(e),e]));
  let restored=0;
  events=events.map(e=>{const p=old.get(key(e));if(e.actual||!p||Date.parse(e.time)>now)return e;restored++;return {...e,actual:p.actual,actualSource:p.actualSource,actualFetchedAt:p.actualFetchedAt,actualStale:true};});
  const actualCount=events.filter(e=>e.actual!==null).length;
  const actualStatus=htmlOk?(restored?'partial':matched===events.length?'available':'partial'):restored?'cached':actualCount?'feed':'unavailable';
  return {ok:true,schema_version:1,source:'Forex Factory',fetchedAt:stamp,actualStatus,actualMatched:matched,actualCount,actualFetchedAt,events};
}
async function run({output=OUTPUT,fetcher=globalThis.fetch,now=Date.now(),logger=console}={}){
  let previous=null;try{previous=JSON.parse(await fs.readFile(output,'utf8'));}catch{}
  // Write only after a complete valid JSON feed. On failure leave prior snapshot byte-for-byte intact.
  const snapshot=await collect({fetcher,now,previous,logger});
  await fs.mkdir(path.dirname(output),{recursive:true});
  const temp=output+'.'+process.pid+'.tmp';
  try{await fs.writeFile(temp,JSON.stringify(snapshot,null,2)+'\n',{flag:'wx'});await fs.rename(temp,output);}finally{await fs.rm(temp,{force:true});}
  logger.log(`Forex Factory: ${snapshot.events.length} events; ${snapshot.actualCount} actual values; HTML matched ${snapshot.actualMatched}; status ${snapshot.actualStatus}`);
  return snapshot;
}
if(require.main===module)run().catch(error=>{console.error(error.message+'; existing snapshot preserved.');process.exitCode=1;});
module.exports={collect,run,normalize,FEED,PAGE};
