"""Claim store validation, findings validation, and approved edit operations.

Edits are drafted by the analysis layer as data (runs/<id>/edits.json), shown
as before/after, and applied only when a person has marked them approved or
amended. Battle cards are flag-only: no edit op touches them.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path
from urllib.parse import urlsplit

from . import config
from .crawl import url_key
from .scan import load_state_texts

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
BC_LINE = re.compile(r"\[([A-Z]{3}-BC-\d{2})\]")
EDITABLE_FIELDS = {"claim", "counter", "trigger", "source", "evidence"}


def battlecard_lines() -> dict[str, str]:
    out = {}
    for p in sorted(config.BATTLECARDS_DIR.glob("*.md")):
        for line in p.read_text(encoding="utf-8").splitlines():
            for m in BC_LINE.finditer(line):
                out[m.group(1)] = f"{p.name}: {line.strip()}"
    return out


def validate_claims() -> list[str]:
    errs, ids = [], set()
    for path in config.claim_files():
        try:
            data = config.load_toml(path)
        except Exception as e:  # noqa: BLE001
            errs.append(f"{path.name}: TOML parse error: {e}")
            continue
        if data.get("competitor") != path.stem:
            errs.append(f"{path.name}: competitor field must be '{path.stem}'")
        for i, c in enumerate(data.get("claims", [])):
            where = f"{path.name}[{i}] {c.get('id', '?')}"
            for f in ("id", "section", "claim", "as_of", "status", "source", "evidence"):
                if f not in c:
                    errs.append(f"{where}: missing {f}")
            if c.get("id") in ids:
                errs.append(f"{where}: duplicate id")
            ids.add(c.get("id"))
            if c.get("section") not in config.SECTIONS:
                errs.append(f"{where}: section '{c.get('section')}' not in closed list")
            if c.get("status") not in config.CLAIM_STATUS:
                errs.append(f"{where}: status '{c.get('status')}' not in {config.CLAIM_STATUS}")
            if not DATE.match(str(c.get("as_of", ""))):
                errs.append(f"{where}: as_of must be YYYY-MM-DD")
            if c.get("source") and not str(c["source"]).startswith("http"):
                errs.append(f"{where}: source must be a URL")
            for pat in c.get("evidence", []):
                try:
                    re.compile(pat)
                except re.error as e:
                    errs.append(f"{where}: bad evidence regex {pat!r}: {e}")
    return errs


def _norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return " ".join(s.lower().split())


def validate_findings(run_id: str, state_root: Path = config.STATE_DIR,
                      runs_root: Path = config.RUNS_DIR) -> list[str]:
    errs = []
    data = config.read_json(runs_root / run_id / "findings.json")
    if data is None:
        return [f"runs/{run_id}/findings.json not found"]
    packet = config.read_json(runs_root / run_id / "packet.json", {})
    claim_ids = {c["id"] for c in packet.get("claims", [])}
    tw_ids = {t["id"] for t in packet.get("tripwires", [])}
    bc = battlecard_lines()
    texts_cache: dict[str, dict[str, str]] = {}
    seen_ids = set()
    for f in data.get("findings", []):
        where = f"finding {f.get('id', '?')}"
        if f.get("id") in seen_ids:
            errs.append(f"{where}: duplicate id")
        seen_ids.add(f.get("id"))
        if f.get("type") not in config.FINDING_TYPES:
            errs.append(f"{where}: type must be one of {config.FINDING_TYPES}")
        if f.get("impact") not in config.IMPACT:
            errs.append(f"{where}: impact must be one of {config.IMPACT}")
        if f.get("action") not in config.ACTIONS:
            errs.append(f"{where}: action must be one of {config.ACTIONS}")
        if f.get("type") == "claim_check":
            if f.get("claim_id") not in claim_ids:
                errs.append(f"{where}: unknown claim_id {f.get('claim_id')}")
            if f.get("verdict") not in config.VERDICTS:
                errs.append(f"{where}: verdict must be one of {config.VERDICTS}")
        else:
            if f.get("classification") not in config.CLASSIFICATIONS:
                errs.append(f"{where}: classification must be one of the 11 in rubric.md")
            if f.get("type") == "tripwire" and f.get("tripwire_id") not in tw_ids:
                errs.append(f"{where}: unknown tripwire_id {f.get('tripwire_id')}")
        for ref in f.get("invalidates", []):
            if ref not in claim_ids and ref not in bc:
                errs.append(f"{where}: invalidates '{ref}' is neither a claim id nor a battle-card line")
        # quotes must exist verbatim (whitespace/case-insensitive) in the crawled text
        q, u = f.get("evidence_quote", ""), f.get("evidence_url", "")
        if q:
            # evidence can come from another site, e.g. a BizAway claim about
            # Navan checked against Navan's own page
            comp = f.get("evidence_site", f.get("competitor"))
            if comp not in texts_cache:
                texts_cache[comp] = load_state_texts(state_root / comp)[1]
            texts = texts_cache[comp]
            page = next((t for k, t in texts.items() if url_key(k) == url_key(u)), None)
            if page is None:
                errs.append(f"{where}: evidence_url not in crawled state: {u}")
            elif _norm(q) not in _norm(page):
                errs.append(f"{where}: evidence_quote not found on {u}: {q[:80]!r}")
        elif f.get("verdict") in ("confirmed", "partly-confirmed", "contradicted") or f.get("type") != "claim_check":
            errs.append(f"{where}: evidence_quote required for this verdict/type")
    return errs


def load_edits(run_id: str, runs_root: Path = config.RUNS_DIR) -> dict:
    return config.read_json(runs_root / run_id / "edits.json", {"edits": []})


def _claim_index(all_claims: dict) -> dict[str, tuple[str, int]]:
    return {c["id"]: (comp, i) for comp, d in all_claims.items() for i, c in enumerate(d.get("claims", []))}


def check_edit(e: dict, all_claims: dict) -> str | None:
    idx = _claim_index(all_claims)
    if e.get("op") not in config.EDIT_OPS:
        return f"op must be one of {config.EDIT_OPS}"
    if e.get("decision") not in config.DECISIONS:
        return f"decision must be one of {config.DECISIONS}"
    if e.get("target") not in idx:
        return f"unknown claim id {e.get('target')}"
    comp, i = idx[e["target"]]
    claim = all_claims[comp]["claims"][i]
    if e["op"] == "replace_text":
        field = e.get("field", "claim")
        if field not in EDITABLE_FIELDS:
            return f"field must be one of {sorted(EDITABLE_FIELDS)}"
        if e.get("decision") != "applied" and claim.get(field) != e.get("old"):
            return f"'old' does not match current {field} of {e['target']} (stale edit?)"
        if field == "counter" and e.get("decision") in ("approved", "amended"):
            rv = e.get("review", {})
            if rv.get("verdict") != "pass":
                return "sales-guidance edit (counter) needs review.verdict == 'pass' before applying"
    return None


def preview(run_id: str) -> str:
    all_claims = config.load_all_claims()
    out = []
    for e in load_edits(run_id).get("edits", []):
        err = check_edit(e, all_claims)
        head = f"[{e.get('id')}] {e.get('op')} {e.get('target')} ({e.get('decision')})"
        out.append(head + (f"  !! {err}" if err else ""))
        if e.get("op") == "replace_text":
            out.append(f"   field: {e.get('field', 'claim')}")
            out.append(f"   BEFORE: {e.get('old')}")
            out.append(f"   AFTER:  {e.get('new')}")
        else:
            out.append(f"   {e.get('reason', '')}")
        out.append("")
    return "\n".join(out) or "(no edits)"


def apply(run_id: str) -> tuple[int, list[str]]:
    all_claims = config.load_all_claims()
    edits_doc = load_edits(run_id)
    errs, applied = [], 0
    work = copy.deepcopy(all_claims)
    idx = _claim_index(work)
    for e in edits_doc.get("edits", []):
        if e.get("decision") not in ("approved", "amended"):
            continue
        err = check_edit(e, work)
        if err:
            errs.append(f"[{e.get('id')}] {err}")
            continue
        comp, i = idx[e["target"]]
        c = work[comp]["claims"][i]
        if e["op"] == "replace_text":
            c[e.get("field", "claim")] = e["new"]
            c["as_of"] = run_id[:10]
            if e.get("source"):
                c["source"] = e["source"]
            if c["status"] in ("stale", "needs-research") and e.get("field", "claim") == "claim":
                c["status"] = "current"
        elif e["op"] == "flag_stale":
            c["status"] = "stale"
            c["note"] = f"{run_id}: {e.get('reason', '')}".strip()
        elif e["op"] == "trigger_fired":
            c["trigger_status"] = f"fired {run_id}: {e.get('reason', '')}".strip()
        e["decision"] = "applied"
        applied += 1
    if errs:
        return 0, errs  # all-or-nothing
    for comp, data in work.items():
        if data != all_claims[comp]:
            config.write_claims(comp, data)
    config.write_json(config.RUNS_DIR / run_id / "edits.json", edits_doc)
    return applied, []
