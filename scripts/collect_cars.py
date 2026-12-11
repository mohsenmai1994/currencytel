"""CurrencyTel domestic car quotes. Run only with written source permission.
Independent of market.json, history.json and publication schedules.
"""
import json
import os
import re
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen

OUT = Path(__file__).resolve().parents[1] / 'data' / 'cars.json'
SOURCES = {'ikco': 'https://car.ir/prices/iran-khodro', 'saipa': 'https://car.ir/prices/saipa'}
# Fixed trims/model years: never switch to another variant in the same history series.
MODELS = [
 ('car-207-auto-1405','ikco','پژو ۲۰۷ اتوماتیک مدل ۱۴۰۵','پژو 207i اتوماتیک مدل 1405'),
 ('car-dena-1405','ikco','دنا پلاس رینگ فولادی مدل ۱۴۰۵','دنا پلاس مدل 1405 با رینگ فولادی'),
 ('car-tara-v4-1405','ikco','تارا اتوماتیک V4 مدل ۱۴۰۵','ایران خودرو تارا اتوماتیک V4 مدل 1405'),
 ('car-soren-tu5p-1405','ikco','سورن پلاس TU5P فرمان برقی رینگ فولادی مدل ۱۴۰۵','سورن پلاس TU5P مدل 1405 فرمان برقی، رینگ فولادی'),
 ('car-rana-1405','ikco','رانا پلاس ترمز دیسکی مدل ۱۴۰۵','رانا پلاس مدل 1405 ترمز عقب دیسکی'),
 ('car-rira-1405','ikco','ری‌را مدل ۱۴۰۵','ری را ایران خودرو مدل 1405'),
 ('car-quick-s-1404','saipa','کوییک S مدل ۱۴۰۴','کوییک S مدل 1404'),
 ('car-saina-s-1405','saipa','ساینا S مدل ۱۴۰۵','ساینا S مدل 1405'),
 ('car-shahin-manual-1405','saipa','شاهین دنده‌ای مدل ۱۴۰۵','شاهین دنده ای مدل 1405'),
 ('car-sahand-s-1405','saipa','سهند S مدل ۱۴۰۵','سایپا سهند S مدل 1405'),
]
TRANS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك','01234567890123456789یک')
def norm(s):
    s=unicodedata.normalize('NFKC',s).translate(TRANS).lower().replace('\u200c',' ')
    s=re.sub(r'[\u200e\u200f\u202a-\u202e\ufeff]','',s)
    return ' '.join(re.sub(r'[,،:؛]',' ',s).split())

def identity(s):
    return re.sub(r'\s+','',norm(s))

class Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.rows=[]; self.row=None; self.cell=None; self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style'): self.skip+=1
        if self.skip:return
        if tag=='tr': self.row=[]; self.cell=None
        elif tag in ('td','th') and self.row is not None:self.cell=[]
        elif tag=='br' and self.cell is not None:self.cell.append(' ')
    def handle_endtag(self,tag):
        if tag in ('script','style') and self.skip:self.skip-=1;return
        if self.skip:return
        if tag in ('td','th') and self.cell is not None and self.row is not None:
            self.row.append(' '.join(self.cell)); self.cell=None
        elif tag=='tr' and self.row is not None:
            self.rows.append(self.row);self.row=None;self.cell=None
    def handle_data(self,s):
        if not self.skip and self.cell is not None and s.strip():self.cell.append(s.strip())

def quote(cell,now):
    s=norm(cell).replace('٬',',') # norm removes commas; spaces remain between groups
    # The price must explicitly be in toman, and must be followed by a recent age.
    m=re.search(r'(?<![\d.])([\d][\d ,٬]*?)\s*تومان',s)
    if not m:return None
    n=int(re.sub(r'[^0-9]','',m.group(1)))
    if not 100_000_000 <= n <= 30_000_000_000:return None
    rest=s[m.end():]
    age=re.search(r'(\d+)\s*(دقیقه|ساعت|روز)\s*پیش',rest)
    if age: minutes=int(age[1])*{'دقیقه':1,'ساعت':60,'روز':1440}[age[2]]
    elif 'لحظاتی پیش' in rest or 'هم اکنون' in rest or 'همین الان' in rest:minutes=0
    elif 'یک ساعت پیش' in rest:minutes=60
    elif 'یک روز پیش' in rest or 'دیروز' in rest:minutes=1440
    elif 'یک دقیقه پیش' in rest:minutes=1
    else:return None
    if minutes>48*60:return None
    # Age is relative and may be rounded by the source. received_at stays distinct.
    return {'value':n,'age_text':age[0] if age else rest.strip(), 'observed_at':(now-timedelta(minutes=minutes)).isoformat(timespec='seconds')}

def parse(html,group,now):
    t=Tables();t.feed(html);found={}; columns=None
    for row in t.rows:
        headers=[identity(c) for c in row]
        if 'نامخودرو' in headers and 'قیمتکارخانه' in headers and 'قیمتبازار' in headers:
            columns=tuple(headers.index(h) for h in ('نامخودرو','قیمتکارخانه','قیمتبازار'));continue
        if not columns or len(row)<=max(columns):continue
        name,factory,market=(row[i] for i in columns)
        for key,g,label,source_name in MODELS:
            if g!=group or identity(name)!=identity(source_name):continue
            q=quote(market,now)
            if q is None:continue
            f=quote(factory,now)
            item={'id':key,'category':'car','label':label,'brand':'ایران‌خودرو' if g=='ikco' else 'سایپا',
                  'value':q['value'],'unit':'تومان','received_at':now.isoformat(timespec='seconds'),
                  'price_observed_at':q['observed_at'],'source_age':q['age_text'],'source':'car.ir','source_url':SOURCES[g],
                  'data_status':'observed','social':False,'factory_price':f['value'] if f else None,
                  'factory_observed_at':f['observed_at'] if f else None}
            if key in found and found[key]!=item:found[key]=None # ambiguous rows are not guessed
            elif key not in found:found[key]=item
    return {k:v for k,v in found.items() if v}

def load():
    try:
        d=json.loads(OUT.read_text(encoding='utf-8'));return d if d.get('schema_version')==1 and d.get('source')=='car.ir' else {}
    except (OSError,ValueError,AttributeError):return {}

def atomic(data):
    OUT.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.cars-',suffix='.tmp',dir=OUT.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2);f.write('\n')
        os.replace(tmp,OUT)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def main():
    if os.environ.get('CAR_IR_AUTHORIZED')!='1':
        print('Car collection disabled: written source permission required.');return 0
    now=datetime.now(timezone.utc);old=load()
    try:
        checked=datetime.fromisoformat(old['checked_at']);
        if timedelta(0)<=now-checked<timedelta(minutes=55):print('Car collection: hourly interval not reached.');return 0
    except (KeyError,ValueError,TypeError):pass
    previous={r['id']:r for r in old.get('items',[]) if isinstance(r,dict) and 'id' in r}
    fresh={}
    for group,url in SOURCES.items():
        try:
            req=Request(url,headers={'User-Agent':'CurrencyTel/1.0 (authorized car price integration; https://currencytel.ir/)','Accept':'text/html'})
            with urlopen(req,timeout=12) as res:
                raw=res.read(8_000_001)
                if len(raw)>8_000_000:raise ValueError('HTML too large')
                html=raw.decode(res.headers.get_content_charset() or 'utf-8',errors='replace')
            rows=parse(html,group,now);fresh.update(rows);print(group, len(rows),'valid current quotes')
        except Exception as exc:print(group, type(exc).__name__,str(exc)[:200])
    # All-failure: retain prior quotes/history with original timestamps; checked_at limits retries.
    cutoff=now-timedelta(days=90)
    points=[]
    for p in old.get('points',[]):
        try:
            if datetime.fromisoformat(p['at'])>=cutoff:points.append(p)
        except (KeyError,ValueError,TypeError):pass
    current={}; observed={}
    for key,group,label,_ in MODELS:
        q=fresh.get(key); prev=previous.get(key)
        if q:
            # Baseline is the first genuinely recorded quote of the same Tehran source day.
            # A stale source quote cannot create a new day or a false price movement.
            day=(datetime.fromisoformat(q['price_observed_at'])+timedelta(hours=3,minutes=30)).date().isoformat()
            baseline=prev.get('day_open') if prev and prev.get('market_day')==day else None
            q['market_day']=day
            if isinstance(baseline,(int,float)) and baseline>0:
                q.update(day_open=baseline,day_open_at=prev.get('day_open_at'),day_change=q['value']-baseline,day_change_pct=round((q['value']/baseline-1)*100,4))
            else:
                q.update(day_open=q['value'],day_open_at=q['received_at'])
            # Do not manufacture history for unchanged old source quotes. Record changed values or a newly observed day.
            if not prev or prev.get('value')!=q['value'] or prev.get('price_observed_at','')[:10]!=q['price_observed_at'][:10]:observed[key]=q['value']
            current[key]=q
        elif prev:
            current[key]={**prev,'data_status':'cached'}
    if observed:points.append({'at':now.isoformat(timespec='seconds'),'stream':'cars','values':observed})
    data={'schema_version':1,'source':'car.ir','checked_at':now.isoformat(timespec='seconds'),
          'fetched_at':now.isoformat(timespec='seconds') if fresh else old.get('fetched_at'),
          'items':list(current.values()),'points':points[-2200:],
          'missing':[{'id':k,'label':label} for k,_,label,_ in MODELS if k not in current],
          'fresh_count':len(fresh),'expected_count':len(MODELS)}
    atomic(data);print(f'Cars: {len(fresh)}/{len(MODELS)} fresh, {len(current)} available')
    return 0 if fresh else 1

if __name__=='__main__':raise SystemExit(main())
