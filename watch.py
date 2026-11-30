# watch.py: one /search per service I run, written to brief.md (run it from cron to keep the brief fresh)
import os, time
from dc import call
Q = os.environ.get('WQ', '')
S = {'postgres': '14', 'redis': '6', 'nextcloud': '27', 'traefik': '2.10', 'grafana': '9.5.3', 'n8n': '1.0.5', 'gitea': '1.20', 'vaultwarden': '1.28.1'}
out = [f"# Stack brief {time.strftime('%Y-%m-%d %H:%M')} (Decodo /search)\n"]; t0 = time.time()
for svc, ver in S.items():
    st, js, dt = call('/search', {'query': f'{svc} {ver} security advisory CVE 2026 vulnerability fixed in ' + Q})
    print(f'✓ search  {svc + " " + ver:<22} {st}  {dt:.1f}s', flush=True)
    out.append(f'## {svc} (I run {ver})')
    for o in js.get('organic', [])[:4]:
        if 'google.com/goto' in o['link']: continue
        out.append(f"- {o['title']} - {o['link']}\n  {o.get('description','')[:200]}")
    out.append('')
open('brief.md', 'w').write('\n'.join(out)); print(f'\n✓ brief.md written   {len(S)} searches in {time.time() - t0:.1f}s')
