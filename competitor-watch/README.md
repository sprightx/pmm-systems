# competitor-watch

A competitive matrix or battle card goes stale quietly. A competitor ships a pricing page, claims something you said they lack, or starts naming you, and nobody notices until a rep gets caught out on a call. This system watches competitor websites and tells you **which line of your sales material just stopped being true**.

It's a working build of the design in [Competitor watch: deterministic detection, AI interpretation](https://smorrisrosenstein.com/competitor-watch-article), run here on **BizAway vs Navan and Perk**.

**First run (baseline), 6 December 2026:** [report](reports/2026-12-06-baseline.md) · [competitive matrix](matrix.md) · battle cards: [Navan](battlecards/navan.md), [Perk](battlecards/perk.md)

**Also from the same crawl:** [BizAway website contradictions](reports/2026-12-06-bizaway-contradictions.md), eight places where bizaway.com contradicts itself, with links to each page.

646 pages read across the three sites. 36 claims were checked and 41 findings recorded. 16 matrix edits were approved and applied. The headline: both Navan and Perk now claim in-house human support, which was BizAway's stated difference. BizAway's own comparison pages make claims about both competitors that the competitors' sites contradict.

## How it works

The rule is: **deterministic detection, AI interpretation.** If you ask an AI model to re-read websites and update a document, the results drift and it misses things over repeated runs. So everything that decides *what changed* is plain Python. Claude only decides *what it means*.

| Layer | What it does | Built with |
|---|---|---|
| 1. Crawl and diff | Finds pages through sitemaps plus links harvested from hub pages. Strips navigation, footers and cookie banners, normalises the text, hashes it, and diffs it against the copy stored in git | Python standard library ([watch/crawl.py](watch/crawl.py), [extract.py](watch/extract.py), [scan.py](watch/scan.py)) |
| 2. Materiality gate | Closed rules give each change a tier (T1 critical … T0 noise) and evaluate tripwires from the battle cards. Only T1 and T2 go to analysis | Python ([watch/gate.py](watch/gate.py), [tripwires.toml](tripwires.toml)) |
| 3. Analysis | One structured finding per item: classification, impact, action, and which claim it invalidates, all from closed lists. Quotes are checked against the crawled text | Claude Code skill + [rubric.md](rubric.md), validated by [watch/claims.py](watch/claims.py) |
| 4. Delivery | Report and matrix rendered from data. Matrix edits are applied only after a person approves them. Battle cards are flag-only | Python ([watch/render.py](watch/render.py)), Markdown in this repo |

The run itself is a Claude Code skill (`/competitor-watch`). The skill is deliberately thin and points to [PROCEDURE.md](PROCEDURE.md), so every run follows the same eight steps and a change to the process is a reviewed diff.

### Scope: sales-relevant pages only

The crawl doesn't read whole sites. It reads only the pages that carry claims sales has to answer: product capabilities, service levels and support, pricing, solutions, case studies, security and compliance, comparison pages, and public documentation where it exists. Blogs, press, careers, legal and SEO content are discovered but not read. The languages are English plus BizAway's markets (Spanish, Italian, Dutch). Perk's case studies are English only, and its 712-article help centre is cut to a fixed list of 21 articles on support, disruption handling and its MCP server.

`python -m watch plan` lists the exact URLs before anything is crawled, so the scope can be reviewed first. On 6 December 2026 the list was 200 BizAway, 127 Navan and 343 Perk URLs ([scope/](scope/)).

### Safeguards

- **A blocked crawl doesn't touch state.** If a site can't be read, the report says it "wasn't seen this run". It never implies nothing changed.
- **Absence is dated.** The report says "not found in N pages read on 6 December 2026", never "they don't have X".
- **Quotes are verified.** `validate` rejects any finding whose quote isn't on the crawled page.
- **Closed lists.** There are 11 classifications, 3 impact levels and 6 actions. The wording of notes can vary from run to run; what surfaces and how it's rated shouldn't.
- **The matrix is generated.** [matrix.md](matrix.md) is rendered from the claim stores in [claims/](claims/), and `validate` fails if someone edits it by hand. Every claim has an ID, a section, an as-of date, a status and a source.
- **People approve edits.** Claude drafts edits to claims as data (`replace_text`, `flag_stale`, `trigger_fired`). A person approves, amends or drops each one, and only then are they applied. Changes to sales counter-messages go through a separate review first.
- **Polite crawling.** The crawler respects robots.txt (including wildcard rules), sends one request every 1.5 seconds per host, and never logs in or submits forms.

## Run it

You need Python 3.11 or later. There are no dependencies to install.

```
cd competitor-watch
python -m watch plan                       # list the URLs a scan would read -> scope/<site>.md (review this first)
python -m watch scan --run 2026-12-13      # crawl + diff (about 15 minutes for all three sites)
python -m watch gate --run 2026-12-13      # tiers, tripwires, claim evidence -> runs/<id>/packet.json
# analysis: run /competitor-watch in Claude Code, or follow PROCEDURE.md steps 3-5
python -m watch validate --run 2026-12-13
python -m watch report --run 2026-12-13
python -m unittest discover tests          # unit tests for the deterministic layers
```

Add a competitor by adding an entry to [registry.toml](registry.toml) and a claim file in [claims/](claims/).

## What's in the repo

| Path | What it is |
|---|---|
| `registry.toml` | Sites, crawl scope, page-type rules and watched URLs |
| `scope/<site>.md` | The reviewed list of URLs each scan reads, generated by `plan` |
| `tripwires.toml` | Patterns from the battle cards' "breaks if" lines |
| `claims/*.toml` | Claim stores, one per company, including BizAway's own claims |
| `matrix.md` | The competitive matrix, generated from the claim stores |
| `battlecards/` | Battle cards, maintained by a person and flag-only |
| `state/<site>/` | The normalised text and hash of every page read. This is what the next run diffs against |
| `runs/<id>/` | Each run's scan results, packet, findings and edits |
| `reports/` | The published reports |

## Differences from the original write-up

- The output goes to Markdown in this repo instead of Google Docs and Confluence.
- Claim stores are TOML instead of YAML, because Python's standard library can read TOML. That keeps the no-dependencies rule.
- Six classifications were added to the article's five, and one action (`raise-claim-conflict`), for when BizAway's own pages disagree with each other. See [rubric.md](rubric.md).
- On a baseline run there's nothing to diff yet, so the analysis step checks every seeded claim against the crawl instead.

## Limits

- It only reads public web pages: no gated content, app screens, sales decks or review sites. A claim it can't see is reported as not found, with the date.
- It reads what's in the HTML. Text that only appears after JavaScript runs is missed. All three sites currently render their content on the server.
- Seed claims and battle cards come from public sources only. They haven't yet been tested against calls or win/loss data.
