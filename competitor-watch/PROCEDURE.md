# Procedure

The steps every run follows. The `/competitor-watch` skill points here, so a change to the process is a reviewed change to this file, not a change to a prompt. Run every command from `competitor-watch/`.

`RUN` is the run ID, which is today's date (`YYYY-MM-DD`).

## 1. Run the scan (deterministic)

If `registry.toml` has changed since the last run, run `python -m watch plan` first and have a person review `scope/<site>.md` before crawling.

```
python -m watch scan --run RUN
```

This crawls every site in `registry.toml` (all sites in parallel, one request every 1.5 s per host), diffs each page against `state/`, and writes `runs/RUN/<site>/scan.json`.

**Stop if** a site is reported as `NOT SEEN`. Its state is untouched. Carry on with the other sites. The report will say the site wasn't seen. Never describe an unseen site as unchanged.

## 2. Run the gate and read the packet

```
python -m watch gate --run RUN
```

This writes `runs/RUN/packet.json`, which is the only input for analysis. Read:
- `sites`: health, inventory and watched URLs
- `for_analysis.T1` and `for_analysis.T2`: the material changes. They're empty on a baseline run
- `tripwires`: which fired, with status `first-fire`, `true-at-baseline`, `still-firing` or `stopped-firing`
- `claims`: every claim, with the evidence snippets the gate found

Don't open the crawled pages wholesale. If a snippet isn't enough to judge, read only that page's file in `state/<site>/pages/`.

## 3. Load positioning

Read `matrix.md` and the battle cards (`battlecards/*.md`) for every competitor that has a T1 or T2 item or a fired tripwire. On a baseline run, read all of them.

## 4. Write one structured finding per item

Write `runs/RUN/findings.json` as `{"findings": [...]}`, following [rubric.md](rubric.md):
- one `claim_check` finding for every claim in the packet
- one `tripwire` finding for every tripwire with status `first-fire` or `true-at-baseline`
- one `change` finding for every T1 and T2 item

Every `evidence_quote` must be copied exactly from the crawled text. Then run:

```
python -m watch validate --run RUN
```

Fix every error before going on. The validator rejects values outside the closed lists and quotes that aren't on the page.

## 5. Draft edits

Write `runs/RUN/edits.json` as `{"edits": [...]}`, with each edit in this form:

```json
{"id": "E01", "op": "replace_text", "target": "PRK-SUP-02", "field": "claim",
 "old": "<current text, exactly>", "new": "<proposed text>", "reason": "F07: ...",
 "source": "<url, optional>", "decision": "pending"}
```

The available ops:
- `replace_text`: change one field of a claim (`claim`, `counter`, `trigger`, `source` or `evidence`)
- `flag_stale`: set a claim's status to stale
- `trigger_fired`: record that a claim's monitoring trigger has fired

Battle cards are flag-only. Name the line in the finding's `invalidates` and give a `recommendation`. Never edit the card.

## 6. Render the report

```
python -m watch report --run RUN
```

This writes `reports/RUN-baseline.md` (first run) or `reports/RUN-watch.md`.

## 7. Review sales guidance

Any edit to a `counter` field (a sales counter-message) goes through a separate review pass before a person sees it. The reviewer is a subagent briefed as a senior B2B sales enablement lead. It checks that the counter is true on the evidence, can be defended on a call, and doesn't over-claim. It records `"review": {"by": "enablement-review-agent", "verdict": "pass" | "revise", "note": "..."}` on the edit. `apply` refuses any counter edit without a `pass`.

## 8. Approve, apply, publish

```
python -m watch preview --run RUN
```

Show the person every edit as before and after. They approve, amend or drop each one, and the decision is recorded in `edits.json` (`approved`, `amended` or `dropped`). Then:

```
python -m watch apply --run RUN      # all-or-nothing; regenerates matrix.md
python -m watch validate --run RUN
python -m watch report --run RUN     # re-render with the decisions
```

Commit the state, the run and the report together: `git add -A && git commit -m "competitor-watch RUN"`.
