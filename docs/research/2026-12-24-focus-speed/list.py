import json,urllib.request
with open('/mnt/svc-vault/config/runtime.cfg') as f:
    key=next(s.strip().split('=',1)[1] for s in f if s.startswith('HUB_API_TOKEN='))
req=urllib.request.Request('http://127.0.0.1:18080/api/v1/focus',headers={'Authorization':'Bearer '+key})
with urllib.request.urlopen(req,timeout=5) as r:
    pool=json.load(r)
assert pool['mode']=='live'
print(json.dumps(sorted(set(x['code'] for x in pool['items']))))
