import json,sqlite3
db=sqlite3.connect('file:/mnt/svc-vault/db/state.db?mode=ro',uri=True)
print(json.dumps([x[0] for x in db.execute("SELECT code FROM hub_stock_universe ORDER BY code")]))
