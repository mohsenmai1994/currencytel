'use strict';
// Independent replacement source. API docs: https://biquote.io/docs/
// Enable public publication only after confirming redistribution rights.
const fs = require('node:fs/promises');
const path = require('node:path');
const OUTPUT = path.resolve(__dirname, '../../data/forex-calendar.json');
const API = 'https://biquote.io/api/calendar';
const DAY = 86400000;
const CURRENCIES = new Set('USD EUR GBP JPY AUD NZD CAD CHF CNY'.split(' '));
const COUNTRIES = 'US,EU,GB,JP,AU,NZ,CA,CH,CN,AT,BE,HR,CY,EE,FI,FR,DE,GR,IE,IT,LV,LT,LU,MT,NL,PT,SK,SI,ES,BG';
const LIMIT = 500;
const SCALE = {thousands:'K', millions:'M', billions:'B', trillions:'T'};
function week(now) {
  const d = new Date(now); d.setUTCHours(0,0,0,0);
  return +d - d.getUTCDay()*DAY; // Sunday 00:00 UTC, exclusive next Sunday.
}
function format(v, unit, multiplier) {
  if (typeof v !== 'number' || !Number.isFinite(v)) return null;
  const n = String(v); // documented display scale, never multiply out.
  const suffix = SCALE[multiplier] || '';
  return n + suffix + (unit === 'percent' ? '%' : unit === 'basispoints' ? ' bps' : '');
}
function normalize(raw, start, now) {
  if (!Array.isArray(raw)) throw Error('Expected calendar array');
  const stamp = new Date(now).toISOString(), out = [], seen = new Set();
  for (const r of raw) {
    if (!r || typeof r !== 'object') throw Error('Invalid event row');
    if (!CURRENCIES.has(r.currency)) continue;
    if (typeof r.name !== 'string' || !r.name.trim() || typeof r.time !== 'string' || !/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/i.test(r.time)) throw Error('Invalid calendar title/time');
    const ms = Date.parse(r.time);
    if (!Number.isFinite(ms)) throw Error('Invalid timestamp');
    if (ms < start || ms >= start + 7*DAY) continue;
    const time = new Date(ms).toISOString();
    const title = r.name.trim().slice(0,200);
    const eventKey = JSON.stringify([r.currency,title,time,r.countryCode,r.period,r.eventId]);
    if (seen.has(eventKey)) continue;
    seen.add(eventKey);
    const unit = typeof r.unit === 'string' ? r.unit : null;
    const multiplier = typeof r.multiplier === 'string' ? r.multiplier : null;
    const timeMode = ['exact','date','notime','tentative'].includes(r.timeMode) ? r.timeMode : 'unknown';
    const type = ['event','indicator','holiday'].includes(r.type) ? r.type : 'unknown';
    const actual = ms <= now && type !== 'holiday' ? format(r.actual,unit,multiplier) : null;
    out.push({title,currency:r.currency,time,
      impact:type==='holiday'?'holiday':['high','medium','low'].includes(r.importance)?r.importance:'unknown',
      forecast:type==='holiday'?null:format(r.forecast,unit,multiplier),
      previous:type==='holiday'?null:format(r.previous,unit,multiplier),actual,
      revisedPrevious:type==='holiday'?null:format(r.revisedPrevious,unit,multiplier),
      countryCode:r.countryCode||null, unit,multiplier,timeMode,type,period:r.period||null,
      ...(actual!==null?{actualSource:'biquote',actualFetchedAt:stamp}:{})});
  }
  if (!out.length) throw Error('No current weekly events');
  return out.sort((a,b)=>a.time.localeCompare(b.time)||a.currency.localeCompare(b.currency)||a.title.localeCompare(b.title));
}
async function readDay(fetcher, from) {
  const query = new URLSearchParams({from:new Date(from).toISOString(),to:new Date(from+DAY-1).toISOString(),countries:COUNTRIES,limit:String(LIMIT)});
  const r = await fetcher(API+'?'+query,{headers:{Accept:'application/json'},redirect:'error',signal:AbortSignal.timeout(12000)});
  if (!r.ok) throw Error('biquote HTTP '+r.status);
  const maxBytes = 2*1024*1024;
  if (Number(r.headers.get('content-length')) > maxBytes) throw Error('Response too large');
  const reader = r.body.getReader(), chunks=[]; let bytes=0;
  try {while(true){const {done,value}=await reader.read();if(done)break;bytes+=value.byteLength;if(bytes>maxBytes){await reader.cancel();throw Error('Response too large');}chunks.push(Buffer.from(value));}} finally {reader.releaseLock();}
  const rows = JSON.parse(Buffer.concat(chunks).toString('utf8'));
  if (!Array.isArray(rows) || rows.length>=LIMIT) throw Error('Invalid or possibly truncated calendar response');
  return rows;
}
async function collect({fetcher=globalThis.fetch,now=Date.now()}={}) {
  const start=week(now);
  const days=await Promise.all(Array.from({length:7},(_,i)=>readDay(fetcher,start+i*DAY)));
  const events=normalize(days.flat(),start,now);
  const actualCount=events.filter(e=>e.actual!==null).length;
  const elapsedIndicators=events.filter(e=>e.type==='indicator'&&e.timeMode==='exact'&&Date.parse(e.time)<=now).length;
  const stamp=new Date(now).toISOString();
  return {ok:true,schema_version:1,source:'biquote',fetchedAt:stamp,
    actualStatus:actualCount?'partial':'unavailable',actualMatched:0,actualCount,actualFetchedAt:actualCount?stamp:null,
    forecastCount:events.filter(e=>e.forecast!==null).length,previousCount:events.filter(e=>e.previous!==null).length,
    elapsedIndicators, revisedPreviousCount:events.filter(e=>e.revisedPrevious!==null).length,events};
}
async function run({output=OUTPUT,fetcher=globalThis.fetch,now=Date.now(),logger=console}={}) {
  const s=await collect({fetcher,now});
  logger.log(`biquote: ${s.events.length} events; Actual ${s.actualCount}; Forecast ${s.forecastCount}; Previous ${s.previousCount}; Revised ${s.revisedPreviousCount}; elapsed timed indicators ${s.elapsedIndicators}`);
  if(s.elapsedIndicators>=3 && !s.actualCount) throw Error('No Actual values for elapsed indicators; existing snapshot preserved');
  await fs.mkdir(path.dirname(output),{recursive:true});
  const temp=output+'.'+process.pid+'.tmp';
  try {await fs.writeFile(temp,JSON.stringify(s,null,2)+'\n',{flag:'wx'});await fs.rename(temp,output);} finally {await fs.rm(temp,{force:true});}
  return s;
}
if(require.main===module)run().catch(e=>{console.error(e.message+'; existing snapshot preserved.');process.exitCode=1;});
module.exports={week,format,normalize,collect,run};
