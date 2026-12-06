# Analysis rubric

The analysis step (Claude) doesn't write free-form prose. Every finding is one structured record, and every rated field comes from a closed list below. `python -m watch validate` rejects anything outside these lists. The wording of a note can vary from run to run. Which items surface, and how they're rated, shouldn't.

## Finding record

| Field | Values |
|---|---|
| `type` | `claim_check` (baseline and every run), `tripwire`, `change` |
| `verdict` (claim checks) | `confirmed` · `partly-confirmed` · `contradicted` · `not-found` · `out-of-scope` (source isn't on a crawled site) |
| `classification` (tripwires and changes) | one of the 11 below |
| `impact` | `HIGH` · `MEDIUM` · `LOW` |
| `action` | one of the 6 below |
| `invalidates` | IDs of claims or battle-card lines that are now stale. Can be empty |
| `evidence_url`, `evidence_quote` | the quote must appear verbatim in the crawled text of that URL. The validator checks this |
| `note` | 1–3 sentences: what changed or what was found, and why it matters to sales. The first sentence is used in the summary |
| `recommendation` | optional. For battle-card flags, the suggested fix. A person makes the edit |

## Classifications (closed list of 11)

The first five come from the [original write-up](https://smorrisrosenstein.com/competitor-watch-article). The other six were added for this build.

| Classification | Use when |
|---|---|
| `product-launch` | A new named product or module |
| `capability-added` | An existing product gains a capability we compare on |
| `messaging-shift` | The headline, positioning or main claim changes |
| `proof-added` | New proof: a customer story, metric, award or review score |
| `compliance-posture-change` | A certification, security or sustainability claim is added or dropped |
| `pricing-change` | Price points, model or tiers change, or pricing is published or removed |
| `market-entry` | A new country, locale or language, or a segment page for one of BizAway's markets |
| `partnership-integration` | A new partner, integration or marketplace listing |
| `support-model-change` | Support hours, channels, human/AI split, tiers or published metrics change |
| `capability-removed` | A product, capability or claim disappears |
| `competitive-targeting` | The competitor names BizAway (or its brands or acquisitions), or publishes a comparison aimed at us |

## Impact

| Impact | Definition |
|---|---|
| **HIGH** | Closes a gap we currently exploit, invalidates a sales counter-message or battle-card line, or targets BizAway by name. For BizAway's own claims: our public pages contradict each other on a claim sales uses. |
| **MEDIUM** | Changes a matrix cell but doesn't break a counter-message. New proof or activity in BizAway's markets (Italy, Spain, Benelux) or segments. |
| **LOW** | Consistent with what we already have. Context only. |

## Actions (closed list)

| Action | Meaning |
|---|---|
| `update-matrix` | Draft an edit to the claim store (applied only after approval) |
| `update-battlecard` | Flag the battle-card line. A person edits the card |
| `brief-sales` | Tell sales now. Drafted guidance goes through review first |
| `request-research` | The crawl can't settle it (a gated page, pricing behind a form, or a third-party source) |
| `no-action` | Recorded for completeness |
| `raise-claim-conflict` | BizAway's own pages disagree with each other. Send to the page owner (added for this build) |

## Claim-check rules

- `confirmed`: the claim's evidence appears on the crawled source page, or on another page of the same site, with the same meaning.
- `partly-confirmed`: part of the claim holds and part isn't found or has changed. Say which part in the note.
- `contradicted`: the crawl shows something incompatible with the claim, such as a different number or a dropped tier.
- `not-found`: no evidence in the pages read. The report always words this as "not found in N pages read on DATE", never as "they don't have X".
- `out-of-scope`: the claim's source is a third party (press, rankings). The crawl can't confirm it either way.
