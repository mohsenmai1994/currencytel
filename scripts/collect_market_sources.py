"""Collect supplemental market feeds during the existing market workflow."""
import json
import logging
import os
from currencytel.catalog import SOCIAL
from currencytel.storage import DATA, read_json, write_atomic, compact_history
from currencytel.sources.supplemental import collect, providers, update_cache, merge_snapshot, now_utc


def run():
    calls=providers(True)
    results,errors=collect(calls)
    summary={k:{'count':len(results.get(k,[])), 'status':'ok' if k in results else 'error',
                **({'error':errors[k]} if k in errors else {})} for k in calls}
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    base=read_json(DATA/'market.json',{})
    core_ids={r.get('id') for r in base.get('items',[]) if isinstance(r,dict)}
    if base.get('schema_version')!=2 or not base.get('complete') or not all(a.key in core_ids for a in SOCIAL):
        print('No valid core snapshot; supplemental publication skipped'); return 1
    old=read_json(DATA/'market-extra.json',{})
    stamp=now_utc()
    extra,changed=update_cache(old,results,errors,calls,stamp)
    merged=merge_snapshot(base,extra)
    included={r['id'] for r in merged['items']}
    hist=read_json(DATA/'history.json',{'schema_version':1,'points':[]})
    points=list(hist.get('points',[]))
    # One independent history stream per provider; only add observations when
    # a real source date or value changed. Do not sample cached data.
    for source,rows in results.items():
        if not any(r['id'] in changed and r['id'] in included for r in rows): continue
        values={r['id']:r['value'] for r in extra['items'] if r['source_id']==source
                and r['data_status']=='observed' and r['id'] in included}
        if values: points.append({'at':stamp.isoformat(timespec='seconds'),'stream':source,'values':values})
    retained=compact_history(points,now=stamp,max_points=int(os.getenv('MAX_HISTORY_POINTS','2500')))
    # Leave existing history metadata intact. All writers are serialized by the existing workflow.
    write_atomic(DATA/'history.json',{**hist,'points':retained})
    write_atomic(DATA/'market-extra.json',extra)
    write_atomic(DATA/'market.json',merged)
    print('Supplemental rows published:',merged['supplemental_count'])
    return int(bool(errors))


if __name__=='__main__':
    logging.basicConfig(level=logging.INFO,format='%(levelname)s | %(name)s | %(message)s')
    raise SystemExit(run())
