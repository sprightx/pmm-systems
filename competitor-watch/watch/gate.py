"""Layer 2: the materiality gate. Closed rules, no LLM.

Assigns every change a tier, evaluates tripwires, gathers evidence snippets
for each claim, and writes `packet.json`: the only input the analysis layer
gets. On a baseline run there are no changes; the packet carries the
inventory, tripwires already true, and claim evidence instead.

Tiers
  T1  critical tripwire firing for the first time; a watched URL that used to
      fail now resolving; a new pricing, product or comparison page
  T2  metadata change on a key page; new case study; heavy rewrite of a key
      page; a non-critical tripwire firing for the first time; a key page gone
  T3  routine: new blog/resource pages, light edits; listed in an appendix
  T0  noise: trivial edits; dropped and counted
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import config
from .crawl import url_key
from .scan import load_state_texts

KEY_TYPES = {"home", "pricing", "comparison", "product", "solutions", "support", "compliance"}
NEW_PAGE_T1 = {"pricing", "product", "comparison"}
SNIPPET = 160


def _snippet(text: str, m: re.Match) -> str:
    a = max(0, m.start() - SNIPPET // 2)
    b = min(len(text), m.end() + SNIPPET // 2)
    s = text[a:b].replace("\n", " / ")
    return ("…" if a else "") + s + ("…" if b < len(text) else "")


def _find(rx: re.Pattern, texts: dict[str, str], urls: list[str], limit: int = 4) -> tuple[int, list[dict]]:
    hits, count = [], 0
    for u in urls:
        m = rx.search(texts[u])
        if m:
            count += 1
            if len(hits) < limit:
                hits.append({"url": u, "snippet": _snippet(texts[u], m)})
    return count, hits


def _tier_changes(scan: dict, tw_first: dict) -> list[dict]:
    out = []
    ch = scan["changes"]
    for c in ch["resolved"]:
        tier = "T1" if c.get("via") == "watch" or c["type"] in NEW_PAGE_T1 else "T2"
        out.append({"kind": "url-resolved", "tier": tier, **c})
    for c in ch["added"]:
        if c["type"] in NEW_PAGE_T1:
            tier = "T1"
        elif c["type"] in {"case_study", "compliance", "support", "solutions"}:
            tier = "T2"
        else:
            tier = "T3"
        out.append({"kind": "page-added", "tier": tier, **c})
    for c in ch["removed"]:
        out.append({"kind": "page-removed", "tier": "T2" if c["type"] in KEY_TYPES else "T3", **c})
    for c in ch["changed"]:
        delta = abs(c["new_chars"] - c["old_chars"])
        small = c["similarity"] >= 0.98 and delta < 80
        if small:
            tier = "T0"
        elif c["type"] in KEY_TYPES and c["similarity"] < 0.6:
            tier = "T2"
        else:
            tier = "T3"
        out.append({"kind": "content-changed", "tier": tier, **c})
    for c in ch["meta_changed"]:
        out.append({"kind": "meta-changed", "tier": "T2" if c["type"] in KEY_TYPES else "T3", **c})
    for t in tw_first.values():
        out.append({"kind": "tripwire-fired", "tier": "T1" if t["severity"] == "critical" else "T2",
                    "tripwire": t["id"], "url": t["hits"][0]["url"] if t["hits"] else "", **t})
    return out


def run_gate(run_id: str, state_root: Path, runs_root: Path) -> dict:
    registry = config.load_registry()
    tripwires = config.load_tripwires()
    all_claims = config.load_all_claims()
    run_dir = runs_root / run_id
    sites, changes, tw_report, claims_out = {}, [], [], []
    t0 = 0

    for comp_key, comp in registry["competitors"].items():
        scan = config.read_json(run_dir / comp_key / "scan.json")
        if scan is None:
            continue
        state_dir = state_root / comp_key
        pages, texts = load_state_texts(state_dir)
        seen = scan["state_written"]
        ok_urls = sorted(texts)
        sites[comp_key] = {
            "name": comp["name"], "role": comp.get("role", "competitor"),
            "seen": seen, "baseline": scan["baseline"], "health": scan["health"],
            "sitemap": scan["sitemap"], "inventory": scan["inventory"],
            "pages_in_state": len(ok_urls),
            "watch_urls": {u: next((r["status"] for k, r in pages.items() if url_key(k) == url_key(u)), None)
                           for u in comp.get("watch_urls", [])},
            "key_pages": sorted(u for u in ok_urls if pages[u]["type"] in KEY_TYPES),
        }

        # tripwires: evaluated on current state; first firing is a change
        tw_state_path = state_dir / "tripwires.json"
        tw_state = config.read_json(tw_state_path, {}) or {}
        tw_first = {}
        for tw in tripwires:
            if comp_key not in tw.get("competitors", []):
                continue
            types = set(tw.get("page_types", []))
            url_rx = re.compile(tw["url_pattern"]) if tw.get("url_pattern") else None
            scope_urls = [u for u in ok_urls
                          if (not types or pages[u]["type"] in types)
                          and (not url_rx or url_rx.search(urlsplit(u).path))]
            rx = re.compile(tw["pattern"], re.I if tw.get("ignore_case", True) else 0)
            count, hits = _find(rx, texts, scope_urls, limit=5)
            fired = count > 0
            history = tw_state.get(tw["id"], {}).get("history", {})
            earlier = [r for r in sorted(history) if r < run_id]
            prev = {"fired": history[earlier[-1]]} if earlier else {}
            entry = {"id": tw["id"], "competitor": comp_key, "severity": tw["severity"],
                     "description": tw["description"], "linked_claims": tw.get("claims", []),
                     "battlecard_lines": tw.get("battlecard_lines", []),
                     "fired": fired, "page_count": count, "pages_checked": len(scope_urls), "hits": hits}
            if fired and not prev.get("fired"):
                if scan["baseline"]:
                    entry["status"] = "true-at-baseline"
                else:
                    entry["status"] = "first-fire"
                    tw_first[tw["id"]] = entry
            elif fired:
                entry["status"] = "still-firing"
            elif prev.get("fired"):
                entry["status"] = "stopped-firing"
            else:
                entry["status"] = "quiet"
            tw_report.append(entry)
            if seen:
                history = dict(history)
                history[run_id] = fired
                tw_state[tw["id"]] = {"history": history, "page_count": count}
        if seen:
            config.write_json(tw_state_path, tw_state)

        if not scan["baseline"]:
            for c in _tier_changes(scan, tw_first):
                c["competitor"] = comp_key
                if c["tier"] == "T0":
                    t0 += 1
                else:
                    changes.append(c)

        # claim evidence: deterministic search, judged later by the analysis layer
        claims = all_claims.get(comp_key, {}).get("claims", [])
        for cl in claims:
            ev = []
            src_key = url_key(cl.get("source", "")) if cl.get("source") else None
            src_url = next((u for u in ok_urls if url_key(u) == src_key), None)
            src_status = next((r.get("status") for u, r in pages.items() if url_key(u) == src_key), None)
            ordered = ([src_url] if src_url else []) + [u for u in ok_urls if u != src_url]
            for pat in cl.get("evidence", []):
                rx = re.compile(pat, re.I)
                count, hits = _find(rx, texts, ordered, limit=4)
                ev.append({"pattern": pat, "page_count": count, "hits": hits,
                           "on_source_page": bool(src_url and rx.search(texts[src_url]))})
            claims_out.append({
                "competitor": comp_key, "id": cl["id"], "section": cl["section"], "claim": cl["claim"],
                "as_of": cl["as_of"], "status": cl["status"], "source": cl.get("source", ""),
                "source_in_crawl": src_url is not None, "source_status": src_status,
                "counter": cl.get("counter", ""), "trigger": cl.get("trigger", ""),
                "evidence": ev, "site_seen": seen, "pages_crawled": len(ok_urls),
            })

    t1 = [c for c in changes if c["tier"] == "T1"]
    t2 = [c for c in changes if c["tier"] == "T2"]
    t3 = [c for c in changes if c["tier"] == "T3"]
    baseline = all(s["baseline"] for s in sites.values()) if sites else True
    packet = {
        "run_id": run_id,
        "mode": "baseline" if baseline else "watch",
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sites": sites,
        "for_analysis": {"T1": t1, "T2": t2},
        "appendix": {"T3": [{k: c.get(k) for k in ("competitor", "kind", "url", "type")} for c in t3],
                     "T0_count": t0},
        "tripwires": tw_report,
        "claims": claims_out,
    }
    config.write_json(run_dir / "packet.json", packet)
    return packet
