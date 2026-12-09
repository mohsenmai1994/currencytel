'use strict';
// Read only the published calendar cells. Never infer Actual from Forecast or Previous.
const PAGE='https://www.forexfactory.com/calendar?week=this';
const MONTHS=['jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'];
function plain(html){return String(html||'').replace(/<!--[^]*?-->/g,'').replace(/<\/?(?:script|style)\b[^>]*>[^]*?<\/(?:script|style)\s*>/gi,'').replace(/<[^>]*>/g,' ').replace(/&(?:#(\d+)|#x([\da-f]+)|([a-z]+));/gi,(m,d,h,n)=>{if(d||h){const code=parseInt(d||h,h?16:10);return code>0&&code<=0x10ffff?String.fromCodePoint(code):'';}return ({amp:'&',lt:'<',gt:'>',quot:'"',apos:"'",nbsp:' ',minus:'−',ndash:'–',mdash:'—'})[n.toLowerCase()]??m;}).replace(/\s+/g,' ').trim();}
function classes(attrs){return (/\bclass\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/i.exec(attrs)||[]).slice(1).find(x=>x!==undefined)?.split(/\s+/)||[];}
function cell(row,kind){for(const m of row.matchAll(/<td\b([^>]*)>([\s\S]*?)<\/td\s*>/gi)){if(classes(m[1]).some(c=>c===`calendar__${kind}`||c===`calendar_${kind}`||c===kind))return m[2];}return '';}
function monthDay(s){const m=/\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{1,2})\b/i.exec(s);if(!m)return null;const day=Number(m[2]);return day>=1&&day<=31?`${MONTHS.indexOf(m[1].slice(0,3).toLowerCase())+1}-${day}`:null;}
function clock(s){const m=/^(\d{1,2}):(\d{2})\s*(am|pm)?$/i.exec(s);if(!m)return null;let h=Number(m[1]),min=Number(m[2]);if(min>59||h>23||(m[3]&&(h<1||h>12)))return null;if(m[3])h=h%12+(m[3].toLowerCase()==='pm'?12:0);return `${h}:${min}`;}
function canonical(s){return s.normalize('NFKC').replace(/[’‘]/g,"'").replace(/\s+/g,' ').trim().toLowerCase();}
function key(currency,title,day,time){return JSON.stringify([currency,canonical(title),day,time]);}
function numeric(s){return s.length<=40&&/^(?:[<>≤≥]?\s*[+−-]?(?:\d+(?:[,.]\d+)*|\.\d+)\s*(?:%|[KMBT]|bps)?|\d+\s*-\s*\d+\s*-\s*\d+)$/i.test(s)?s:null;}
function parsePage(html){
  const visible=plain(html);
  // Read the timezone advertised by the page, rather than assuming server time.
  const zone=/Calendar\s+Time\s+Zone\s*:\s*([A-Za-z_]+(?:\/[A-Za-z_+\-]+){0,2})\b/i.exec(visible)?.[1];
  if(!zone)throw Error('calendar timezone missing');
  const fmt=new Intl.DateTimeFormat('en-US',{timeZone:zone,year:'numeric',month:'numeric',day:'numeric',hour:'numeric',minute:'numeric',hourCycle:'h23'});
  const printed=/Printed\s+([A-Za-z]+\s+\d{1,2},?\s+\d{4})\b/i.exec(visible)?.[1];
  const printedAt=printed?Date.parse(printed+' UTC'):NaN;
  if(!Number.isFinite(printedAt))throw Error('calendar print date missing');
  const rows=new Map();let day=null,time=null,seen=0;
  for(const m of html.matchAll(/<tr\b([^>]*)>([\s\S]*?)<\/tr\s*>/gi)){
    const cs=classes(m[1]);if(!cs.some(c=>c==='calendar__row'||c==='calendar_row'||c==='calendar__row--day-breaker'))continue;
    if(cs.some(c=>c.includes('grey')||c.includes('detail')||c.includes('graph')))continue;
    const row=m[2], dateText=plain(cell(row,'date'));
    const d=monthDay(dateText)||(cs.includes('calendar__row--day-breaker')?monthDay(plain(row)):null);
    if(d&&d!==day){day=d;time=null;}
    const t=plain(cell(row,'time'));if(t)time=clock(t); // All Day / Tentative must never inherit a prior time.
    const currency=plain(cell(row,'currency')).toUpperCase();
    const titleCell=cell(row,'event');const titleSpan=[...titleCell.matchAll(/<span\b([^>]*)>([\s\S]*?)<\/span\s*>/gi)].find(x=>classes(x[1]).includes('calendar__event-title'));const title=plain(titleSpan?titleSpan[2]:titleCell);
    if(!day||!time||!title||!(/^[A-Z]{3}$/.test(currency)))continue;
    seen++;const actual=numeric(plain(cell(row,'actual')));const k=key(currency,title,day,time);
    if(!rows.has(k))rows.set(k,actual);else if(rows.get(k)!==actual)rows.set(k,null); // conflicting duplicates are ambiguous.
  }
  if(!seen)throw Error('calendar table not found');
  return {rows,fmt,printedAt};
}
function mergeActual(events,page,now){
  if(!Number.isFinite(page.printedAt)||Math.abs(now-page.printedAt)>2*86400000)throw Error('calendar page is old');
  const counts=new Map();const ks=events.map(e=>{const p=Object.fromEntries(page.fmt.formatToParts(new Date(e.time)).map(x=>[x.type,x.value]));const k=key(e.currency,e.title,`${+p.month}-${+p.day}`,`${+p.hour}:${+p.minute}`);counts.set(k,(counts.get(k)||0)+1);return k;});
  let matched=0;const out=events.map((e,i)=>{const k=ks[i];if(counts.get(k)!==1||!page.rows.has(k))return e;matched++;const value=page.rows.get(k);return !e.actual&&value&&Date.parse(e.time)<=now?{...e,actual:value,actualSource:'Forex Factory calendar'}:e;});
  if(!matched)throw Error('no matching calendar events');
  return {events:out,matched};
}
module.exports={PAGE,parsePage,mergeActual};
