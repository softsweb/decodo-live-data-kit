# T4: radar guides - /map (first level) + /crawl the upgrade / migration docs of the services into Markdown, saved to disk at once (crawl results are kept 24 h). -> work/stack/kb/<service>/*.md and ../raw-results/T4_crawl.json
import sys, json, time, re, os; sys.path.insert(0, '.')
from dc import call
OUT = 'work/stack/kb'; os.makedirs(OUT, exist_ok=True)
J = {
 'traefik': ('https://doc.traefik.io/traefik/migrate/', ['/traefik/migrate/'], 8),
 'nextcloud': ('https://docs.nextcloud.com/server/latest/admin_manual/maintenance/', ['/admin_manual/maintenance/'], 10),
 'postgres': ('https://www.postgresql.org/docs/current/upgrading.html', ['/docs/current/(upgrading|pgupgrade|backup)'], 6),
 'grafana': ('https://grafana.com/docs/grafana/latest/upgrade-guide/', ['/docs/grafana/latest/upgrade-guide/'], 8),
 'n8n': ('https://docs.n8n.io/hosting/installation/updating/', ['/hosting/installation/'], 5),
}
t0 = time.time(); st = {}
for svc, (url, sel, lim) in J.items():
    s, j, dt = call('/map', {'url': url}); links = []
    try: links = [l['url'] for l in j['results'][0]['content']['links']]
    except Exception: pass
    s2, j2, dt2 = call('/crawl', {'url': url, 'limit': lim, 'output': 'markdown', 'select_paths': sel})
    st[svc] = {'map_status': s, 'map_links': len(links), 'map_secs': round(dt, 1), 'crawl_http': s2, 'crawl_id': j2.get('crawl_id'), 'start': time.time()}
for svc, d in st.items():
    cid = d['crawl_id']; 
    for _ in range(60):
        s, j, dt = call(f'/crawl/{cid}/status', method='GET')
        if j.get('status') in ('done', 'failed', 'cancelled'): break
        time.sleep(4)
    d.update({'status': j.get('status'), 'discovered': j.get('discovered'), 'completed': j.get('completed'), 'failed': j.get('failed'), 'secs': round(time.time() - d['start'], 1)})
    s, j, dt = call(f'/crawl/{cid}?type=content', method='GET'); n = 0; chars = 0
    os.makedirs(f'{OUT}/{svc}', exist_ok=True)
    for it in j.get('url', []):
        c = it.get('content') or ''
        if it.get('status') in ('done', 'completed') and len(c) > 200:
            slug = re.sub(r'[^a-z0-9]+', '-', it['url'].split('//', 1)[-1].lower()).strip('-')[-80:]
            open(f'{OUT}/{svc}/{slug}.md', 'w').write(f"<!-- source: {it['url']} fetched via Decodo /crawl {time.strftime('%Y-%m-%d %H:%M')} -->\n" + c); n += 1; chars += len(c)
    d.update({'saved_pages': n, 'saved_chars': chars}); d.pop('start')
d = {'total_secs': round(time.time() - t0, 1), 'services': st}
json.dump(d, open('../raw-results/T4_crawl.json', 'w'), indent=1); print(json.dumps(d, indent=1))
