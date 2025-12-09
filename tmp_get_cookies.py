import json, urllib.request
from websocket import create_connection

resp = urllib.request.urlopen('http://127.0.0.1:9222/json/list')
targets = json.load(resp)
page = None
for t in targets:
    if t.get('type') == 'page':
        page = t
        break
if not page:
    raise SystemExit('no page target')
ws = page['webSocketDebuggerUrl']
conn = create_connection(ws)
req = json.dumps({"id": 1, "method": "Network.getAllCookies"})
conn.send(req)
res = conn.recv()
conn.close()
obj = json.loads(res)
cookies = obj.get('result', {}).get('cookies', [])
print(json.dumps(cookies))
