---
name: competitor-watch
description: Run the competitor watch: crawl and diff the registered competitor sites, gate changes by materiality, write structured findings, draft matrix edits for approval, and render the report. Use when asked to run the competitor watch or check what competitors changed.
---

# competitor-watch

Follow [competitor-watch/PROCEDURE.md](../../../competitor-watch/PROCEDURE.md) step by step. It is the versioned procedure. Don't improvise steps, and don't skip the approval step.

Ground rules:
- Detection is deterministic Python. You only interpret. Don't re-read whole sites, and don't decide what changed yourself: the packet decides.
- Use only the closed lists in [rubric.md](../../../competitor-watch/rubric.md). Quotes must be copied exactly from the crawled text.
- A site that wasn't seen is reported as not seen, never as unchanged. Absence is always dated and counted.
- Never edit `battlecards/` or `matrix.md` directly.
- Run Python from `competitor-watch/` (`python -m watch ...`).
