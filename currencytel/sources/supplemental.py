"""Independent, bounded market feeds. No fabricated data or replacement of core quotes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET
import json
import logging
import os
import re
import requests

LOG = logging.getLogger(__name__)
MAX_ITEMS = 480  # clients still enforce 500; always prioritize the existing feed
MAX_BYTES = 8 * 1024 * 1024
ECB = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml'
TREASURY = 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml'
WB_PAGE = 'https://www.worldbank.org/en/research/commodity-markets'
TSE = 'https://cdn.tsetmc.com/api/'
PAIRS = ('EUR/USD','GBP/USD','USD/JPY','USD/CHF','USD/CAD','AUD/USD','NZD/USD',
         'EUR/GBP','EUR/JPY','EUR/CHF','EUR/CAD','GBP/JPY','AUD/JPY','USD/CNY','USD/INR','USD/TRY')
TENORS = {'1MONTH':'یک‌ماهه','3MONTH':'سه‌ماهه','6MONTH':'شش‌ماهه','1YEAR':'یک‌ساله',
          '2YEAR':'دوساله','5YEAR':'پنج‌ساله','10YEAR':'ده‌ساله','20YEAR':'بیست‌ساله','30YEAR':'سی‌ساله'}
METALS = {'aluminum':'آلومینیوم','copper':'مس','lead':'سرب','nickel':'نیکل','tin':'قلع','zinc':'روی'}
# Deliberately limited watchlist until the large-symbol data architecture is ready.
STOCKS = set('فولاد فملی خودرو خساپا شستا وبملت وتجارت وبصادر وپاسار فارس شپنا شبندر شتران شبریز شغدیر پارسان کگل کچاد کگهر ومعادن وغدیر تاپیکو حکشتی رمپنا اخابر همراه بوعلی نوری جم زاگرس پتروشیمی شیراز فخوز ذوب فاسمین فزر کحافظ غکورش غبشهر دعبید برکت دارو'.split())
INDEXES = {'32097828820363860':'شاخص کل بورس تهران','67130298613737946':'شاخص کل هم‌وزن بورس'}
SOURCES = {'ecb':('ECB','daily',7), 'treasury':('US Treasury','daily',7),
           'worldbank':('World Bank Pink Sheet','monthly',65),
           'tsetmc-stock':('TSETMC','exchange-close',7),'tsetmc-index':('TSETMC','exchange-close',7)}
SOURCE_URLS = {'ecb':'https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html',
               'treasury':'https://home.treasury.gov/treasury-daily-interest-rate-xml-feed',
               'worldbank':WB_PAGE,'tsetmc-stock':'https://www.tsetmc.com/','tsetmc-index':'https://www.tsetmc.com/'}


def now_utc():
    return datetime.now(timezone.utc)


def amount(value):
    try:
        if isinstance(value, bool): return None
        x = Decimal(str(value).strip().replace(',',''))
        return x if x.is_finite() and Decimal('0') < x <= Decimal('999999999999999') else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def day(value):
    try:
        raw = str(value).strip()
        d = datetime.strptime(raw, '%Y%m%d').date() if re.fullmatch(r'\d{8}',raw) else date.fromisoformat(raw[:10])
        return d
    except (ValueError,TypeError):
        return None


def recent(d, max_days, now=None):
    today = (now or now_utc()).date()
    return d is not None and today-timedelta(days=max_days) <= d <= today


def get(url, params=None, limit=MAX_BYTES):
    # No secrets; fixed HTTPS public endpoints. A broken response cannot poison the base feed.
    with requests.get(url, params=params, timeout=(5,10), stream=True,
                      headers={'User-Agent':'Mozilla/5.0 CurrencyTel/1.0','Accept':'*/*'}) as r:
        r.raise_for_status()
        chunks=[]; size=0
        for chunk in r.iter_content(65536):
            size += len(chunk)
            if size > limit: raise ValueError('response too large')
            chunks.append(chunk)
        return b''.join(chunks)


def quote(provider, key, label, category, value, unit, observed, stamp=None, previous=None):
    value = amount(value)
    if value is None: return None
    source,frequency,_ = SOURCES[provider]
    row = {'id':f'ct-{provider}-{key}', 'label':label, 'category':category,
           'value':str(value), 'unit':unit, 'received_at':(stamp or now_utc()).isoformat(timespec='seconds'),
           'social':False,'source':source,'source_id':provider,'source_date':observed,'source_url':SOURCE_URLS[provider],
           'frequency':frequency,'data_status':'observed'}
    if provider=='worldbank': row['source_license']='CC BY 4.0'; row['license_url']='https://creativecommons.org/licenses/by/4.0/'
    if provider=='ecb': row['method']='cross_rate_from_eur_reference'
    if previous is not None and observed and frequency=='exchange-close':
        prior=amount(previous)
        if prior is not None:
            change=value-prior
            row.update(day_change=str(change),day_change_pct=str((change/prior*100).quantize(Decimal('0.0001'))),
                       change_basis='previous_exchange_close')
    return row


def parse_ecb(body, stamp=None):
    stamp=stamp or now_utc()
    root=ET.fromstring(body)
    dated=[node for node in root.iter() if 'time' in node.attrib]
    if not dated: raise ValueError('ECB date missing')
    node=max(dated,key=lambda n:n.attrib['time'])
    observed=day(node.attrib['time'])
    if not recent(observed,7,stamp): raise ValueError('ECB date invalid or old')
    rates={'EUR':Decimal(1)}
    for child in node:
        c=child.attrib.get('currency'); v=amount(child.attrib.get('rate'))
        if c and v: rates[c]=v
    rows=[]
    for pair in PAIRS:
        base,target=pair.split('/')
        if base not in rates or target not in rates: continue
        v=(rates[target]/rates[base]).quantize(Decimal('0.000001'))
        item=quote('ecb',pair.lower().replace('/','-'),f'{pair} (مرجع روزانه)','forex',v,
                   f'{target}/{base}',observed.isoformat(),stamp)
        if item: rows.append(item)
    if not rows: raise ValueError('ECB no rates')
    return rows


def parse_treasury(body, stamp=None):
    stamp=stamp or now_utc(); root=ET.fromstring(body)
    entries=[]
    for node in root.iter():
        if node.tag.rsplit('}',1)[-1]!='properties': continue
        fields={x.tag.rsplit('}',1)[-1]:x.text for x in node}
        d=day(fields.get('NEW_DATE'))
        if recent(d,7,stamp): entries.append((d,fields))
    if not entries: raise ValueError('Treasury no recent date')
    observed, fields=max(entries,key=lambda pair:pair[0])
    rows=[]
    for key,label in TENORS.items():
        row=quote('treasury',key.lower(),f'بازده اوراق آمریکا {label} (روزانه)','bond',
                  fields.get('BC_'+key),'٪ سالانه',observed.isoformat(),stamp)
        if row: rows.append(row)
    if not rows: raise ValueError('Treasury no valid yields')
    return rows


def month(value):
    if isinstance(value,(datetime,date)): return value.date().replace(day=1) if isinstance(value,datetime) else value.replace(day=1)
    m=re.fullmatch(r'(\d{4})[Mm-](\d{1,2})',str(value).strip())
    try: return date(int(m.group(1)),int(m.group(2)),1) if m else None
    except ValueError: return None


def parse_worldbank(body, stamp=None):
    from openpyxl import load_workbook
    stamp=stamp or now_utc()
    wb=load_workbook(BytesIO(body),read_only=True,data_only=True)
    try:
        ws=wb['Monthly Prices']; columns={}; latest={}
        for row in ws.iter_rows(values_only=True):
            if not row: continue
            m=month(row[0]);
            if m is None:
                for i,cell in enumerate(row):
                    name=str(cell or '').strip().lower()
                    # exact publisher column title; no unrelated series or inferred unit
                    if name in METALS: columns[name]=i
                continue
            # The month is an observation period, not an intraday timestamp.
            if not recent(m,100,stamp) or m >= stamp.date().replace(day=1): continue
            for name,i in columns.items():
                v=amount(row[i]) if i<len(row) else None
                if v and (name not in latest or m>latest[name][0]): latest[name]=(m,v)
        rows=[]
        for name,(m,v) in latest.items():
            q=quote('worldbank',name,f'{METALS[name]} (میانگین ماهانه)','metal',v,'دلار/تن',m.strftime('%Y-%m'),stamp)
            if q: rows.append(q)
        if not rows: raise ValueError('World Bank columns or months missing')
        return rows
    finally: wb.close()


def fetch_worldbank():
    from bs4 import BeautifulSoup
    html=get(WB_PAGE,limit=2*1024*1024)
    for a in BeautifulSoup(html,'html.parser').select('a[href]'):
        url=urljoin(WB_PAGE,a['href']); parsed=urlsplit(url)
        if parsed.scheme=='https' and parsed.hostname=='thedocs.worldbank.org' and parsed.path.endswith('/CMO-Historical-Data-Monthly.xlsx'):
            return parse_worldbank(get(url))
    raise ValueError('World Bank workbook link not found')


def normalized_symbol(s):
    return str(s or '').strip().translate(str.maketrans('يك','یک')).replace('\u200c','')


def parse_stocks(payload, stamp=None):
    stamp=stamp or now_utc(); rows=[]; seen=set()
    for r in payload.get('marketwatch',[]):
        if not isinstance(r,dict): continue
        instrument=r.get('instrument') if isinstance(r.get('instrument'),dict) else {}
        symbol=normalized_symbol(r.get('lVal18AFC') or r.get('lva') or r.get('l18') or instrument.get('lVal18AFC'))
        code=str(r.get('insCode') or r.get('inscode') or r.get('ins_code') or instrument.get('insCode') or '')
        if symbol not in STOCKS or not re.fullmatch(r'\d{6,20}',code) or code in seen: continue
        observed=day(r.get('dEven') or r.get('deven'))
        if observed is not None and not recent(observed,7,stamp): continue
        # When the endpoint omits trading date, do not claim a current trading day or calculate its movement.
        q=quote('tsetmc-stock',code,f'{symbol} (قیمت پایانی)','stock',r.get('pClosing',r.get('pc')),
                'ریال/سهم',observed.isoformat() if observed else None,stamp,
                r.get('priceYesterday',r.get('py')))
        if q:
            if observed is None: q['market_status']='تاریخ معامله در پاسخ منبع مشخص نیست'
            rows.append(q);seen.add(code)
    if not rows: raise ValueError('TSETMC no watchlist matches')
    return rows


def parse_indexes(payload,stamp=None):
    stamp=stamp or now_utc(); rows=[]
    for r in payload.get('indexB1',[]):
        if not isinstance(r,dict): continue
        code=str(r.get('insCode',''))
        if code not in INDEXES: continue
        observed=day(r.get('dEven') or r.get('deven'))
        if not recent(observed,7,stamp): continue
        q=quote('tsetmc-index',code,INDEXES[code],'index',r.get('xNivInuClMresIbs'),'واحد شاخص',observed.isoformat(),stamp)
        if q: rows.append(q)
    if not rows: raise ValueError('TSETMC no dated indexes')
    return rows


def providers(include_tsetmc=False):
    year=now_utc().year
    calls={'ecb':lambda:parse_ecb(get(ECB)),
           'treasury':lambda:parse_treasury(get(TREASURY,{'data':'daily_treasury_yield_curve','field_tdr_date_value':year})),
           'worldbank':fetch_worldbank}
    if include_tsetmc:
        params={'market':0,'industrialGroup':'','showTraded':'false','withBestLimits':'false','hEven':0,'RefID':0}
        params.update({f'paperTypes[{i}]':i+1 for i in range(9)})
        calls['tsetmc-stock']=lambda:parse_stocks(json.loads(get(TSE+'ClosingPrice/GetMarketWatch',params)))
        calls['tsetmc-index']=lambda:parse_indexes(json.loads(get(TSE+'Index/GetIndexB1LastAll/All/1')))
    return calls


def collect(calls):
    result={}; errors={}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures={k:pool.submit(fn) for k,fn in calls.items()}
        for key,future in futures.items():
            try:
                rows=future.result()
                if not rows: raise ValueError('empty feed')
                result[key]=rows
            except Exception as exc:
                # Avoid recording full URLs or response contents.
                errors[key]=type(exc).__name__
                LOG.warning('Supplemental provider %s failed: %s',key,type(exc).__name__)
    return result,errors


def cached_valid(row,stamp):
    try:
        provider=row['source_id']; _,frequency,days=SOURCES[provider]
        if not row['id'].startswith('ct-'+provider+'-') or amount(row.get('value')) is None: return False
        seen=datetime.fromisoformat(row['received_at']); age=stamp-seen
        if age<timedelta(minutes=-2) or age>timedelta(days=days): return False
        d=month(row.get('source_date')) if frequency=='monthly' else day(row.get('source_date'))
        if d is not None and not recent(d,100 if frequency=='monthly' else days,stamp): return False
        return True
    except (KeyError,ValueError,TypeError,AttributeError): return False


def update_cache(old, results, errors, enabled, stamp=None):
    stamp=stamp or now_utc()
    old_rows={r['id']:r for r in old.get('items',[]) if isinstance(r,dict) and cached_valid(r,stamp) and r['source_id'] in enabled}
    # Keep prior quotes on partial or total provider failure, never refresh their timestamps.
    rows={key:{**r,'data_status':'cached'} for key,r in old_rows.items()}
    observed={}
    for provider,items in results.items():
        for q in items:
            if q.get('source_id')!=provider or not cached_valid(q,stamp): continue
            before=old_rows.get(q['id'])
            # Never regress a known provider date on retry.
            if before and before.get('source_date') and (not q.get('source_date') or q['source_date']<before['source_date']): continue
            rows[q['id']]=q
            if not before or any(before.get(k)!=q.get(k) for k in ('value','source_date')):
                observed[q['id']]=q['value']
    status={k:{'status':'ok' if k in results else 'error','received':len(results.get(k,[])),
               'cached':sum(r['source_id']==k and r['data_status']=='cached' for r in rows.values()),
               **({'error':errors[k]} if k in errors else {})} for k in enabled}
    return {'schema_version':1,'checked_at':stamp.isoformat(timespec='seconds'),'sources':status,'items':list(rows.values())},observed


def merge_snapshot(base, extra):
    # Never displace or modify the original symbols. Preserve original freshness at top level.
    core=[r for r in base.get('items',[]) if not (r.get('source_id') in SOURCES and str(r.get('id','')).startswith('ct-'+r['source_id']+'-'))]
    ids={r['id'] for r in core}; new=[]
    for r in extra.get('items',[]):
        if len(core)+len(new)>=MAX_ITEMS: break
        if r['id'] in ids: continue
        new.append(r);ids.add(r['id'])
    return {**base,'items':core+new,'extra_count':len(core)+len(new)-int(base.get('social_count',0)),
            'supplemental_count':len(new),'supplemental_checked_at':extra.get('checked_at'),
            'supplemental_sources':extra.get('sources',{})}
