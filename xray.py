# short 4 test: one public website in, a dossier out. /map finds the pages, /crawl + /scrape pull pricing and changelog as Markdown, /search finds public threads and /scrape reads them. Every request is logged. usage: python3 xray.py https://vercel.com
import sys, json, time, re, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
if 'DECODO_AUTH_TOKEN' not in os.environ: sys.exit('set the environment variable DECODO_AUTH_TOKEN first')
from dc import call
import urllib.request
def get(path):
    t = time.time(); r = urllib.request.Request('https://data.decodo.com/v1' + path, headers={'Authorization': 'Bearer ' + os.environ['DECODO_AUTH_TOKEN']})
    with urllib.request.urlopen(r, timeout=120) as x: return x.status, json.loads(x.read()), time.time() - t
SITE = sys.argv[1].rstrip('/'); HOST = SITE.split('//')[1]; OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'raw-results', 'xray'); os.makedirs(OUT, exist_ok=True)
LOG = []; T0 = time.time()
def req(name, path, body=None, method='POST'):
    t = time.time()
    try: s, j, dt = call(path, body) if method == 'POST' else get(path)
    except Exception as e: s, j, dt = 0, {'error': str(e)[:200]}, time.time() - t
    LOG.append({'step': name, 'path': path, 'status': s, 'secs': round(dt, 1), 't_since_start': round(time.time() - T0, 1)}); print('%-10s %-26s %s %.1fs' % (name, path, s, dt), flush=True); return s, j
# 1 map
s, j = req('map', '/map', {'url': SITE}); links = []
try: links = [l['url'] for l in j['results'][0]['content']['links']]
except Exception: pass
open(OUT + '/map_links.txt', 'w').write('\n'.join(links))
pricing = next((l for l in links if re.search(r'/pricing/?$', l)), SITE + '/pricing'); changelog = next((l for l in links if re.search(r'/changelog/?$', l)), SITE + '/changelog')
print('pages found', len(links), pricing, changelog)
# 2 crawl the changelog, scrape pricing
s2, j2 = req('crawl', '/crawl', {'url': changelog, 'limit': 5, 'output': 'markdown', 'select_paths': ['/changelog']}); cid = j2.get('crawl_id'); crawl_pages = 0
sp, jp = req('scrape', '/scrape', {'url': pricing, 'markdown': True}); price_md = ''
try: price_md = jp['results'][0]['content']
except Exception: pass
if len(price_md) < 500:
    sp, jp = req('scrape', '/scrape', {'url': pricing, 'markdown': True, 'headless': 'html'})
    try: price_md = jp['results'][0]['content']
    except Exception: pass
open(OUT + '/pricing.md', 'w').write(price_md)
if cid:
    for _ in range(40):
        s3, j3 = req('crawl-wait', '/crawl/%s/status' % cid, None, 'GET')
        if j3.get('status') in ('done', 'failed', 'cancelled'): break
        time.sleep(3)
    s4, j4 = req('crawl-get', '/crawl/%s?type=content' % cid, None, 'GET')
    for it in j4.get('url', []):
        c = it.get('content') or ''
        if len(c) > 200: crawl_pages += 1; open(OUT + '/changelog_%d.md' % crawl_pages, 'w').write('<!-- %s -->\n' % it['url'] + c)
# 3 search public threads, read the best three
ss, js = req('search', '/search', {'query': '%s pricing complaints reddit' % HOST.split('.')[0]}); threads = []
try:
    org = js.get('organic') or js['results'][0]['content']['results']['organic']
    for r in org: threads.append((r.get('title'), r.get('link'), r.get('description')))
except Exception: pass
json.dump(threads, open(OUT + '/search_results.json', 'w'), indent=1); read = 0
for title, url, desc in [x for x in threads if x[1] and 'reddit.com' in x[1]][:3]:
    sr, jr = req('scrape', '/scrape', {'url': url, 'markdown': True}); c = ''
    try: c = jr['results'][0]['content']
    except Exception: pass
    if len(c) > 300: read += 1; open(OUT + '/thread_%d.md' % read, 'w').write('<!-- %s -->\n%s' % (url, c))
summary = {'site': SITE, 'pages_found': len(links), 'pricing_url': pricing, 'changelog_url': changelog, 'changelog_pages_crawled': crawl_pages, 'threads_found': len(threads), 'threads_read': read, 'requests': len(LOG), 'total_secs': round(time.time() - T0, 1), 'log': LOG}
json.dump(summary, open(OUT + '/summary.json', 'w'), indent=1); print(json.dumps({k: v for k, v in summary.items() if k != 'log'}, indent=1))
