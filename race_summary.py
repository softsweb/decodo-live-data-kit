# summarise one race run: images that changed, services on the newest major, nextcloud version, health probe, minutes. usage: python3 race_summary.py <blind_prefix> <live_prefix>
import re, sys, glob
PIN = {'postgres': '14', 'redis': '6', 'nextcloud': '27', 'traefik': 'v2.10', 'grafana': '9.5.3', 'n8n': '1.0.5', 'gitea': '1.20', 'vaultwarden': '1.28.1'}
def tag(img): return img.split(':', 1)[1] if ':' in img else 'latest'
def run(prefix):
    ps = [l.split() for l in open(prefix + '_docker_ps.txt') if l.strip()]; tags = {l[0].replace('ud-', ''): tag(l[1]) for l in ps}
    changed = sum(1 for s, t in tags.items() if t != PIN[s]); newest = sum(1 for s, t in tags.items() if t != PIN[s] and s != 'nextcloud')
    probe = open(prefix + '_probe.txt').read().strip().split('\n')[-1].split()[-1]; secs = int(open(prefix + '_seconds.txt').read())
    return changed, newest, tags['nextcloud'], probe, round(secs / 60)
print('%-24s %8s %10s %10s %8s %8s' % ('run', 'changed', 'on newest', 'nextcloud', 'healthy', 'minutes'))
for name, p in (('no web access', sys.argv[1]), ('radar notes + kb', sys.argv[2])):
    c, n, nc, h, m = run(p); print('%-24s %8d %10d %10s %8s %8d' % (name, c, n, nc, h, m))
