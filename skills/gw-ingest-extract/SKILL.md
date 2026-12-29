---
name: gw-ingest-extract
description: >-
  Phase 1-2 runbook: initialize workspace, run zero-loss deterministic ingestion over
  sources/ and research_sources/, and populate the eager 100% SHA-256 extraction cache.
---

# Phase 1-2: Zero-Loss Ingestion & Eager 100% Extraction

CLI path: `GW=~/.gemini/config/plugins/genealogy-workforce/cli/gw.py`

## Steps

1. **Initialize non-destructive workspace:**
   ```bash
   python3 "$GW" init --workspace "<ws>"
   ```
   Confirm `sources/` is non-empty. Never modify files inside `sources/`.

2. **Run deterministic zero-loss ingestion (or post-sync reconciliation):**
   ```bash
   python3 "$GW" ingest --workspace "<ws>"
   ```
   *(After syncing a remote Google Drive folder where files may have moved, been renamed, added, modified, or deleted, you can preview first with `python3 "$GW" sync-sources --workspace "<ws>" --dry-run`, then run `python3 "$GW" sync-sources --workspace "<ws>" --rebuild`.)*
   - Permanent monotonic `fXXXX` IDs are tracked by SHA-256 in `01_catalog/source_registry.json`; moved/renamed files keep their IDs and cached extractions without re-OCR, and deleted files are tombstoned non-destructively.
   **Exit Gate:** Inspect `01_catalog/manifest.json` summary:
   - `other_binary == 0`
   - `0` `scanned_pdf` entries with `text_chars > 0`
   - Review any `pii_warning_files` noted in stdout.

3. **Run eager 100% SHA-256 media & text extraction:**
   ```bash
   python3 "$GW" media-extract --workspace "<ws>" --include-text --workers 4
   ```
   - When `gemini-api` is installed and authenticated (`gemini-api whoami`), audio files up to 2 GB / 8 hours are transcribed in parallel via two-stage `ffmpeg` (normalizing non-MP3/WAV formats like `.m4a` and splitting >14 min recordings into 14-min mono 16 kHz MP3 chunks) + `gemini-api transcribe` followed by `gemini-api analyze` to extract Evidence Explained metadata, atomic assertions, and FAN-club person lists.
   - When `GEMINI_API_KEY` is set, this extracts all uncached scans, visual trees, photo backs, and short audio in parallel into `02_extractions/by_hash/<sha12>.md`.
   - When `whisper` is on `PATH` (and `gemini-api` is unavailable), audio files are transcribed locally.
   - Any remaining visual/audio items are prepared with `<= 90 KB` thumbnails in `02_extractions/thumbs/` and queued in `01_catalog/media_subagent_queue.json` (`batches_of_3`).

4. **Drain subagent queue (if `pending_count > 0`) & enrich text stubs:**
   - Fan out `batches_of_3` from `01_catalog/media_subagent_queue.json` across parallel `gw-extractor` subagents (each inspects `<= 3` thumbnails per turn and writes `02_extractions/by_hash/<sha12>.md` per `references/schemas.md`).
   - Enrich plain-text stubs in `02_extractions/by_hash/` with *Evidence Explained* citations, Mills 3x2 tags, atomic assertions, and FAN-club person lists.

5. **Sync state DAG:**
   ```bash
   python3 "$GW" sync-state --workspace "<ws>"
   ```
   Verify `uncached_unique_hashes == 0` before entering Synthesis.
