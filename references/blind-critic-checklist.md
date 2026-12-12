# Independent Blind Critic Audit Protocol

Launch `gw-blind-critic` in a **fresh isolated subagent context** (`tools: [read_file, run_command]` only) with zero prior conversation history. Provide only:
1. `06_published/AUDIT_REPORT.md` (and `06_published/family_story/data.js` if built)
2. `01_catalog/manifest.json` and `03_knowledge/ledger/claims.jsonl`
3. `04_audit/contradictions/` and `human_input/decisions.jsonl`
4. Read access to raw `sources/`, `research_sources/`, and `cli/gw.py thumb`

---

## Mandatory Forensic Spot-Checks

1. **Dual-Source Contradiction & False-Alarm Audit (Top 10 Contradictions):**
   - Inspect at least 5 `CRITICAL` and 5 `HIGH` contradictions (or all available if fewer than 10 exist).
   - Verify BOTH sides exist as written assertions inside `sources/` or `research_sources/`.
   - **BLOCKER** if either side is a pipeline guess, folder-routing mistake, or unverified visual layout swap.
2. **Visual Chart / Scan Verification (Minimum 3 Files):**
   - Pick at least 3 claims or contradictions citing a visual pedigree PDF, PPTX diagram, newspaper clipping, or vital scan.
   - Render via `cli/gw.py thumb` and inspect via `read_file`. Confirm names, dates, ages, and column alignment verbatim.
3. **Zero Shard-Blindness & "Missing Record" Audit:**
   - Pick up to 5 claims scoring `< 65` stating a record is missing.
   - Search `01_catalog/manifest.json` and `02_extractions/by_hash/` globally. **BLOCKER** if the primary record is already sitting uninspected in `sources/`.
4. **GPS Arithmetic, Anti-Inflation & DNA Plausibility Spot-Check (Minimum 10 Claims):**
   - Recompute `Base - Indirect + Corroboration + Prov&Prec - Penalties` from scratch (or via `cli/gw.py score-check`).
   - Confirm no SHA-256 duplicates, format re-exports, or `quarantined` research sources were counted for corroboration.
   - Confirm any DNA evidence in `dna_matches.jsonl` obeys BCG Standards 51–57 (shared-cM plausibility & endogamy caveats).
5. **Research Source Provenance & `human_locked` Fidelity:**
   - Spot-check `research_sources/RES-*/provenance.yaml` items: confirm the downloaded artifact exists on disk, carries `origin: agent_research`, and has accurate `review_status`.
   - Confirm every decision in `human_input/decisions.jsonl` is honored and `human_locked: true` claims were not reverted.
6. **100% Accounting, Zero Jargon & PII Warnings:**
   - Confirm exact file-count reconciliation against `01_catalog/manifest.json`, `0` broken paths, `0` leaked internal pipeline tokens, and accurate PII warning reporting.

---

## 10-Point Scoring Rubric & Release Gate

| Dimension | Weight | Criteria for Full Marks |
|---|---:|---|
| 1. Factual & Visual Accuracy | 2.0 | 100% of spot-checked quotes, dates, ages, and rendered visual scans match raw sources verbatim. |
| 2. Contradiction Integrity (Zero False Alarms) | 2.0 | 100% of contradictions reflect genuine conflicts inside `sources/`/`research_sources/`. |
| 3. Whole-Archive Synthesis (Zero Shard-Blindness) | 1.5 | Zero claims falsely calling an archived file missing; same-person claims cleanly reconciled or queued in Merge Queue. |
| 4. GPS, Anti-Inflation & DNA Rigor | 1.5 | Exact discrete math, accurate tiers, strict duplicate/quarantine exclusion, BCG DNA compliance. |
| 5. Scope, Provenance & Lock Integrity | 1.0 | 100% file accounting; `research_sources/` traceable; `human_locked` decisions honored; PII flagged. |
| 6. Actionability of Triaged Roadmap | 1.0 | Tier 1–3 cards name specific courthouses, vital offices, film numbers, or targeted DNA tests, aligned with `search_log.jsonl`. |
| 7. Readability, Structure & Zero Jargon | 1.0 | Clean structure, desk-ready prose, exact paths, zero internal pipeline tokens. |
| **TOTAL** | **10.0** | **PASS requires `>= 9.0 / 10.0` AND `0 Blockers`.** |
