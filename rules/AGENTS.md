Applies only when working inside a genealogy workspace containing `sources/` or `01_catalog/`.

# Genealogy Workforce Rules

1. **Strict Source Immutability:** `sources/` is strictly read-only. Never modify, rename, move, or delete any file in `sources/`. Store agent-discovered records exclusively under `research_sources/RES-YYYY-NNNN/` via `cli/gw.py add-research-source`.
2. **Human Input Protection:** Never overwrite `human_input/goals.md`, `human_input/testimony.md`, or existing entries in `human_input/decisions.jsonl`. Respect `human_locked: true` on all claims, contradictions, and merges.
3. **Dual-Source Contradiction Law:** Every contradiction in `04_audit/contradictions/` must cite at least two genuinely conflicting source assertions inside `sources/` or `research_sources/`. Never promote an early pipeline guess, folder title, or misread visual layout as a contradiction.
4. **Visual Verification Mandate:** Never assert a date/name swap or tree contradiction from raw text extracted out of a visual pedigree PDF, PowerPoint slide, or multi-column table without visually inspecting a rendered thumbnail via `cli/gw.py thumb` (`<= 90 KB`). Never call `read_file` directly on multi-MB images or multi-page scanned PDFs.
5. **Anti-Inflation & Zero Shard-Blindness:** Exact SHA-256 duplicates, format re-exports, and trees copying the same unsourced tree count strictly as 1 independent source. Always search the whole `01_catalog/manifest.json` and `02_extractions/` cache before marking any record missing or scoring a direct-line claim `< 65`.
6. **Zero Internal Jargon:** Scrub internal pipeline tokens (`f####`, `packet_`, `analyst-`, `shard`, `backbone summary`, raw thumbnail codes) from all user-facing reports, Family Story pages, and narratives.
7. **Deterministic Gate Before Publish:** Never publish `06_published/` outputs unless `cli/gw.py verify` exits `0` and the `gw-blind-critic` subagent scores `>= 9.0 / 10.0` with `0 Blockers`.
