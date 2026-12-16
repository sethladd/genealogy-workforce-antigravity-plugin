# Genealogy Workforce (`genealogy-workforce`)

A general-purpose, shareable Antigravity plugin implementing a multi-agent genealogy workforce optimized for turning raw, messy family archives (`sources/`) into an audited, verifiable, browsable family history and an interactive contradiction/research workbench—without ever altering original source material.

## Standards Implemented
- **BCG Genealogical Proof Standard (GPS):** All 5 elements mapped from exhaustive whole-archive search through written Proof Statements, Proof Summaries, and Proof Arguments.
- **Elizabeth Shown Mills' *Evidence Explained*:** Layered citations and the 3×2 Evidence Analysis Process Map (`Original/Derivative/Authored` × `Primary/Secondary/Indeterminate` × `Direct/Indirect/Negative`).
- **BCG DNA Standards (Standards 51–57):** First-class genetic genealogy correlation (`dna_matches.jsonl`), Shared cM Project plausibility checking, triangulation groups, Y-DNA/mtDNA haplogroup evidence, and endogamy caveats.
- **GEDCOM 7.0 Export:** Standards-compliant `family_tree.ged` with `SOUR`, `PAGE`, `DATA/TEXT`, and `QUAY` mappings.

## Workspace Folder Contract
Place your raw original files under `sources/` (strictly read-only) and run the workforce:

```text
<family-workspace>/
├── sources/                 # READ-ONLY: your original archive
├── research_sources/        # APPEND-ONLY: artifacts captured by Research Agents (RES-YYYY-NNNN/)
├── human_input/             # NEVER OVERWRITTEN: goals.md, testimony.md, decisions.jsonl
├── 01_catalog/              # Deterministic manifest.json, source_registry.json, dedup_groups.json, state.json, raw_text/
├── 02_extractions/          # Content-addressed SHA-256 cache (by_hash/<sha12>.md) & <=90KB thumbs/
├── 03_knowledge/            # Living entity wiki (people/, families/, places/) + canonical ledger/*.jsonl
├── 04_audit/                # Contradictions (X-###.md), weak claims, merge queue, proof_arguments/
├── 05_research_log/         # Anti-duplication search_log.jsonl & human_packets/
└── 06_published/            # Pure derived views: family_story/, workbench/, AUDIT_REPORT.md, family_tree.ged
```

## Deterministic CLI (`cli/gw.py`)
Zero external Python dependencies beyond Pillow (`PIL`) + Poppler (`pdftotext`, `pdffonts`, `pdfimages`, `pdftoppm`). Optional accelerators: `GEMINI_API_KEY` (fast parallel multimodal extraction via Gemini REST API) and `whisper` (local bulk audio transcription).

- `python3 cli/gw.py init --workspace <dir>` — Initialize non-destructive workspace directories and starter `human_input/` files.
- `python3 cli/gw.py ingest --workspace <dir>` — Zero-loss content-addressed ingestion of `sources/` + `research_sources/`, permanent monotonic IDs via `source_registry.json`, SHA-256 dedup, magic-byte checks, GEDCOM parsing, and PII scanning (supports `--fast` and `--dry-run`).
- `python3 cli/gw.py sync-sources --workspace <dir> [--dry-run] [--fast] [--rebuild]` — Post-sync reconciliation after syncing a remote folder (e.g. Google Drive) into `sources/`: tracks moved/renamed files without re-OCR, handles path swaps safely, catalogs new files, tombstones deleted/modified files non-destructively, resurrects restored files with original IDs, and propagates path updates across all ledgers and published outputs.
- `python3 cli/gw.py media-extract --workspace <dir>` — Resumable eager 100% media/scan/audio extraction keyed by SHA-256 (uses `GEMINI_API_KEY` when present, local `whisper`, or generates `<=90 KB` thumbnails + subagent queue).
- `python3 cli/gw.py thumb <src> <dst.jpg> [page]` — Payload-safe grayscale JPEG thumbnailer with EXIF auto-rotation and `--quadrant` / `--crop`.
- `python3 cli/gw.py sync-state --workspace <dir>` — Compute dirty hashes/entities and replay `human_input/decisions.jsonl` deterministically, regenerating Markdown index dashboards.
- `python3 cli/gw.py score-check --workspace <dir>` — Validate/recompute GPS 0–100 math, Anti-Inflation counts, and BCG DNA match plausibility.
- `python3 cli/gw.py verify --workspace <dir>` — Zero-tolerance mechanical verification gate + PII warning report.
- `python3 cli/gw.py build-story --workspace <dir>` — Generate pure static read-only **Family Story & Tree** site in `06_published/family_story/`.
- `python3 cli/gw.py workbench --workspace <dir> [--port 8765]` — Build and serve the localhost **Researcher Workbench** (writes adjudications, research reviews, and merges to `human_input/decisions.jsonl`).
- `python3 cli/gw.py export-gedcom --workspace <dir>` — Export `06_published/family_tree.ged` (GEDCOM 7.0).
- `python3 cli/gw.py log-search ...` / `add-research-source ...` / `decision ...` — Anti-duplication search log, quarantined artifact capture, and CLI decision recording.
