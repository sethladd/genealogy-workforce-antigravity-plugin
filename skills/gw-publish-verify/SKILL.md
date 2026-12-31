---
name: gw-publish-verify
description: >-
  Phase 5-6 runbook: run mechanical verification gate, launch independent blind critic,
  author AUDIT_REPORT.md, build static Family Story site, build Workbench, and export GEDCOM 7.0.
---

# Phase 5-6: Verification Gate, Blind Critic & Publishing

CLI path: `GW=~/.gemini/config/plugins/genealogy-workforce/cli/gw.py`

## Steps

1. **Sync state & draft `06_published/AUDIT_REPORT.md`:**
   - Run `python3 "$GW" sync-state --workspace "<ws>"`.
   - Draft `06_published/AUDIT_REPORT.md` strictly from `03_knowledge/`, `04_audit/`, and `01_catalog/manifest.json` with:
     - Executive Scorecard & 100% File-Accounting reconciliation (`total_real_files`)
     - Verified Pedigree Skeleton & GPS/DNA Methodology summary
     - Triaged Research Roadmap (Tiers 1-4)
     - Master Contradictions Register (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`)
     - Claim Strength Ledger & Verification Appendix
   - Enforce **Zero Internal Jargon** (no `f####`, `packet_`, `analyst-`, `shard`, or raw thumbnail codes).

2. **Mechanical Zero-Tolerance Gate:**
   ```bash
   python3 "$GW" verify --workspace "<ws>"
   ```
   Fix all reported errors in canonical SSoT (`claims.jsonl`, `contradictions/`, etc.) before proceeding. Surface any `PII WARNINGS` clearly to the user.

3. **Independent Blind Critic Gate:**
   - Invoke `gw-blind-critic` in a fresh subagent context with `references/blind-critic-checklist.md`.
   - **Release Gate:** Must achieve `>= 9.0 / 10.0` with `0 Blockers`. Record every review result in `04_audit/blind_critic_reviews.jsonl` so the Workflow Workbench tracks pass/fail status:
     ```bash
     python3 "$GW" log-critic --workspace "<ws>" --score <score> --blockers <n> --majors <n> --minors <n> --summary "<one-line summary>"
     ```
   - If any `BLOCKER` or `MAJOR` flaw is reported, fix the root cause in SSoT, re-run `gw verify`, re-run `gw-blind-critic`, and log the passing review.

4. **Generate Derived Outputs (Pure SSoT Projections):**
   ```bash
   python3 "$GW" build-story --workspace "<ws>"
   python3 "$GW" workbench --workspace "<ws>" --build-only
   python3 "$GW" export-gedcom --workspace "<ws>"
   ```
   Optionally start the live localhost Researcher Workbench (`gw workbench --workspace "<ws>" --port 8765`) so the user can review contradictions, accept/quarantine research finds, and process the Merge Queue.
