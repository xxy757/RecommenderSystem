import json,collections
a,b=[json.load(open(f'000001-{i}.json')) for i in range(2)]
def build(rows):
 d=collections.defaultdict(list)
 for r in rows:d[r['tick_time'][:5],r['price'],r['volume_lots'],r['trade_count']].append(r['side'])
 return {k:v[0] for k,v in d.items() if len(v)==1}
x,y=map(build,(a,b))
print(collections.Counter((x[k],y[k]) for k in x.keys()&y.keys()))
print(a[-1],b[-1])
