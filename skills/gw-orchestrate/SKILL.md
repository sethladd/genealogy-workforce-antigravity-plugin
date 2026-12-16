---
name: gw-orchestrate
description: >-
  Master coordinator for the Genealogy Workforce plugin. Use whenever the user asks to
  audit a raw genealogy archive, build a verified family history, run a targeted or bounded
  research sprint, or launch the Researcher Workbench and Family Story site.
---

# Genealogy Workforce Orchestrator

Coordinate the end-to-end, source-immutable genealogy pipeline using deterministic CLI tools (`~/.gemini/config/plugins/genealogy-workforce/cli/gw.py`) and specialized subagents (`gw-extractor`, `gw-synthesizer`, `gw-researcher`, `gw-blind-critic`).

## Entry Points

1. **First-Run Full Audit (Raw `sources/` -> Verified History & Apps):**
   - Activate [`gw-ingest-extract`](../gw-ingest-extract/SKILL.md) -> `gw init`, `gw ingest`, `gw media-extract` (eager 100% SHA-256 cached extraction).
   - Activate [`gw-synthesize-audit`](../gw-synthesize-audit/SKILL.md) -> Global Entity Resolution, Merge Queue, BCG DNA correlation, GPS scoring, Dual-Source Contradictions, Proof Arguments, `gw sync-state`.
   - Activate [`gw-publish-verify`](../gw-publish-verify/SKILL.md) -> `gw verify` (0 errors) -> `gw-blind-critic` (`>= 9.0/10` & `0 Blockers`) -> `gw build-story`, `gw workbench --build-only`, `AUDIT_REPORT.md`, `gw export-gedcom`.
   - For large archives (>100 files), run [`workflows/full_audit.py`](../../workflows/full_audit.py) via `run_workflow`.

2. **Active Research Sprint (Single Ticket or Bounded Tier 1-2 Batch):**
   - Activate [`gw-research-sprint`](../gw-research-sprint/SKILL.md) (or [`workflows/research_sprint.py`](../../workflows/research_sprint.py)).
   - Captures discoveries strictly into `research_sources/RES-YYYY-NNNN/`, re-ingests, runs dirty-set incremental re-synthesis (`workflows/incremental_update.py`), re-verifies, and updates `06_published/` with `agent_research / unreviewed` badges.

3. **Human Review / Remote Source Sync / Incremental Update (Moved, Added, Modified, or Deleted Files & Workbench Decisions):**
   - Run `python3 ~/.gemini/config/plugins/genealogy-workforce/cli/gw.py sync-sources --workspace <ws> --dry-run` (optional preview) -> `sync-sources --workspace <ws>` -> `media-extract` -> `sync-state` -> incremental re-synthesis for `dirty_people` in `01_catalog/state.json` -> `gw verify` -> rebuild `06_published/` (or run `workflows/incremental_update.py`).

4. **Launch Interactive Researcher Workbench:**
   - Run `python3 ~/.gemini/config/plugins/genealogy-workforce/cli/gw.py workbench --workspace <ws> --port 8765` as a daemon (`IsDaemon: true`) and give the user the `http://127.0.0.1:8765` URL plus the static `06_published/family_story/index.html` path.

## Non-Negotiable Gates
- Never modify `sources/` or overwrite `human_input/`.
- Never proceed past `gw ingest` if `other_binary > 0` without resolving unhandled formats.
- Never publish `06_published/` if `gw verify` fails or `gw-blind-critic` finds any `BLOCKER`.
