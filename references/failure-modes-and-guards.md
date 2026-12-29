# Production Failure Modes & Mechanical Guards

Adapted from real production failures caught across 2,476 heterogeneous family archive files, plus closed-loop research and DNA safeguards. **Review before synthesis, research, or blind-critic sign-off.**

---

## 1. Pipeline Self-Contradiction Promoted to "Critical Contradiction"
- **Failure:** Early ingestion guesses a surname/spouse from a folder name or unrelated neighbor clipping; analysts later prove the real spouse and log the pipeline's own correction as a `CRITICAL` contradiction even though zero raw sources made the wrong claim.
- **Guard:** Ingestion emits zero speculative pedigree guesses. Enforce the **Dual-Source Contradiction Law**: every contradiction must cite `>= 2` conflicting assertions inside `sources/` or `research_sources/`. `verify.py` blocks `placeholder`, `backbone summary`, `misrouted`, and single-side contradictions.

## 2. Multi-Column PDF & PowerPoint Visual Layout-Order Swaps
- **Failure:** Raw `pdftotext` or XML shape order interleaves columns in a pedigree PDF or PowerPoint diagram, fabricating a husband/wife lifespan or parent/child swap.
- **Guard:** `ingest.py` sorts PPTX text shapes by `(y, x)` using 1D agglomerative row clustering and prints `[x=..., y=...]` coordinates. Never assert a swap or tree conflict from a visual pedigree PDF, PPTX, or multi-column table without visually inspecting a rendered thumbnail via `cli/gw.py thumb`.

## 3. Shard-Blindness ("Missing Record" False Alarms & Depressed Scores)
- **Failure:** Folder-partitioned analysts score a claim `< 65` claiming a vital record is missing while that exact certificate sits in another folder.
- **Guard:** Search the entire `01_catalog/manifest.json` and `02_extractions/by_hash/` globally before marking any gap or scoring `< 65`. Synthesis reconciles claims by normalized person/event globally across the archive.

## 4. Calling an Existing Primary Scan "Uninspected" in Tier 1
- **Failure:** Escalating "find marriage certificate" to Tier 1 while a scanned wedding announcement PDF already sits uninspected in `sources/`.
- **Guard:** Eager 100% media extraction processes all scans/images into `02_extractions/by_hash/` up front, and the Research Strategist runs an internal manifest check before dispatching any external search.

## 5. Context / Pipe Crashes (`write: broken pipe`) on Raw Visual Files
- **Failure:** Calling `read_file` directly on multi-MB images or multi-page PDFs stalls workers.
- **Guard:** Always render through `cli/gw.py thumb` (`<= 90 KB` grayscale JPEG, EXIF-transposed, `--quadrant` for double-page ledgers) and inspect at most 2–3 thumbnails per turn.

## 6. Silent Format & Encoding Traps
- **Failure:** Caesar-shifted font-offset PDFs (`Identity-H` + `uni=no`), image-only `.docx` scan wrappers, magic-byte mismatches (`.jpeg` containing `%PDF-`), truncated PDFs, Excel 1900-epoch century serial-date bugs (`1848` -> `1948`), OS lockfiles (`~$*.docx`), and UTF-16LE legacy `.ftmb`/`.ftw`/`.fbk` diaries dropped.
- **Guard:** All handled automatically by `cli/ingest.py`. Verify `other_binary == 0` at the Phase 1 exit gate.

## 7. Evidence Score Inflation via Duplicates & Multi-Copy Exports
- **Failure:** 91 copies of one Fold3 pension or 3 drafts (`.docx`, `.pdf`, `rev2.pdf`) of the same essay counted as independent corroboration.
- **Guard:** `ingest.py` computes `01_catalog/dedup_groups.json` (SHA-256) and aligns status across duplicate groups. `gps_math.py` enforces strict Anti-Inflation counting.

## 8. Filenames Lying About Document Contents
- **Failure:** `"Yellow Fever.png"` actually reports smallpox; `"John Baker death cert.jpg"` is William Baker's certificate; `"Battle of Block House mentioning X.pdf"` never mentions X.
- **Guard:** Filename-only assertions cap at `5/100`. Always inspect extracted text/visuals before citing; route confirmed mislabelings to Tier 4 Housekeeping.

## 9. Derived-View Drift
- **Failure:** Hand-editing a Markdown report or UI card leaves `claims.jsonl` and GEDCOM out of sync.
- **Guard:** Split-SSoT (`03_knowledge/ledger/claims.jsonl` + `04_audit/contradictions/`) is canonical. Every edit updates canonical files first, and `06_published/` outputs are rebuilt purely from SSoT.

## 10. Unreconciled Coverage Gaps & Leaked Pipeline Jargon
- **Failure:** Coverage tables omit uninspected media or leak internal IDs (`f0846`, `packet_`, `analyst-`, `shard`).
- **Guard:** File accounting must sum strictly to `manifest.json`'s `total_real_files`; `verify.py` fails on any leaked pipeline token.

## 11. Naive XML & Office Extraction Corruption (DOCX, PPTX, XLSX)
- **Failure:** `p.itertext()` leaks `w:delText`/`w:instrText`/`wp:posOffset` and duplicates nested textboxes; naive PPTX drops `<p:grpSp>` transforms, speaker notes, SmartArt, and comments; naive XLSX drops sheet names and sparse columns.
- **Guard:** Preserved cleanly in `cli/ingest.py` (strict `<w:t>` walker, affine PPTX transforms + 1D row clustering, pure-stdlib BIFF8 `.xls` + `.xlsx` `styles.xml` date decoding).

## 12. Hidden Embedded Scans Inside `.doc`, `.docx`, and `.zip`
- **Failure:** Legacy `.doc` hiding scans inside zlib-compressed OfficeArt EMF Blips (`0xF01A`), fragmented OLE2 streams, or unique `.docx` members inside `.zip` stubbed instead of extracted.
- **Guard:** `cli/ingest.py` defragments OLE2 streams, carves JPEG/PNG/PDF/EMF Blips, unpacks low-text `.docx` media, and recursively extracts unique non-duplicate ZIP members.

## 13. PDF Silent-Loss Traps
- **Failure:** Stop-word heuristics misclassify German/tabular PDFs; boilerplate Google Books/Fold3 wrappers masquerade as text; `pdfimages` times out on huge PDFs; bidi controls mash words together.
- **Guard:** `pdffonts` `Identity-H/uni=no` check, boilerplate reclassification to `scanned_pdf`, page-windowed `pdfimages`, and space-preserving bidi normalization in `cli/ingest.py`.

## 14. Legacy Genealogy Binaries & Unhandled Formats
- **Failure:** `.ftmb`/`.fbk`/`.ftw` UTF-16LE notes, `.xls`, `.epub`, `.odt`, `.ged`, and browser copy-suffixed files (`.docx(1)`) dropped to `other_binary`.
- **Guard:** All natively extracted in `cli/ingest.py` (including `.ged` GEDCOM parser).

## 15. Image Triage Bias & Thumbnail Rendering Failures
- **Failure:** Over-broad regexes misclassify `"Uncle Will"` as a legal will or `"Jean Baptiste"` as a baptism; thumbnails exceed 90 KB or render sideways/dark-on-black.
- **Guard:** Precedence-tiered image classifier in `cli/ingest.py` and strict `<= max_kb` + `ImageOps.exif_transpose` + white-canvas alpha compositing in `cli/thumbs.py`.

## 16. Hallucinated or Uncaptured Research Findings
- **Failure:** A Research Agent cites a search snippet or recalled URL without saving the underlying record, or edits `03_knowledge/` directly.
- **Guard:** Every external find must be saved via `cli/gw.py add-research-source` into `research_sources/RES-YYYY-NNNN/` with full artifact + `provenance.yaml`, marked `origin: agent_research` + `review_status: unreviewed`, and re-ingested cleanly.

## 17. DNA Over-Interpretation & Endogamy Conflation
- **Failure:** Treating a 35 cM match in an endogamous population as proof of a specific 2nd-cousin link, or ignoring an implausible 0 cM parent/child/1C exclusion.
- **Guard:** `cli/gps_math.py` enforces Shared cM Project bounds and endogamy caveats per BCG DNA Standards 51–57.

## 18. Overwriting Human Adjudications or Locks
- **Failure:** Re-running synthesis after adding new sources silently reverts a contradiction or merge the user already locked in the Workbench.
- **Guard:** `human_input/decisions.jsonl` is append-only and replayed deterministically by `cli/gw.py sync-state`; `verify.py` fails if any locked decision is missing or overridden.

## 19. Remote Source Sync Drift (Folder Renames, File Moves, In-Place Edits & Deletions)
- **Failure:** Syncing a remote Google Drive folder into `sources/` moves or renames files, deletes duplicates or source files, or modifies files in place. Naive sequential re-ingestion renumbers `fXXXX` IDs, breaks `raw_text/`/`docx_media/`, breaks paths in `claims.jsonl`/`dna_matches.jsonl`/`contradictions/`/`people/`/`AUDIT_REPORT.md`/`family_tree.ged`, drops thumbnails, or causes `verify.py` to fail on tombstoned sources.
- **Guard:** `cli/source_registry.py` (integrated into `gw ingest` and `gw sync-sources`) keys all file identity by SHA-256 in `01_catalog/source_registry.json`, preserves permanent monotonic `fXXXX` IDs, propagates path moves with swap-safe simultaneous replacement, tombstones deleted/superseded files non-destructively (preserving cached extractions, quotes, and hash-keyed thumbnails), and flags affected people in `01_catalog/state.json`.

## 20. Dangling Internal Cross-References & Stale Entity Views
- **Failure:** A synthesizer cites a planned ID (e.g., `PA-009` in `P-0110.md`) before creating the target file, leaves active foreign keys pointing at a merged/deleted person ID, breaks relative Markdown links, or updates `claims.jsonl` while leaving `gps_summary` and Vital Events tables stale on person pages.
- **Guard:** Always create target canonical records (`PA-###`, `X-###`, `C-####`, `P-####`, etc.) before referencing them in prose. `cli/state_graph.py` (`gw sync-state`) deterministically syncs `gps_summary` frontmatter and generated Vital Events claim tables on person pages and regenerates `04_audit/proof_arguments/_index.md`. `cli/verify.py` (`gw verify`) enforces a hard zero-tolerance gate on all structured foreign keys, dangling internal IDs (`PA-`, `X-`, `C-`, `P-`, `F-`, `PL-`, `TQ-`, `DNA-`, `RES-`, `SRC-`), broken relative Markdown links, missing `research_sources/` artifacts, and warns on ledger-to-page or published-output drift.
