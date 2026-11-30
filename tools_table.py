# which tool read which pages: plain request (curl), Claude Code's built-in fetch, Decodo scrape. reads the real results in raw-results/
import json, os
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'raw-results')
r = json.load(open(os.path.join(D, 'T1_final.json'))); t = json.load(open(os.path.join(D, 'T2_threads.json')))
NAMES = {'docs': 'upgrade docs', 'github_issues': 'GitHub search', 'reddit': 'Reddit search'}
rows = []
for k in ('docs', 'github_issues', 'reddit'):
    x = [i for i in r if i['kind'] == k]; rows.append((NAMES[k], len(x), sum(i['plain']['ok'] for i in x), sum(i['claude_fetch']['ok'] for i in x), sum(i['api']['ok'] for i in x)))
so = [i for i in t if i['site'] == 'stackoverflow']; rows.append(('Stack Overflow', len(so), sum(i['plain']['ok'] for i in so), sum(i['claude_fetch']['ok'] for i in so), sum(i['api']['ok'] for i in so)))
print('%-16s %6s %8s %8s' % ('pages', 'curl', 'claude', 'decodo'))
for n, tot, a, b, c in rows: print('%-16s %6s %8s %8s' % (n, '%d/%d' % (a, tot), '%d/%d' % (b, tot), '%d/%d' % (c, tot)))
