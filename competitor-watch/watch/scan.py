"""Layer 1: crawl one site, diff against stored state, update state.

A run that can't see a site must not touch that site's state: if the health
check fails, the change file is written (so the report can say "not seen this
run") but `state/` is left exactly as it was.
"""
from __future__ import annotations

import difflib
import hashlib
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import config
from .crawl import (Fetcher, Robots, Scope, compile_page_types, discover_sitemaps,
                    harvest_links, log_stderr, normalise_url, page_type, url_key)
from .extract import decode, extract

TYPE_PRIORITY = [
    "home", "pricing", "comparison", "product", "solutions", "support", "compliance",
    "case_study", "docs", "about", "press", "partner", "resources", "blog", "legal", "careers", "other",
]


def slug_for(url: str) -> str:
    p = urlsplit(url)
    path = re.sub(r"[^a-zA-Z0-9]+", "-", p.path).strip("-").lower() or "home"
    return f"{path[:80]}-{hashlib.sha1(url.encode()).hexdigest()[:8]}"


def _priority(entry: tuple[str, str, str]) -> tuple:
    url, ptype, via = entry
    via_rank = {"watch": 0, "seed": 1, "hub": 2}.get(via, 3)
    t_rank = TYPE_PRIORITY.index(ptype) if ptype in TYPE_PRIORITY else len(TYPE_PRIORITY)
    return (via_rank, t_rank, url)


def _line_diff(old: str, new: str, limit: int = 12) -> tuple[float, list[str], list[str]]:
    a, b = old.splitlines(), new.splitlines()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    added, removed = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "delete"):
            removed.extend(a[i1:i2])
        if tag in ("replace", "insert"):
            added.extend(b[j1:j2])
    return round(sm.ratio(), 4), added[:limit], removed[:limit]


VIA_RANK = {"watch": 0, "seed": 1, "hub": 2, "sitemap": 3, "link": 3, "prior": 4}


class Site:
    """Everything needed to decide which URLs to read for one registry entry."""

    def __init__(self, comp: dict, log=log_stderr):
        self.comp, self.key, self.log = comp, comp["key"], log
        self.fetcher = Fetcher(comp["user_agent"], float(comp["delay_seconds"]))
        self.scope = Scope(comp)
        self.rules = compile_page_types(comp["page_types"])
        self.home_paths = comp.get("home_paths", ["/"])
        self.docs_hosts = set(self.scope.docs_hosts)
        self.crawl_types = set(comp.get("crawl_types", []))  # empty = every type
        self.candidates: dict[str, tuple[str, str]] = {}      # url_key -> (url, via)
        self._robots: dict[str, Robots] = {}
        self.robots_status: dict[str, int] = {}

    def ptype(self, url: str) -> str:
        return page_type(url, self.home_paths, self.rules, self.docs_hosts)

    def robots_for(self, host: str) -> Robots:
        """robots.txt per host. RFC 9309: 4xx = no rules; 5xx/unreachable = assume full disallow."""
        if host not in self._robots:
            r = self.fetcher.get(f"https://{host}/robots.txt", accept="text/plain,*/*;q=0.5")
            self.robots_status[host] = r["status"]
            if r["status"] == 200:
                txt = decode(r["body"], r["content_type"])
            elif 400 <= r["status"] < 500:
                txt = ""
            else:
                txt = "User-agent: *\nDisallow: /"
            self._robots[host] = Robots(txt, self.comp["user_agent"])
        return self._robots[host]

    def allowed(self, url: str) -> bool:
        return self.robots_for(urlsplit(url).netloc.lower()).allowed(url)

    def add(self, u: str, via: str, force: bool = False) -> None:
        u = normalise_url(u)
        if not force and not self.scope.in_scope(u):
            return
        k = url_key(u)
        cur = self.candidates.get(k)
        if cur is None or VIA_RANK[via] < VIA_RANK[cur[1]]:
            self.candidates[k] = (u, via)

    def wanted(self, url: str, via: str) -> bool:
        return via in ("watch", "seed", "hub") or not self.crawl_types or self.ptype(url) in self.crawl_types

    def queue(self, exclude: set[str] = frozenset()) -> list[tuple[str, str, str]]:
        """Wanted candidates in fetch order: (url, type, via)."""
        out = [(u, self.ptype(u), v) for k, (u, v) in self.candidates.items()
               if k not in exclude and self.wanted(u, v)]
        return sorted(out, key=_priority)


def discover(site: Site, prior_pages: dict, fetch_hub) -> tuple[dict, dict]:
    """Seeds, watched URLs, hubs, sitemaps and links harvested from hub pages.

    `fetch_hub(url, via)` fetches a watch/seed/hub URL and returns its links
    (or None), setting `fetch_hub.last_status`. Links are harvested from hub
    and home pages only, so the list `plan` shows is the list `scan` reads.
    """
    comp, health = site.comp, {"home_status": None, "blocked": False, "reasons": []}
    main_host = urlsplit(comp["base"]).netloc.lower()
    robots = site.robots_for(main_host)
    health["robots_status"] = site.robots_status[main_host]
    if health["robots_status"] != 200 and not 400 <= health["robots_status"] < 500:
        health["blocked"] = True
        health["reasons"].append(f"robots.txt unreachable ({health['robots_status']})")
        return health, {}

    for u in comp.get("watch_urls", []):
        site.add(u, "watch", force=True)
    claim_sources = []
    if (config.CLAIMS_DIR / f"{site.key}.toml").exists():
        claim_sources = [c["source"] for c in config.load_claims(site.key).get("claims", [])
                         if urlsplit(c.get("source", "")).netloc.lower() in site.scope.hosts]
    for u in comp.get("seed_urls", []) + claim_sources:
        site.add(u, "seed", force=True)
    for u in comp.get("hubs", []):
        site.add(u, "hub", force=True)

    sm_urls, sitemap_stats = discover_sitemaps(site.fetcher, comp, robots, site.scope, site.log)
    for u in sm_urls:
        site.add(u, "sitemap")
    for u in prior_pages:
        site.add(u, "prior")

    home_key = url_key(normalise_url(comp["base"]))
    for u, ptype, via in [e for e in site.queue() if e[2] in ("watch", "seed", "hub")]:
        links = fetch_hub(u, via)
        if url_key(u) == home_key:
            health["home_status"] = fetch_hub.last_status
        if links and (via == "hub" or ptype == "home"):
            for h in harvest_links(u, links, site.scope):
                site.add(h, "link")
    if health["home_status"] != 200:
        health["blocked"] = True
        health["reasons"].append(f"home page not reachable ({health['home_status']})")
    return health, sitemap_stats


def run_plan(comp: dict, state_root: Path = config.STATE_DIR, log=log_stderr) -> dict:
    """Discovery only: which URLs a scan would read, by type. Fetches robots.txt,
    sitemaps and hub pages; no other page is fetched and no state is written."""
    site = Site(comp, log)
    prior_pages = (config.read_json(state_root / comp["key"] / "index.json", {}) or {}).get("pages", {})

    def fetch_hub(url, via):
        fetch_hub.last_status = None
        if (via != "hub" and site.ptype(url) != "home") or not site.allowed(url):
            return None
        r = site.fetcher.get(url)
        fetch_hub.last_status = r["status"]
        if r["status"] == 200:
            return extract(decode(r["body"], r["content_type"]))["links"]
        return None

    health, sitemap_stats = discover(site, prior_pages, fetch_hub)
    cap = int(comp["max_pages"])
    rows = [{"url": u, "type": t, "via": v, "robots_allowed": site.allowed(u), "within_cap": i < cap}
            for i, (u, t, v) in enumerate(site.queue())]
    excluded_types: dict[str, int] = {}
    for u, v in site.candidates.values():
        if not site.wanted(u, v):
            t = site.ptype(u)
            excluded_types[t] = excluded_types.get(t, 0) + 1
    return {"site": comp["key"], "name": comp["name"], "health": health, "sitemap": sitemap_stats,
            "rows": rows, "excluded_types": dict(sorted(excluded_types.items())),
            "robots_status": site.robots_status, "crawl_types": sorted(site.crawl_types),
            "docs_hosts": sorted(site.docs_hosts)}


def run_scan(comp: dict, run_id: str, state_root: Path, runs_root: Path,
             max_pages: int | None = None, write_state: bool = True, log=log_stderr) -> dict:
    key = comp["key"]
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state_dir = state_root / key
    prior = config.read_json(state_dir / "index.json", {}) or {}
    prior_pages = prior.get("pages", {})
    baseline = not prior_pages

    site = Site(comp, log)
    noise = [re.compile(p) for p in comp.get("noise_lines", [])]
    min_chars = int(comp.get("min_chars", 200))
    cap = int(max_pages or comp["max_pages"])

    pages: dict[str, dict] = {}
    texts: dict[str, str] = {}
    robots_skipped: list[str] = []
    done: set[str] = set()
    counters = {"fetched": 0, "errors": 0, "main_fetched": 0, "main_errors": 0}
    refused: dict[str, int] = {}          # docs host -> refusals (403/429)
    refused_skipped: list[str] = []
    REFUSAL_LIMIT = 3

    def fetch_one(url: str, via: str):
        fetch_one.last_status = None
        k = url_key(url)
        if k in done:
            return None
        done.add(k)
        if not site.allowed(url):
            robots_skipped.append(url)
            return None
        host = urlsplit(url).netloc.lower()
        is_main = host in site.scope.main_hosts
        if not is_main and refused.get(host, 0) >= REFUSAL_LIMIT:
            refused_skipped.append(url)   # host refuses us: stop asking
            return None
        r = site.fetcher.get(url)
        counters["fetched"] += 1
        counters["main_fetched"] += is_main
        fetch_one.last_status = r["status"]
        rec = {
            "status": r["status"],
            "via": via,
            "type": site.ptype(url),
            "final_url": normalise_url(r["final_url"]) if r["final_url"] else url,
        }
        if r["status"] in (0, 403, 429) or r["status"] >= 500:
            counters["errors"] += 1
            counters["main_errors"] += is_main
            rec["error"] = r["error"]
            if r["status"] in (403, 429) and not is_main:
                refused[host] = refused.get(host, 0) + 1
        if counters["fetched"] % 50 == 0:
            log(f"  [{key}] {counters['fetched']} fetched, {counters['errors']} errors")
        if r["status"] == 200 and "html" in (r["content_type"] or "text/html"):
            ex = extract(decode(r["body"], r["content_type"]), min_chars, noise)
            rec.update({"hash": ex["hash"], "meta_hash": ex["meta_hash"], "meta": ex["meta"],
                        "chars": ex["chars"], "flags": ex["flags"]})
            if urlsplit(rec["final_url"]).netloc.lower() not in site.scope.hosts:
                rec["flags"] = rec["flags"] + ["redirected_offsite"]
            texts[url] = ex["text"]
            pages[url] = rec
            return ex["links"]
        if r["status"] == 200:
            rec["flags"] = ["non_html"]
        pages[url] = rec
        return None

    health, sitemap_stats = discover(site, prior_pages, fetch_one)

    if not health["blocked"]:
        rest = site.queue(exclude=done)
        budget = max(0, cap - counters["fetched"])
        for u, _, via in rest[:budget]:
            fetch_one(u, via)
            # site health is judged on the main marketing host only; a docs host
            # that refuses us is reported, not treated as the site being unseen
            f, e = counters["main_fetched"], counters["main_errors"]
            if f >= 30 and e / f > 0.2:
                health["blocked"] = True
                health["reasons"].append(f"error rate {e}/{f} > 20% (blocked or rate-limited)")
                break
        health["over_cap"] = max(0, len(rest) - budget)

    finished = datetime.now(timezone.utc).isoformat(timespec="seconds")
    ok_pages = {u: r for u, r in pages.items() if r["status"] == 200 and "hash" in r}
    short = sorted(u for u, r in ok_pages.items() if "short_extract" in r.get("flags", []))
    by_host: dict[str, dict] = {}

    def host_stats(u):
        return by_host.setdefault(urlsplit(u).netloc.lower(),
                                  {"read": 0, "short": 0, "errors": 0, "robots_skipped": 0})
    for u, r in pages.items():
        h = host_stats(u)
        if u in ok_pages:
            h["read"] += 1
            h["short"] += int("short_extract" in r.get("flags", []))
        elif r["status"] != 200:
            h["errors"] += 1
    for u in robots_skipped:
        host_stats(u)["robots_skipped"] += 1
    for u in refused_skipped:
        host_stats(u).setdefault("refused_skipped", 0)
        host_stats(u)["refused_skipped"] += 1
    for host, n in refused.items():
        host_stats("https://" + host + "/")["refused"] = n
    health.update({
        "fetched": counters["fetched"], "errors": counters["errors"], "ok_pages": len(ok_pages),
        "short_extracts": short, "robots_skipped": len(robots_skipped),
        "robots_skipped_urls": sorted(robots_skipped), "by_host": dict(sorted(by_host.items())),
        "docs_hosts": sorted(site.docs_hosts), "robots_status_by_host": site.robots_status,
        "requests": site.fetcher.requests, "started": started, "finished": finished,
    })

    # --- diff against prior state -------------------------------------------------
    changes = {"added": [], "removed": [], "resolved": [], "changed": [], "meta_changed": [],
               "unchanged": 0, "not_fetched": []}
    prior_by_key = {url_key(u): (u, r) for u, r in prior_pages.items()}
    for u, rec in pages.items():
        k = url_key(u)
        old = prior_by_key.get(k)
        if old is None:
            if rec["status"] == 200:
                changes["added"].append({"url": u, "type": rec["type"], "via": rec["via"]})
            continue
        ou, orec = old
        if orec.get("status") != 200 and rec["status"] == 200:
            changes["resolved"].append({"url": u, "type": rec["type"], "was": orec.get("status"),
                                        "via": rec["via"]})
        elif orec.get("status") == 200 and rec["status"] in (404, 410):
            changes["removed"].append({"url": u, "type": rec["type"], "status": rec["status"]})
        elif orec.get("status") == 200 and rec["status"] == 200:
            if orec.get("hash") != rec.get("hash"):
                old_text = (state_dir / "pages" / f"{orec['slug']}.txt").read_text(encoding="utf-8") \
                    if orec.get("slug") and (state_dir / "pages" / f"{orec['slug']}.txt").exists() else ""
                ratio, added, removed = _line_diff(old_text, texts[u])
                changes["changed"].append({"url": u, "type": rec["type"], "similarity": ratio,
                                           "added_lines": added, "removed_lines": removed,
                                           "old_chars": orec.get("chars", 0), "new_chars": rec["chars"]})
            elif orec.get("meta_hash") == rec.get("meta_hash"):
                changes["unchanged"] += 1
            if orec.get("meta_hash") != rec.get("meta_hash"):
                diff = {f: [orec.get("meta", {}).get(f, ""), rec["meta"].get(f, "")]
                        for f in rec["meta"] if orec.get("meta", {}).get(f, "") != rec["meta"].get(f, "")}
                if diff:
                    changes["meta_changed"].append({"url": u, "type": rec["type"], "fields": diff})
    seen_keys = {url_key(u) for u in pages}
    changes["not_fetched"] = sorted(u for u in prior_pages if url_key(u) not in seen_keys)

    result = {
        "competitor": key, "name": comp["name"], "run_id": run_id, "baseline": baseline,
        "health": health, "sitemap": sitemap_stats, "changes": changes,
        "inventory": _inventory(ok_pages),
        "state_written": False,
    }

    # --- write state (only if the site was actually seen) ------------------------
    if write_state and not health["blocked"]:
        _write_state(state_dir, prior, pages, texts, run_id)
        result["state_written"] = True
    elif health["blocked"]:
        log(f"  [{key}] NOT SEEN this run: {'; '.join(health['reasons'])}. State untouched.")

    config.write_json(runs_root / run_id / key / "scan.json", result)
    return result


def _inventory(ok_pages: dict) -> dict:
    inv: dict[str, int] = {}
    for r in ok_pages.values():
        inv[r["type"]] = inv.get(r["type"], 0) + 1
    return dict(sorted(inv.items()))


def _write_state(state_dir: Path, prior: dict, pages: dict, texts: dict, run_id: str) -> None:
    pages_dir = state_dir / "pages"
    tmp_dir = state_dir / "pages.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    old_pages = prior.get("pages", {})
    old_by_key = {url_key(u): (u, r) for u, r in old_pages.items()}
    new_index: dict[str, dict] = {}

    # carry forward pages not fetched this run (cap or discovery change) untouched
    fetched_keys = {url_key(u) for u in pages}
    for u, r in old_pages.items():
        if url_key(u) not in fetched_keys:
            new_index[u] = r
            if r.get("slug") and (pages_dir / f"{r['slug']}.txt").exists():
                shutil.copy2(pages_dir / f"{r['slug']}.txt", tmp_dir / f"{r['slug']}.txt")

    for u, rec in pages.items():
        old = old_by_key.get(url_key(u), (None, {}))[1]
        rec = dict(rec)
        rec["first_seen"] = old.get("first_seen", run_id)
        rec["last_seen"] = run_id if rec["status"] == 200 else old.get("last_seen")
        if rec["status"] == 200 and "hash" in rec:
            rec["slug"] = slug_for(u)
            rec["last_changed"] = run_id if old.get("hash") != rec["hash"] else old.get("last_changed", run_id)
            (tmp_dir / f"{rec['slug']}.txt").write_text(texts[u] + "\n", encoding="utf-8", newline="\n")
        elif old.get("slug") and (pages_dir / f"{old['slug']}.txt").exists():
            # page gone or erroring: keep its last good text for reference
            rec["slug"] = old["slug"]
            rec["gone_since"] = old.get("gone_since", run_id)
            shutil.copy2(pages_dir / f"{old['slug']}.txt", tmp_dir / f"{old['slug']}.txt")
        rec.pop("via", None)
        new_index[u] = rec

    if pages_dir.exists():
        shutil.rmtree(pages_dir)
    tmp_dir.rename(pages_dir)
    config.write_json(state_dir / "index.json", {"last_run": run_id, "pages": dict(sorted(new_index.items()))})


def load_state_texts(state_dir: Path) -> tuple[dict, dict[str, str]]:
    idx = config.read_json(state_dir / "index.json", {}) or {}
    pages = idx.get("pages", {})
    texts = {}
    for u, r in pages.items():
        if r.get("status") == 200 and r.get("slug"):
            p = state_dir / "pages" / f"{r['slug']}.txt"
            if p.exists():
                texts[u] = p.read_text(encoding="utf-8")
    return pages, texts
