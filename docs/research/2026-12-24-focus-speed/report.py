"""Recalculate round timing and quote-change counts. No live traffic."""
import json, math
from pathlib import Path
from collections import Counter,defaultdict
from datetime import datetime,timedelta,timezone

base=Path(__file__).resolve().parent
def load(name):
    return [json.loads(x) for x in (base/(name+'.jsonl')).read_text().splitlines()]
def pct(values,p):
    return sorted(values)[math.ceil(len(values)*p/100)-1]
def stamp(ms):
    return datetime.fromtimestamp(ms/1000,timezone(timedelta(hours=8))).isoformat(timespec='milliseconds')

q=load('quotes')
for src in ['tencent','tdx']:
    for period in [3000,2000,1000]:
        v=[r for r in q if r['src']==src and r['interval']==period]
        if not v:continue
        elapsed=[r['elapsed'] for r in v]
        print(src,period,stamp(v[0]['start']),len(v),'rounds','valid',Counter(r['valid'] for r in v),
            'p50/p95/max ms',pct(elapsed,50),pct(elapsed,95),max(elapsed),'late',sum(t>period for t in elapsed),
            'errors',sum('error'in r for r in v),'back',sum(r['back'] for r in v),
            'change/volume/advance %',*[round(100*sum(r[k] for r in v)/max(1,sum(r['pairs'] for r in v)),1) for k in ['changed','new_volume','advance']],
            'median age50/age95',*[pct([r[k] for r in v],50) for k in ('age50','age95')])

if (base/'ticks.jsonl').exists():
    ticks=load('ticks')
    for rate in [8,16,24,32,None]:
        v=[r for r in ticks if rate==None or r['rate']==rate]
        if not v:continue
        elapsed=[r['elapsed'] for r in v]
        dur=(v[-1]['start']-v[0]['start']+elapsed[-1])/1000
        print('ticks',rate,stamp(v[0]['start']),len(v),'elapsed s',round(dur,3),'p50/p95/max ms',pct(elapsed,50),pct(elapsed,95),max(elapsed),
        'errors',sum('error'in r for r in v),'empty',sum(not r['rows'] for r in v),'rows',sum(r['rows'] for r in v),
        'start/s',round((len(v)-1)*1000/max(1,v[-1]['start']-v[0]['start']),2))

if (base/'paired.jsonl').exists():
    samples=load('paired')
    quotes=defaultdict(dict)
    changes=Counter()
    counts=Counter()
    seen={}
    intervals=defaultdict(list)
    for i,ts,src,s,qt,price,volume in samples:
        if src==2:
            if i:changes[s]+=int(volume);counts[s]+=1
        else:
            quotes[i,s][src]=(price,volume,qt)
            key=src,s
            if key not in seen or seen[key][0]!=volume:
                if key in seen:intervals[src].append(ts-seen[key][1])
                seen[key]=(volume,ts)
    matched=[(x[0],x[1]) for x in quotes.values() if len(x)==2]
    print('compared',len(matched),'codes',len({k[1] for k in quotes}),'equal price & lots',sum(a[:2]==b[:2] for a,b in matched),
          'volume tencent vs tdx',Counter((a[1]>b[1])-(a[1]<b[1]) for a,b in matched))
    print('volume change intervals ms',[(k,len(v),pct(v,50))for k,v in intervals.items()])
    print('tick window changes',changes,counts)
    for src in (0,1):
        pairs=[(row[src],quotes[i-1,s][src]) for (i,s),row in quotes.items()
               if i and src in row and src in quotes.get((i-1,s),{})]
        print(src,'pairs',len(pairs),'volume regressions',sum(a[1]<b[1] for a,b in pairs),
              'timestamp regressions',sum(a[2]<b[2] for a,b in pairs))
whole=load('whole')
for src in ['tencent','tdx']:
    rows=[r for r in whole if r['src']==src]
    if rows:
        print(src,rows[0]['n'],'valid', [r['valid'] for r in rows],'ms',[r['elapsed'] for r in rows])
