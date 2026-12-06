"""python -m watch <command>

  scan      crawl and diff (layer 1). Writes runs/<id>/<site>/scan.json and state/
  gate      materiality gate (layer 2). Writes runs/<id>/packet.json
  validate  check claim stores, matrix, and (with --run) findings and edits
  preview   show drafted edits as before/after
  apply     apply edits marked approved/amended (all-or-nothing)
  render    regenerate matrix.md from the claim stores
  report    render reports/<id>-<mode>.md from packet + findings + edits
"""
from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from . import claims, config, gate, render, scan


def _sites(arg: list[str] | None, registry: dict) -> list[dict]:
    keys = arg or list(registry["competitors"])
    unknown = [k for k in keys if k not in registry["competitors"]]
    if unknown:
        sys.exit(f"unknown site(s): {unknown}. Known: {list(registry['competitors'])}")
    return [registry["competitors"][k] for k in keys]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m watch", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan")
    s.add_argument("--site", action="append", help="registry key; repeatable; default all")
    s.add_argument("--run", default=date.today().isoformat())
    s.add_argument("--max-pages", type=int)
    s.add_argument("--state-dir", type=Path, default=config.STATE_DIR)
    s.add_argument("--runs-dir", type=Path, default=config.RUNS_DIR)
    s.add_argument("--no-write", action="store_true", help="do not update state")

    pl = sub.add_parser("plan", help="list the URLs a scan would read (no page fetches beyond hubs)")
    pl.add_argument("--site", action="append")

    g = sub.add_parser("gate")
    g.add_argument("--run", required=True)
    g.add_argument("--state-dir", type=Path, default=config.STATE_DIR)
    g.add_argument("--runs-dir", type=Path, default=config.RUNS_DIR)

    v = sub.add_parser("validate")
    v.add_argument("--run")

    for name in ("preview", "apply", "report"):
        p = sub.add_parser(name)
        p.add_argument("--run", required=True)

    sub.add_parser("render")

    a = ap.parse_args(argv)

    if a.cmd == "scan":
        registry = config.load_registry()
        sites = _sites(a.site, registry)
        # different hosts crawl in parallel; each host is still rate-limited
        with ThreadPoolExecutor(max_workers=len(sites)) as ex:
            futs = {c["key"]: ex.submit(scan.run_scan, c, a.run, a.state_dir, a.runs_dir,
                                        a.max_pages, not a.no_write) for c in sites}
        for k, f in futs.items():
            r = f.result()
            h, ch = r["health"], r["changes"]
            seen = "NOT SEEN" if h["blocked"] else "seen"
            print(f"{k}: {seen}; {h['ok_pages']} pages ok, {h['errors']} errors, "
                  f"{len(h['short_extracts'])} short; baseline={r['baseline']}; "
                  f"added={len(ch['added'])} changed={len(ch['changed'])} removed={len(ch['removed'])} "
                  f"resolved={len(ch['resolved'])} meta={len(ch['meta_changed'])} unchanged={ch['unchanged']}")
        return 0

    if a.cmd == "plan":
        registry = config.load_registry()
        sites = _sites(a.site, registry)
        with ThreadPoolExecutor(max_workers=len(sites)) as ex:
            futs = {c["key"]: ex.submit(scan.run_plan, c) for c in sites}
        out_dir = config.ROOT / "scope"
        out_dir.mkdir(exist_ok=True)
        for k, f in futs.items():
            p = f.result()
            path = out_dir / f"{k}.md"
            path.write_text(render.render_plan(p), encoding="utf-8", newline="\n")
            readable = sum(r["robots_allowed"] for r in p["rows"])
            print(f"{k}: {len(p['rows'])} URLs in scope ({readable} allowed by robots.txt) -> {path.relative_to(config.ROOT)}")
        return 0

    if a.cmd == "gate":
        p = gate.run_gate(a.run, a.state_dir, a.runs_dir)
        fired = sum(1 for t in p["tripwires"] if t["fired"])
        print(f"mode={p['mode']} T1={len(p['for_analysis']['T1'])} T2={len(p['for_analysis']['T2'])} "
              f"T3={len(p['appendix']['T3'])} T0={p['appendix']['T0_count']} "
              f"tripwires fired={fired}/{len(p['tripwires'])} claims={len(p['claims'])}")
        return 0

    if a.cmd == "validate":
        errs = claims.validate_claims()
        if not render.matrix_is_current():
            errs.append("matrix.md differs from the claim stores: run `python -m watch render` (never edit it by hand)")
        if a.run:
            errs += claims.validate_findings(a.run)
            all_claims = config.load_all_claims()
            for e in claims.load_edits(a.run).get("edits", []):
                err = claims.check_edit(e, all_claims)
                if err:
                    errs.append(f"edit {e.get('id')}: {err}")
        for e in errs:
            print("ERROR", e)
        print("ok" if not errs else f"{len(errs)} error(s)")
        return 1 if errs else 0

    if a.cmd == "preview":
        print(claims.preview(a.run))
        return 0

    if a.cmd == "apply":
        n, errs = claims.apply(a.run)
        for e in errs:
            print("ERROR", e)
        if errs:
            print("nothing applied")
            return 1
        render.write_matrix()
        print(f"applied {n} edit(s); matrix.md regenerated")
        return 0

    if a.cmd == "render":
        render.write_matrix()
        print(f"wrote {config.MATRIX_PATH.relative_to(config.ROOT)}")
        return 0

    if a.cmd == "report":
        path = render.write_report(a.run)
        print(f"wrote {path.relative_to(config.ROOT)}")
        return 0
    return 1
