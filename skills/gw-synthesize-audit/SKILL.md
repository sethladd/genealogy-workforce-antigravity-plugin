---
name: gw-synthesize-audit
description: >-
  Phase 3-4 runbook: global entity resolution, Merge Queue, BCG DNA correlation,
  GPS 0-100 scoring, Dual-Source contradiction adjudication, and Proof Arguments.
---

# Phase 3-4: Global Synthesis, DNA Correlation & GPS Audit

Read `~/.gemini/config/plugins/genealogy-workforce/references/gps-and-dna-rubric.md`, `references/schemas.md`, and `references/failure-modes-and-guards.md` before starting.

## Steps

1. **Global Entity Resolution & Merge Queue (`gw-synthesizer`):**
   - Scan all `02_extractions/by_hash/*.md`, `human_input/testimony.md`, and `human_input/goals.md` **globally** (zero shard-blindness).
   - Respect all prior `resolve_merge` decisions in `human_input/decisions.jsonl`.
   - Auto-merge only high-confidence multi-signal matches into `03_knowledge/people/<P-id>.md`, `families/<F-id>.md`, and `places/<PL-id>.md`.
   - Emit borderline pairs as `possible_same_as` edges in `03_knowledge/ledger/links.jsonl` so they surface in the Workbench Merge Queue.

2. **BCG DNA Evidence Track (Standards 51-57):**
   - Parse DNA match tables/notes into `03_knowledge/ledger/dna_matches.jsonl` (always record `sha256` and `source_id` alongside `source_path` so file moves stay linked).
   - Validate every shared-cM claim with:
     ```bash
     python3 ~/.gemini/config/plugins/genealogy-workforce/cli/gw.py score-check --dna-cm <cM> --dna-rel <rel> [--triangulated] [--endogamy]
     ```
   - Propose concrete targeted DNA tests (e.g., Leeds clusters, Big Y-700, oldest-generation cousin tests) for Tier 1-3 brick walls.

3. **GPS Scoring & Anti-Inflation Audit:**
   - Write all atomic person/event/relationship claims into `03_knowledge/ledger/claims.jsonl` (never overwrite `human_locked: true` records).
   - Enforce `01_catalog/dedup_groups.json` so exact duplicates and derived copies count strictly as `1` source.
   - Validate math:
     ```bash
     python3 ~/.gemini/config/plugins/genealogy-workforce/cli/gw.py score-check --workspace "<ws>"
     ```

4. **Dual-Source Contradiction Adjudication & Proof Arguments:**
   - For every conflict backed by `>= 2` real assertions in `sources/` or `research_sources/`, write `04_audit/contradictions/X-###_<slug>.md`.
   - Visually verify any contradiction citing a pedigree PDF, PPTX slide, or scan via `gw.py thumb`.
   - Draft BCG Proof Arguments in `04_audit/proof_arguments/PA-###_<slug>.md` **before** citing their `PA-###` IDs in person pages, contradictions, or `claims.jsonl`.
   - Populate `04_audit/research_queue.json` (Tiers 1-4), run `gw.py sync-state --workspace "<ws>"` (syncs `gps_summary`, person claim tables, and `_index.md` dashboards including `proof_arguments/_index.md`), and run `gw.py verify --workspace "<ws>"` to catch any missing or dangling cross-references before exiting Phase 3-4.
