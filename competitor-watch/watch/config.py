"""Paths, config loading and the claim-file writer.

Config files are TOML so they can be read with the standard library (tomllib).
Claim files are also *written* by `apply`, so this module includes a small
writer for the fixed claim schema.
"""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLAIMS_DIR = ROOT / "claims"
STATE_DIR = ROOT / "state"
RUNS_DIR = ROOT / "runs"
REPORTS_DIR = ROOT / "reports"
BATTLECARDS_DIR = ROOT / "battlecards"
MATRIX_PATH = ROOT / "matrix.md"

# Closed lists. Changing these is a procedure change: update rubric.md too.
SECTIONS = [
    "Positioning",
    "Support model",
    "Support proof",
    "AI role",
    "Pricing model",
    "Flexible cancellation",
    "Markets and localisation",
    "Compliance",
    "Scale and proof",
]
CLAIM_STATUS = ["current", "stale", "needs-research", "retired"]
CLASSIFICATIONS = [
    # named in the original article
    "product-launch",
    "capability-added",
    "messaging-shift",
    "proof-added",
    "compliance-posture-change",
    # added for this build
    "pricing-change",
    "market-entry",
    "partnership-integration",
    "support-model-change",
    "capability-removed",
    "competitive-targeting",
]
IMPACT = ["HIGH", "MEDIUM", "LOW"]
ACTIONS = [
    "update-matrix",
    "update-battlecard",
    "brief-sales",
    "request-research",
    "no-action",
    "raise-claim-conflict",  # own-site claims that contradict each other
]
VERDICTS = ["confirmed", "partly-confirmed", "contradicted", "not-found", "out-of-scope"]
FINDING_TYPES = ["claim_check", "tripwire", "change"]
EDIT_OPS = ["replace_text", "flag_stale", "trigger_fired"]
DECISIONS = ["pending", "approved", "amended", "dropped", "applied"]


def load_toml(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load_registry() -> dict:
    reg = load_toml(ROOT / "registry.toml")
    defaults = reg.get("defaults", {})
    comps = {}
    for key, c in reg.get("competitors", {}).items():
        merged = dict(defaults)
        merged.update(c)
        merged["key"] = key
        comps[key] = merged
    reg["competitors"] = comps
    return reg


def load_tripwires() -> list[dict]:
    return load_toml(ROOT / "tripwires.toml").get("tripwire", [])


def claim_files() -> list[Path]:
    return sorted(CLAIMS_DIR.glob("*.toml"))


def load_claims(comp: str) -> dict:
    return load_toml(CLAIMS_DIR / f"{comp}.toml")


def load_all_claims() -> dict[str, dict]:
    return {p.stem: load_toml(p) for p in claim_files()}


# --- claim writer -----------------------------------------------------------

CLAIM_FIELD_ORDER = [
    "id", "section", "claim", "as_of", "status", "source", "evidence",
    "counter", "trigger", "trigger_status", "note",
]


def _toml_str(s: str) -> str:
    # JSON string escapes are a valid subset of TOML basic strings.
    return json.dumps(s, ensure_ascii=False)


def _toml_value(v) -> str:
    if isinstance(v, str):
        return _toml_str(v)
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise TypeError(f"unsupported TOML value: {v!r}")


def dump_claims(data: dict) -> str:
    lines = []
    header = data.get("_header")
    if header:
        lines += [f"# {h}" if h else "#" for h in header.splitlines()]
        lines.append("")
    for k in ("competitor", "name", "role"):
        if k in data:
            lines.append(f"{k} = {_toml_value(data[k])}")
    lines.append("")
    for c in data.get("claims", []):
        lines.append("[[claims]]")
        keys = [k for k in CLAIM_FIELD_ORDER if k in c] + sorted(
            k for k in c if k not in CLAIM_FIELD_ORDER
        )
        for k in keys:
            lines.append(f"{k} = {_toml_value(c[k])}")
        lines.append("")
    return "\n".join(lines)


def read_header(path: Path) -> str:
    """Leading comment block of a claim file, preserved on rewrite."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            out.append(re.sub(r"^# ?", "", line))
        elif line.strip() == "" and out:
            break
        elif line.strip() == "":
            continue
        else:
            break
    return "\n".join(out)


def write_claims(comp: str, data: dict) -> None:
    path = CLAIMS_DIR / f"{comp}.toml"
    data = dict(data)
    data["_header"] = read_header(path) if path.exists() else ""
    text = dump_claims(data)
    tomllib.loads(text)  # round-trip check before touching the file
    path.write_text(text, encoding="utf-8", newline="\n")


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))
