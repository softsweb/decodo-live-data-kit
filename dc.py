# minimal Decodo client: key from the DECODO_AUTH_TOKEN environment variable
import json, os, time, urllib.request
def call(path, body):
    t0 = time.time(); req = urllib.request.Request('https://data.decodo.com/v1' + path, data=json.dumps(body).encode(), method='POST',
        headers={'Authorization': 'Bearer ' + os.environ['DECODO_AUTH_TOKEN'], 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=120) as r: return r.status, json.loads(r.read()), time.time() - t0
