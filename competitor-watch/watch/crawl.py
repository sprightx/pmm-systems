"""Polite, deterministic crawler. Standard library only.

- Discovers pages from the sitemaps declared in robots.txt (falls back to
  common sitemap paths), plus links harvested from hub pages: a sitemap is a
  floor, not a ceiling.
- Respects robots.txt (including `*` and `$` wildcards), waits `delay_seconds`
  between requests to the same host, never logs in or submits forms.
"""
from __future__ import annotations

import gzip
import re
import socket
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlsplit, urlunsplit

MAX_BODY = 6 * 1024 * 1024
FALLBACK_SITEMAPS = ["/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml", "/wp-sitemap.xml"]


class _NoRedirectLoop(urllib.request.HTTPRedirectHandler):
    max_redirections = 5


class Fetcher:
    def __init__(self, user_agent: str, delay: float, timeout: float = 25.0):
        self.ua = user_agent
        self.delay = delay
        self.timeout = timeout
        self._last: dict[str, float] = {}
        self.opener = urllib.request.build_opener(_NoRedirectLoop())
        self.requests = 0

    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            gap = time.monotonic() - last
            if gap < self.delay:
                time.sleep(self.delay - gap)
        self._last[host] = time.monotonic()

    def get(self, url: str, accept: str = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5") -> dict:
        result = {}
        for attempt in range(2):
            result = self._get_once(url, accept)
            if result["status"] not in (0, 429, 500, 502, 503, 504):
                break
            time.sleep(5 * (attempt + 1))
        return result

    def _get_once(self, url: str, accept: str) -> dict:
        self._wait(urlsplit(url).netloc)
        self.requests += 1
        req = urllib.request.Request(url, headers={"User-Agent": self.ua, "Accept": accept})
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                body = r.read(MAX_BODY + 1)
                return {
                    "status": r.status,
                    "final_url": r.geturl(),
                    "content_type": r.headers.get("Content-Type", ""),
                    "body": body[:MAX_BODY],
                    "truncated": len(body) > MAX_BODY,
                    "error": "",
                }
        except urllib.error.HTTPError as e:
            return {"status": e.code, "final_url": e.geturl() or url, "content_type": "",
                    "body": b"", "truncated": False, "error": f"HTTP {e.code}"}
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
            return {"status": 0, "final_url": url, "content_type": "", "body": b"",
                    "truncated": False, "error": str(getattr(e, "reason", e))[:200]}


# --- robots.txt --------------------------------------------------------------

class Robots:
    """robots.txt with Google-style matching: wildcards, `$`, longest match wins."""

    def __init__(self, text: str, agent_token: str):
        self.sitemaps: list[str] = []
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        last_was_agent = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            field, value = (x.strip() for x in line.split(":", 1))
            field = field.lower()
            if field == "user-agent":
                if not last_was_agent and agents:
                    groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(value.lower())
                last_was_agent = True
            elif field in ("allow", "disallow"):
                last_was_agent = False
                if agents and value:
                    rules.append((field == "allow", value))
            elif field == "sitemap":
                self.sitemaps.append(value)
        if agents:
            groups.append((agents, rules))
        token = agent_token.lower()
        specific = [r for a, r in groups if any(x != "*" and x in token for x in a)]
        chosen = specific or [r for a, r in groups if "*" in a]
        self.rules = [rule for g in chosen for rule in g]
        self._compiled = [(allow, pat, self._to_regex(pat)) for allow, pat in self.rules]

    @staticmethod
    def _to_regex(pat: str) -> re.Pattern:
        anchored = pat.endswith("$")
        body = pat[:-1] if anchored else pat
        rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in body)
        if not rx.startswith(".*") and not body.startswith("/"):
            rx = ".*" + rx
        return re.compile("^" + rx + ("$" if anchored else ""))

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        best_len, best_allow = -1, True
        for allow, pat, rx in self._compiled:
            if rx.match(path):
                n = len(pat)
                if n > best_len or (n == best_len and allow):
                    best_len, best_allow = n, allow
        return best_allow


# --- URLs --------------------------------------------------------------------

def normalise_url(url: str) -> str:
    p = urlsplit(url.strip())
    scheme = (p.scheme or "https").lower()
    host = p.netloc.lower()
    path = re.sub(r"/{2,}", "/", p.path or "/")
    return urlunsplit((scheme, host, path, "", ""))


def url_key(url: str) -> str:
    """Identity for de-duplication: trailing slash ignored."""
    u = normalise_url(url)
    return u[:-1] if u.endswith("/") and urlsplit(u).path != "/" else u


class Scope:
    """Main marketing hosts use include/exclude; documentation hosts each have
    their own path filter (`docs_hosts` in the registry)."""

    def __init__(self, comp: dict):
        self.main_hosts = {h.lower() for h in comp["hosts"]}
        self.docs_hosts = {h.lower(): re.compile(p) for h, p in comp.get("docs_hosts", {}).items()}
        self.hosts = self.main_hosts | set(self.docs_hosts)
        self.include = [re.compile(p) for p in comp.get("include", [])]
        self.exclude = [re.compile(p) for p in comp.get("exclude", [])]
        self.skip_ext = re.compile(
            r"\.(pdf|jpe?g|png|gif|webp|svg|mp4|mp3|zip|xlsx?|docx?|pptx?|ics|json|xml|txt|csv)$", re.I
        )

    def in_scope(self, url: str) -> bool:
        p = urlsplit(url)
        host = p.netloc.lower()
        if p.scheme not in ("http", "https") or host not in self.hosts:
            return False
        path = p.path or "/"
        if self.skip_ext.search(path):
            return False
        if host in self.docs_hosts:
            return bool(self.docs_hosts[host].search(path))
        if self.include and not any(r.search(path) for r in self.include):
            return False
        return not any(r.search(path) for r in self.exclude)


# --- page types ----------------------------------------------------------------

def compile_page_types(rules: list[dict]) -> list[tuple[str, re.Pattern]]:
    return [(r["type"], re.compile(r["pattern"])) for r in rules]


def page_type(url: str, home_paths: list[str], rules: list[tuple[str, re.Pattern]],
              docs_hosts=()) -> str:
    parts = urlsplit(url)
    if parts.netloc.lower() in docs_hosts:
        return "docs"
    path = parts.path or "/"
    if path.rstrip("/") in {h.rstrip("/") for h in home_paths} or path == "/":
        return "home"
    for t, rx in rules:
        if rx.search(path):
            return t
    return "other"


# --- sitemaps ------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_sitemap(body: bytes) -> tuple[list[str], list[str]]:
    """Returns (child_sitemaps, page_urls). Ignores lastmod on purpose."""
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return [], []
    kids, pages = [], []
    kind = _local(root.tag)
    for el in root:
        loc = next((c.text.strip() for c in el if _local(c.tag) == "loc" and c.text), None)
        if not loc:
            continue
        (kids if kind == "sitemapindex" else pages).append(loc)
    return kids, pages


def discover_sitemaps(fetcher: Fetcher, comp: dict, robots: Robots, scope: Scope, log) -> tuple[list[str], dict]:
    base = "{0.scheme}://{0.netloc}".format(urlsplit(comp["base"]))
    roots = list(dict.fromkeys(comp.get("sitemaps", []) + robots.sitemaps))
    stats = {"sitemap_files": 0, "sitemap_urls": 0, "fallback_used": False}
    if not roots:
        roots = [base + p for p in FALLBACK_SITEMAPS]
        stats["fallback_used"] = True
    exclude_maps = [re.compile(p) for p in comp.get("exclude_sitemaps", [])]
    seen, queue, urls = set(), list(roots), []
    while queue and stats["sitemap_files"] < 300:
        sm = queue.pop(0)
        if sm in seen or any(r.search(urlsplit(sm).path) for r in exclude_maps):
            continue
        seen.add(sm)
        r = fetcher.get(sm, accept="application/xml,text/xml;q=0.9,*/*;q=0.5")
        stats["sitemap_files"] += 1
        if r["status"] != 200:
            log(f"  sitemap {sm} -> {r['status'] or r['error']}")
            continue
        kids, pages = parse_sitemap(r["body"])
        queue.extend(k for k in kids if k not in seen)
        urls.extend(pages)
    if not urls and not stats["fallback_used"]:
        # declared sitemaps were stale or empty: try the common paths
        stats["fallback_used"] = True
        for p in FALLBACK_SITEMAPS:
            r = fetcher.get(base + p, accept="application/xml,text/xml;q=0.9,*/*;q=0.5")
            if r["status"] == 200:
                urls.extend(parse_sitemap(r["body"])[1])
    stats["sitemap_urls"] = len(urls)
    return urls, stats


def harvest_links(page_url: str, hrefs: list[str], scope: Scope) -> list[str]:
    out = []
    for h in hrefs:
        if h.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        u = normalise_url(urljoin(page_url, h))
        if scope.in_scope(u):
            out.append(u)
    return out


def log_stderr(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)
