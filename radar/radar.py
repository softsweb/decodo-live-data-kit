#!/usr/bin/env python3
"""radar - upgrade radar for a docker-compose.yml (Python 3, standard library only).

    python3 radar.py scan [--compose docker-compose.yml] [--out radar] [--only svc,svc]

For every service image it finds the newest stable release, reads the release
notes between your pinned version and that one, and writes ./radar/<service>.md.

All web access goes through the Decodo Web Data API (https://data.decodo.com/v1),
key in the environment variable DECODO_AUTH_TOKEN:
  /scrape  GitHub releases pages and docs pages (markdown; headless html fallback)
  /search  find the repo of unknown images and the official upgrade/breaking docs
  /map     list the release-note pages of projects that have no GitHub releases
"""
import argparse
import html as htmllib
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

BASE = "https://data.decodo.com/v1"
MAX_RELEASE_PAGES = 3        # GitHub release list pages read per project
MAX_PROBES = 10              # extra older releases fetched by tag per project
MAX_TAG_FETCHES = 8          # truncated release notes re-fetched in full
MAX_DOC_PAGES = 2            # docs pages found through /search
MAX_INDEX_PAGES = 6          # pages read for index-style projects (PostgreSQL)
MAX_GROUPS = 14             # version/section groups quoted per note
MAX_QUOTES = 25              # quoted breaking lines per note

# image name (without registry/tag) -> GitHub repo with releases, or an index page
KNOWN_REPOS = {
    "redis": "redis/redis",
    "nextcloud": "nextcloud/server",
    "traefik": "traefik/traefik",
    "grafana/grafana": "grafana/grafana",
    "n8nio/n8n": "n8n-io/n8n",
    "gitea/gitea": "go-gitea/gitea",
    "vaultwarden/server": "dani-garcia/vaultwarden",
}
# projects whose release notes are not GitHub releases: image -> release index url
KNOWN_INDEX = {
    "postgres": "https://www.postgresql.org/docs/release/",
}
SKIP_DOMAINS = ("reddit.com", "youtube.com", "youtu.be", "facebook.com", "x.com",
                "twitter.com", "medium.com", "linkedin.com", "stackoverflow.com")

# a line counts as breaking when it carries one of these markers ...
BREAK_RE = re.compile(
    r"\bBREAKING\b|breaking changes?\s*[:(]|backwards?[- ]incompatib|incompatible change|"
    r"^\W*\w+(?:\([^)]*\))?!:|action required|migration required|manual (?:migration|intervention)")
# ... or sits under a heading like these
SECT_RE = re.compile(
    r"breaking|incompatib|migration to version|upgrade notes?|before (?:you )?upgrad|"
    r"removed (?:features|options|support)|removals?\b|behaviou?r changes?", re.I)
# a page whose title says this is a migration / breaking-changes guide
PAGE_RE = re.compile(r"migration|breaking|upgrad", re.I)
# boilerplate and bug-fix lines that only mention the word
GENERIC_RE = re.compile(
    r"might be|may (?:contain|include|be)|key highlights|categorized under|each section covers|we outline|will be announced|"
    r"^\W*\[?(?:fix|chore|test|docs?|ci)\b", re.I)
NOISE_RE = re.compile(
    r"^(Uh oh!|There was an error|Loading|Compare|Assets|Filter|Verified|Immutable|"
    r"All reactions|\d+ people reacted|released this|Choose a tag)", re.I)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


# --------------------------------------------------------------------------- API
class ApiError(Exception):
    pass


class Decodo:
    def __init__(self, token):
        self.token = token

    def post(self, endpoint, body, tries=3):
        data = json.dumps(body).encode()
        last = None
        for attempt in range(tries):
            req = urllib.request.Request(
                f"{BASE}/{endpoint}", data=data, method="POST",
                headers={"Authorization": f"Bearer {self.token}",
                         "Content-Type": "application/json",
                         "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=180) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                detail = e.read()[:200].decode("utf-8", "replace")
                last = ApiError(f"/{endpoint} HTTP {e.code}: {detail}")
                if e.code not in (429, 500, 502, 503, 504):
                    raise last
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last = ApiError(f"/{endpoint} {type(e).__name__}: {e}")
            time.sleep(3 * (attempt + 1))
        raise last

    @staticmethod
    def first(d, endpoint):
        try:
            return d["results"][0]
        except (KeyError, IndexError, TypeError):
            raise ApiError(f"/{endpoint} answered without results: {json.dumps(d)[:200]}")

    def scrape(self, url, headless=False):
        body = {"url": url, "headless": "html"} if headless else {"url": url, "markdown": True}
        for attempt in range(3):            # the target site sometimes refuses once (status 613)
            try:
                d = self.post("scrape", body)
                content = self.first(d, "scrape")["content"]
                break
            except ApiError:
                if attempt == 2:
                    raise
                time.sleep(4 * (attempt + 1))
        if not isinstance(content, str):
            content = json.dumps(content)
        return content

    def search(self, query):
        d = self.post("search", {"query": query})
        return d.get("organic") or d.get("results", [{}])[0].get("content", {}).get("organic", []) or []

    def map(self, url):
        d = self.post("map", {"url": url})
        links = self.first(d, "map")["content"]["links"]
        return [l["url"] if isinstance(l, dict) else l for l in links]


class HtmlText(HTMLParser):
    """Crude html -> markdown-ish text for the headless fallback."""
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer", "svg"):
            self.skip += 1
        elif re.fullmatch(r"h[1-6]", tag):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("\n* ")
        elif tag in ("p", "div", "br", "tr", "pre"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer", "svg"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(src):
    p = HtmlText()
    p.feed(src)
    return htmllib.unescape("".join(p.out))


# ------------------------------------------------------------------- versions
VER_TAG = re.compile(r"(?:v|[A-Za-z][\w.\-]*[@_\-])?(\d+(?:\.\d+)*)")


def tag_version(tag):
    """'v28.4.0' / 'n8n@1.5.0' / '1.34.3' -> (28,4,0); None for rc/beta/odd tags."""
    m = VER_TAG.fullmatch(tag)
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newer(v, pinned):
    """v is newer than the pinned version (a pin like '27' floats inside 27.x)."""
    return v[:len(pinned)] > pinned


def vstr(v):
    return ".".join(map(str, v))


def heading_version(text):
    """Highest version named in a heading ('v2 to v3' -> 3, 'Upgrade to 13.0' -> 13.0)."""
    found = [tuple(int(x) for x in m.split(".")) for m in re.findall(r"\d+\.\d+(?:\.\d+)*", text)]
    found += [(int(m),) for m in re.findall(r"(?:\bv|version\s+|\bto\s+)(\d+)\b", text, re.I)]
    return max(found) if found else None


# ------------------------------------------------------------------ compose
def parse_compose(path):
    """Minimal parser: service name, image, pinned tag (no PyYAML in the stdlib)."""
    services, in_services, current = [], False, None
    for raw in Path(path).read_text().splitlines():
        line = re.sub(r"\s#.*$", "", raw).rstrip()
        if line.lstrip().startswith("#"):
            continue
        if re.match(r"^services:\s*$", line):
            in_services = True
            continue
        if in_services and re.match(r"^\S", line):
            in_services = False
        if not in_services:
            continue
        m = re.match(r"^  ([A-Za-z0-9_.\-]+):\s*$", line)
        if m:
            current = m.group(1)
            continue
        m = re.match(r"^    image:\s*[\"']?([^\s\"']+)", line)
        if m and current:
            image = m.group(1)
            ref = image.split("@")[0]
            name, tag = ref.rsplit(":", 1) if ":" in ref.rsplit("/", 1)[-1] else (ref, "latest")
            parts = name.split("/")
            if len(parts) > 1 and ("." in parts[0] or ":" in parts[0]):
                parts = parts[1:]                      # drop registry host
            name = "/".join(parts)
            if name.startswith("library/"):
                name = name[8:]
            services.append({"service": current, "image": image, "name": name, "tag": tag})
    return services


# ------------------------------------------------------------------ analysis
class Ctx:
    def __init__(self, svc):
        self.svc = svc
        self.sources = []          # dicts: url, endpoint, at, note
        self.entries = []          # breaking lines
        self.notes = []            # coverage / problems
        self.read_versions = []
        self.newest = None
        self.newest_tag = None

    def src(self, url, endpoint, note=""):
        self.sources.append({"url": url, "endpoint": endpoint, "at": now(), "note": note})

    def scrape(self, api, url, headless=False):
        try:
            text = api.scrape(url, headless)
            self.src(url, "/scrape" + (" (headless html)" if headless else ""))
            return text
        except ApiError as e:
            self.notes.append(f"could not read {url}: {e}")
            return ""


def extract_breaking(text, url, pinned, fixed_version=None, origin=""):
    """Exact lines that announce breaking changes, with the version they belong to."""
    out, seen = [], set()
    ctx_ver = fixed_version
    sect_level, sect_title = None, ""
    bullet_sect = False                      # "* BREAKING" followed by indented "  + item" lines
    page_mode = None                         # whole page is a migration guide: topic headings count
    for raw in text.splitlines():
        line = raw.strip()
        if not line or NOISE_RE.match(line) or "![" in line or line.startswith("[Section titled"):
            continue
        if re.match(r"^[*+-]\s+\**breaking(?: changes?)?\**:?\s*$", raw, re.I):
            bullet_sect, sect_title = True, line.lstrip("*+- ").strip("*: ")
            continue
        if bullet_sect and not raw[:1].isspace():
            bullet_sect = False
        if bullet_sect:
            if not (ctx_ver is not None and not newer(ctx_ver, pinned)) and line not in seen and len(line) >= 8:
                seen.add(line)
                out.append({"version": ctx_ver, "line": line, "url": url, "origin": origin,
                            "section": sect_title})
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line) or \
            re.match(r"^()\*\*([^*]{3,80})\*\*:?$", line)
        if m:
            level = len(m.group(1)) or 7
            title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", m.group(2)).replace("¶", "").strip()
            if level == 1 and page_mode is None:
                page_mode = bool(PAGE_RE.search(title))
            if sect_level is not None and level <= sect_level:
                sect_level = None
            hv = heading_version(title) if fixed_version is None else None
            if hv:
                ctx_ver = hv
            elif page_mode and level >= 3 and ctx_ver is not None and len(ctx_ver) >= 2 and len(title) > 3 and not (
                    ctx_ver is not None and not newer(ctx_ver, pinned)) and title not in seen:
                seen.add(title)
                out.append({"version": ctx_ver, "line": title, "url": url, "origin": origin,
                            "section": "topics changed (headings of a migration page)", "topic": True})
            if SECT_RE.search(title) and sect_level is None:
                sect_level, sect_title = level, title
            continue
        in_section = sect_level is not None
        if not (in_section or BREAK_RE.search(line)) or len(line) < 8:
            continue
        if GENERIC_RE.search(line) and not re.search(r"\bBREAKING\b", line):
            continue
        if ctx_ver is not None and not newer(ctx_ver, pinned):
            continue
        if line in seen:
            continue
        seen.add(line)
        out.append({"version": ctx_ver, "line": line, "url": url, "origin": origin,
                    "section": sect_title if in_section else ""})
    return out


def github_releases(api, ctx, repo, pinned):
    """Read the newest release list pages, then probe the older major/minor releases
    between the pin and the newest one. Returns {tag: notes} for stable tags > pinned."""
    tag_re = re.compile(r"^\[[^\]]*\]\(/" + re.escape(repo) + r"/releases/tag/([^)\s]+)\)\s*$", re.I)
    blocks, all_versions = {}, {}
    pages = 0
    for page in range(1, MAX_RELEASE_PAGES + 1):
        url = f"https://github.com/{repo}/releases" + (f"?page={page}" if page > 1 else "")
        text = ctx.scrape(api, url)
        if not text:
            break
        pages += 1
        lines = text.splitlines()
        starts, seen = [], set()
        for i, l in enumerate(lines):
            m = tag_re.match(l)
            if m and urllib.parse.unquote(m.group(1)) not in seen:
                seen.add(urllib.parse.unquote(m.group(1)))
                starts.append((i, urllib.parse.unquote(m.group(1))))
        for k, (i, tag) in enumerate(starts):
            end = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
            body = lines[i:end]
            while body and (not body[-1].strip() or body[-1].startswith("## ")):
                body.pop()                       # trailing title of the next release
            v = tag_version(tag)
            if v is not None:
                all_versions[tag] = v
                if newer(v, pinned):
                    blocks.setdefault(tag, "\n".join(body))
    if not all_versions:
        ctx.notes.append(f"no release tags could be read from github.com/{repo}/releases")
        return blocks
    best_tag = max(all_versions, key=all_versions.get)
    ctx.newest, ctx.newest_tag = all_versions[best_tag], best_tag
    tag_url = lambda t: f"https://github.com/{repo}/releases/tag/{urllib.parse.quote(t)}"

    def fetch_tag(tag):
        text = ctx.scrape(api, tag_url(tag))
        return tag, (text if f"/releases/tag/{urllib.parse.quote(tag)}" in text
                     or f"/releases/tag/{tag}" in text else "")

    # 1. long notes are cut off on the list page ("Read more"): fetch those in full
    trunc = [t for t, b in blocks.items() if "[Read more]" in b]
    trunc.sort(key=lambda t: (tag_version(t)[2:3] not in ((), (0,)), tag_version(t)))
    trunc = trunc[:MAX_TAG_FETCHES]
    # 2. older releases the list pages did not reach: probe the first release of each series
    real = sum(1 for b in blocks.values()
               if len(re.findall(r"^\s*[*-]\s+\S", b, re.M)) >= 3)
    link_only = bool(blocks) and real < max(1, len(blocks) // 3)
    probes = []
    if link_only:
        ctx.notes.append("the GitHub release bodies of this project are link-only (no notes in them)")
    else:
        sample = best_tag
        prefix = sample[:VER_TAG.fullmatch(sample).start(1)]
        ncomp = len(all_versions[best_tag])
        mk = lambda *v: prefix + ".".join(map(str, v + (0,) * (ncomp - len(v))))
        by_major = {}
        for v in all_versions.values():
            by_major.setdefault(v[0], []).append(v)
        majors = [m for m in range(pinned[0] + 1, ctx.newest[0] + 1)]
        unobserved_span = [m for m in majors if m not in by_major]
        for m in majors:
            if m in by_major or len(unobserved_span) <= 6:
                probes.append(mk(m, 0))
        if len(pinned) >= 2 and pinned[0] in by_major:
            top = max(v[1] for v in by_major[pinned[0]] if len(v) > 1)
            probes += [mk(pinned[0], mn) for mn in range(pinned[1] + 1, top + 1)]
        probes = [t for t in probes if t not in blocks]
        if len(probes) > MAX_PROBES:             # keep an even spread over the range
            idx = sorted({round(i * (len(probes) - 1) / (MAX_PROBES - 1)) for i in range(MAX_PROBES)})
            probes = [probes[i] for i in idx]
    todo = trunc + probes
    missing = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for tag, text in pool.map(fetch_tag, todo):
            if text:
                blocks[tag] = text
            elif tag in probes:
                missing.append(tag)
    ctx.read_versions = sorted(tag_version(t) for t in blocks if tag_version(t))
    n_list = len([t for t in blocks if t not in probes])
    gaps = [] if link_only else ["minor/patch releases that fall between the ones read were NOT read"]
    ctx.notes.append(
        f"GitHub releases of {repo}: {pages} list page(s) gave {n_list} stable releases newer than the pin"
        + (f", {len(trunc)} long notes re-fetched in full" if trunc else "")
        + (f"; probed {len(probes) - len(missing)} older series releases "
           f"({', '.join(p for p in probes if p not in missing)})" if probes else "")
        + (f"; no such release: {', '.join(missing)}" if missing else "")
        + (f"; oldest read: {vstr(ctx.read_versions[0])}" if ctx.read_versions else "")
        + ("; " + "; ".join(gaps) if gaps else ""))
    return blocks


def index_releases(api, ctx, index_url, pinned):
    """Projects without GitHub releases: /map the release index, read the major pages."""
    try:
        links = api.map(index_url)
        ctx.src(index_url, "/map", "release index, first level")
    except ApiError as e:
        ctx.notes.append(f"/map failed for {index_url}: {e}")
        return {}
    found = {}
    for l in links:
        m = re.search(r"/release/(\d+(?:\.\d+)*)/?$", l)
        if m:
            found[l] = tuple(int(x) for x in m.group(1).split("."))
    if not found:
        ctx.notes.append(f"/map found no release pages under {index_url}")
        return {}
    newest_url = max(found, key=found.get)
    ctx.newest, ctx.newest_tag = found[newest_url], vstr(found[newest_url])
    majors = {}
    for l, v in found.items():
        if newer(v, pinned[:1]) and v[:1] != pinned[:1]:
            majors.setdefault(v[0], []).append((v, l))
    pick = []
    for major in sorted(majors):
        first = min(majors[major])
        pick.append(first)                       # X.0: has the migration section
    pick = pick[-MAX_INDEX_PAGES:]
    blocks = {}
    for v, l in pick:
        text = ctx.scrape(api, l)
        if text:
            blocks[vstr(v)] = (text, l)
    ctx.read_versions = sorted(tag_version(t) for t in blocks)
    ctx.notes.append(f"{index_url}: {len(found)} release pages mapped; read the first "
                     f"release of each newer major version ({', '.join(vstr(v) for v, _ in pick)}); "
                     "minor releases in between were NOT read")
    return blocks


def docs_pages(api, ctx, name, pinned, newest, seen_urls):
    """Find the official upgrade / breaking-changes docs with /search and read them."""
    q = f"{name.split('/')[-1]} upgrade guide breaking changes migrate from {vstr(pinned)}" + \
        (f" to {vstr(newest)}" if newest else "")
    try:
        res = api.search(q)
        ctx.src(q, "/search", "query")
    except ApiError as e:
        ctx.notes.append(f"/search failed: {e}")
        return []
    picks = []
    for r in res:
        link = r.get("link", "")
        host = urllib.parse.urlparse(link).netloc
        if (not link or link in seen_urls or link.lower().endswith(".pdf")
                or any(host.endswith(d) for d in SKIP_DOMAINS)
                or re.search(r"github\.com/[^/]+/[^/]+/releases", link)):
            continue
        picks.append(link)
        if len(picks) >= MAX_DOC_PAGES:
            break
    out = []
    for link in picks:
        text = ctx.scrape(api, link)
        if len(text) < 400:                      # JavaScript page: ask for rendered html
            alt = ctx.scrape(api, link, headless=True)
            if alt:
                text = html_to_text(alt)
        if text:
            out.append((link, text))
    return out


def follow_links(api, ctx, page_url, seen_urls, limit=2):
    """/map a docs page (first level) and pick links that look like migration details."""
    try:
        links = api.map(page_url)
        ctx.src(page_url, "/map", "links of a guide that lists no breaking changes itself")
    except ApiError as e:
        ctx.notes.append(f"/map failed for {page_url}: {e}")
        return []
    host = urllib.parse.urlparse(page_url).netloc
    out = []
    for l in links:
        u = urllib.parse.urlparse(l)
        if (u.netloc == host and l.split("#")[0] != page_url and l not in seen_urls
                and re.search(r"breaking|migrat|upgrad|details|changelog", u.path, re.I)
                and l.split("#")[0] not in out):
            out.append(l.split("#")[0])
        if len(out) >= limit:
            break
    return out


def discover_repo(api, ctx, name):
    q = f"{name} docker image github repository releases"
    try:
        res = api.search(q)
        ctx.src(q, "/search", "find the project repository")
    except ApiError as e:
        ctx.notes.append(f"/search failed: {e}")
        return None
    for r in res:
        m = re.match(r"https?://github\.com/([^/]+/[^/#?]+)", r.get("link", ""))
        if m:
            return m.group(1)
    return None


def analyze(api, svc):
    ctx = Ctx(svc)
    name = svc["name"]
    pinned = tag_version(svc["tag"])
    if pinned is None:
        ctx.notes.append(f"pinned tag '{svc['tag']}' is not a version number: cannot compare")
        return ctx
    ctx.pinned = pinned
    seen_urls = set()
    blocks = {}
    if name in KNOWN_INDEX:
        for ver, (text, url) in index_releases(api, ctx, KNOWN_INDEX[name], pinned).items():
            seen_urls.add(url)
            ctx.entries += extract_breaking(text, url, pinned, tag_version(ver), "release notes")
    else:
        repo = KNOWN_REPOS.get(name) or discover_repo(api, ctx, name)
        if not repo:
            ctx.notes.append("could not find a release source for this image")
        else:
            ctx.repo = repo
            blocks = github_releases(api, ctx, repo, pinned)
            for tag, body in sorted(blocks.items(), key=lambda kv: tag_version(kv[0])):
                url = f"https://github.com/{repo}/releases/tag/{urllib.parse.quote(tag)}"
                seen_urls.add(url)
                ctx.entries += extract_breaking(body, url, pinned, tag_version(tag), "release notes")
    for link, text in docs_pages(api, ctx, name, pinned, ctx.newest, seen_urls):
        found = extract_breaking(text, link, pinned, None, "docs")
        ctx.entries += found
        ctx.notes.append(f"docs page {link}: {len(found)} breaking line(s) newer than the pin")
        if not found:                        # a guide that only points to the details: follow it
            for sub in follow_links(api, ctx, link, seen_urls):
                text2 = ctx.scrape(api, sub)
                found2 = extract_breaking(text2, sub, pinned, None, "docs") if text2 else []
                ctx.entries += found2
                ctx.notes.append(f"linked docs page {sub}: {len(found2)} breaking line(s) newer than the pin")
    return ctx


# --------------------------------------------------------------------- output
def clean(s):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s)


def write_note(ctx, out_dir):
    svc = ctx.svc
    hard = [e for e in ctx.entries if not e.get("topic")]
    topics = [e for e in ctx.entries if e.get("topic")]
    verdict_known = [e for e in hard if e["version"] is not None]
    unver = [e for e in hard if e["version"] is None]
    if verdict_known:
        verdict = f"YES - {len(hard)} breaking line(s) found" + \
            (f", plus {len(topics)} changed topic(s) listed in a migration guide" if topics else "")
    elif topics:
        verdict = (f"LIKELY - no line is marked breaking, but a migration guide lists "
                   f"{len(topics)} changed topic(s) between your version and the newest")
    elif unver:
        verdict = f"POSSIBLY - {len(unver)} line(s) found in docs that do not name a version"
    elif ctx.newest is None:
        verdict = "UNKNOWN - no release information could be read"
    else:
        verdict = "NO breaking marker found in the text that was read (see coverage; absence of a marker is not proof)"
    newest = f"{ctx.newest_tag}" if ctx.newest_tag else "unknown"
    L = [f"# {svc['service']}: upgrade note", "",
         f"- **Image:** `{svc['image']}`",
         f"- **My version (pinned):** `{svc['tag']}`",
         f"- **Newest stable version:** `{newest}`",
         f"- **BREAKING changes:** {verdict}",
         f"- **Fetched:** {now()}", ""]
    L.append("## Breaking changes (exact lines)")
    L.append("")
    if not ctx.entries:
        L += ["_None quoted._", ""]
    else:
        groups = {}
        for e in sorted(ctx.entries, key=lambda e: (e["version"] is None, e["version"] or ())):
            groups.setdefault((e["origin"], e["version"], e["url"], e["section"]), []).append(e)
        per_group = max(1, MAX_QUOTES // len(groups)) if len(groups) < 12 else 2
        hidden = 0
        shown = list(groups.items())[:MAX_GROUPS]
        hidden += sum(len(i) for _, i in list(groups.items())[MAX_GROUPS:])
        for (origin, ver, url, sect), items in shown:
            v = vstr(ver) if ver else "version not stated"
            L.append(f"**{origin}, {v}**" + (f", section _{clean(sect)}_" if sect else "") + f": <{url}>")
            L.append("")
            for e in items[:per_group]:
                L.append(f"> {clean(e['line'])}")
                L.append("")
            hidden += max(0, len(items) - per_group)
        if hidden:
            L += [f"_{hidden} more matching line(s) not shown; open the links._", ""]
    L += ["## Sources", ""]
    for s in ctx.sources:
        extra = f" ({s['note']})" if s["note"] else ""
        L.append(f"- <{s['url']}>: {s['endpoint']}{extra}, fetched {s['at']}" if s["endpoint"] != "/search"
                 else f"- search `{s['url']}`: {s['endpoint']}, fetched {s['at']}")
    L += ["", "## Coverage", ""]
    L += [f"- {n}" for n in ctx.notes] or ["- nothing to report"]
    (out_dir / f"{svc['service']}.md").write_text("\n".join(L) + "\n")
    return verdict.split(" ")[0], newest


def cmd_scan(args):
    token = os.environ.get("DECODO_AUTH_TOKEN")
    if not token:
        sys.exit("radar: set the environment variable DECODO_AUTH_TOKEN (Decodo Web Data API key)")
    services = parse_compose(args.compose)
    if args.only:
        wanted = set(args.only.split(","))
        services = [s for s in services if s["service"] in wanted]
    if not services:
        sys.exit(f"radar: no services with an image found in {args.compose}")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    api = Decodo(token)
    print(f"radar: {len(services)} services from {args.compose}", flush=True)
    lock = threading.Lock()

    def work(svc):
        try:
            ctx = analyze(api, svc)
        except Exception as e:           # one bad service must not stop the scan
            ctx = Ctx(svc)
            ctx.notes.append(f"scan failed: {type(e).__name__}: {e}")
        verdict, newest = write_note(ctx, out_dir)
        with lock:
            print(f"  {svc['service']:<12} {svc['tag']:<8} -> {newest:<10} breaking: {verdict}", flush=True)
        return svc["service"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(work, services))
    print(f"notes written to {out_dir}/<service>.md")


def main():
    ap = argparse.ArgumentParser(prog="radar", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan", help="scan docker-compose.yml and write upgrade notes")
    sc.add_argument("--compose", default="docker-compose.yml")
    sc.add_argument("--out", default="radar")
    sc.add_argument("--only", help="comma separated service names")
    sc.set_defaults(fn=cmd_scan)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
