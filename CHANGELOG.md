# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] - 2026-12-15

### Added
- **Content-Addressed Source Registry & Reconciliation Engine (`cli/source_registry.py`):** Maintains `01_catalog/source_registry.json` with permanent, monotonic `fXXXX` / `SRC-XXXX` IDs keyed by SHA-256 so file moves, renames, swaps, duplicates, edits, and deletions inside `sources/` never renumber IDs or trigger redundant OCR/extraction.
- **`gw sync-sources` CLI subcommand:** Post-sync reconciliation command (`--dry-run`, `--fast`, `--force-reextract`, `--rebuild`, `--json`) tailored for syncing remote folders (e.g., Google Drive) into `sources/`.
- **Non-destructive tombstoning & resurrection:** Deleted sources are recorded with `archive_status: "missing_from_sources"` and in-place modified sources with `archive_status: "source_modified_reverify"` + `superseded_by_sha256`, preserving cached extractions, quotes, and hash-keyed thumbnails. Restoring a previously deleted file automatically resurrects its original ID and clears tombstone flags.
- **Sync audit trail:** Appends structured reconciliation events to `01_catalog/sync_history.jsonl` and generates `01_catalog/last_sync_report.md`.
- **Source sync E2E tests (`tests/test_cli_e2e.py`):** Verifies simultaneous path swaps, partial duplicate deletion, DNA `sha256` backfilling, deletion tombstones, resurrection, in-place modification, `--dry-run`, and `--fast` stat-cache idempotency.

### Changed
- **Ingestion (`cli/ingest.py`):** Integrated natively with `source_registry.json`; added `--fast` (using `(size_bytes, mtime_ns, sha256)` stat caching) and `--dry-run`; skips Pass-2 re-extraction on unchanged or moved files; uses `hashlib.file_digest` when available; excludes `.localized` and temporary sync file suffixes (`.tmp`, `.part`, `.partial`, `.gdownload`, `.crdownload`).
- **Workspace-wide path propagation:** Swap-safe simultaneous path rewriting across `02_extractions/by_hash/`, `03_knowledge/ledger/claims.jsonl`, `03_knowledge/ledger/dna_matches.jsonl` (including automatic `sha256`/`source_id` backfill), `04_audit/contradictions/`, Markdown entity/audit/research docs, `01_catalog/media_subagent_queue.json`, `06_published/AUDIT_REPORT.md`, and `06_published/family_tree.ged`.
- **State graph (`cli/state_graph.py`):** Tracks `missing_source_hashes` and `cited_missing_hashes` in `01_catalog/state.json`, marks people affected by removed/tombstoned sources in `dirty_people`, and writes `state.json` atomically.
- **Verification (`cli/verify.py`):** Treats properly flagged tombstoned citations as warnings rather than false-positive broken-path errors, while enforcing unique manifest IDs and monotonic `next_id_num` registry invariants.
- **Story Site & Workbench (`cli/build_story_site.py`, `cli/workbench_server.py`):** Added hash-first source and thumbnail resolution (`source_by_hash`, `thumb_by_hash`), missing/modified source warning badges in citations and contradictions, and tombstone metrics in Archive Health.
- **Workflows, Skills & Docs:** Updated `workflows/incremental_update.py`, `gw-ingest-extract`, `gw-orchestrate`, `gw-synthesize-audit`, `README.md`, `references/schemas.md`, and `references/failure-modes-and-guards.md` to use `gw sync-sources`, document `source_registry.json`, and require `sha256` on `dna_matches.jsonl`.
- **Plugin version:** Bumped `plugin.json` from `1.0.0` to `1.1.0`.

## [1.0.0] - 2026-12-12

### Added
- Initial release of the Genealogy Workforce Antigravity plugin with zero-loss ingestion, media extraction, BCG GPS/Evidence Explained/DNA auditing, incremental synthesis workflows, static Family Story site generator, localhost Researcher Workbench, and GEDCOM export.
