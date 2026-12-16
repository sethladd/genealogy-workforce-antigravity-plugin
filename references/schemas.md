# On-Disk Split-SSoT Schemas (`genealogy-workforce`)

All intermediate files live outside `sources/` so original materials remain 100% immutable.

---

## 1. Cached Extraction (`02_extractions/by_hash/<sha256_12>.md`)

Keyed by content `sha256[:12]`. Paid once per unique file hash regardless of how many duplicate copies exist.

```markdown
---
sha256: "a8f3c91d..."
canonical_source_id: "SRC-0042"          # or "RES-2026-0001"
source_path: "sources/path/to/file.pdf"  # or "research_sources/RES-2026-0001/artifact.pdf"
origin: "user_archive"                   # user_archive | agent_research | human_testimony
review_status: "approved"                # approved | unreviewed | accepted | quarantined
extractor_version: "1.0.0"
extraction_method: "pdftotext"           # pdftotext | gemini_api_vision | whisper | subagent_vision | gedcom | office
evidence_explained:
  citation: "Full Evidence Explained layered citation..."
  source_layer: "original"               # original | derivative | authored
  info_layer: "primary"                  # primary | secondary | primary_mixed | indeterminate
  informant: "Informant name & relationship (or unknown)"
  creation_date: "1923-04-14"
pii_warnings: []                         # e.g. ["possible_ssn"]
---

## Verbatim Transcription / Visual Reading
<Exact text or visual transcription>

## Atomic Assertions
- [death_date | primary | direct] "Died April 12, 1923" (locator: p. 1, box 16)
- [parentage | secondary | direct] "Father: John Doe, Mother: Jane Roe" (locator: p. 1, boxes 10-12)

## Mentioned Persons & FAN-Club Associates
- Person Name (role: subject / informant / witness / neighbor / officiant)
```

---

## 2. Research Source Provenance (`research_sources/RES-YYYY-NNNN/provenance.yaml`)

Written exclusively by `cli/gw.py add-research-source` when Research Agents capture external records:

```yaml
id: RES-2026-0001
target_ticket: X-014
captured_at: "2026-11-29T21:30:00Z"
artifact_filename: "artifact.pdf"
sha256: "9b12e4..."
origin: agent_research
review_status: unreviewed
url: "https://..."
repository: "FamilySearch / Chronicling America / State Archive"
evidence_explained:
  citation: "..."
  source_layer: original
  info_layer: primary
notes: "Downloaded original register image resolving birth year."
```

---

## 3. Canonical Knowledge Graph (`03_knowledge/`)

### Readable Markdown Pages
- `03_knowledge/people/<P-id>.md` — YAML frontmatter (`id`, `name`, `sex`, `birth_year`, `death_year`, `lineage_branch`, `direct_ancestor`, `gps_summary`) + biographical narrative with `[C-###]` citations, vital events table, family links, DNA matches, and open questions.
- `03_knowledge/families/<F-id>.md` — Spouses, children, marriage events, and FAN-club associates.
- `03_knowledge/places/<PL-id>.md` — Standardized historical jurisdiction, parent county/state/country, and boundary change notes.

### Canonical JSONL Ledgers (`03_knowledge/ledger/`)

#### `claims.jsonl` (one JSON object per line)
```json
{
  "id": "C-0001",
  "person_id": "P-0001",
  "subject": "John Doe (1868-1923)",
  "line": "Paternal Core",
  "relationship_to_subject": "Direct ancestor (2x great-grandfather)",
  "claim_type": "death",
  "assertion": "John Doe died 12 April 1923 in Oswego, New York.",
  "value": "1923-04-12",
  "evidence": [
    {
      "source_id": "SRC-0042",
      "sha256": "a8f3c91d...",
      "source_path": "sources/oswego/john_doe_death.pdf",
      "locator": "p. 1 (visual inspection)",
      "source_class": "Primary Original",
      "origin": "user_archive",
      "review_status": "approved",
      "archive_status": "present",
      "quote": "Date of Death: April 12, 1923"
    }
  ],
  "base_score": 50,
  "indirect_penalty": 0,
  "corroboration_bonus": 15,
  "provenance_bonus": 10,
  "precision_bonus": 10,
  "penalties": 0,
  "independent_source_count": 2,
  "score": 85,
  "tier": "STRONG",
  "score_breakdown": "Base 50 + Corrob 15 + Prov 10 + Prec 10 = 85",
  "weaknesses": "",
  "recommended_action": "",
  "human_locked": false
}
```

#### `links.jsonl`
```json
{
  "id": "L-0001",
  "from_id": "P-0001",
  "to_id": "P-0002",
  "rel_type": "parent_of",
  "confidence": "STRONG",
  "claim_ids": ["C-0003"],
  "notes": "",
  "human_locked": false
}
```
Allowed `rel_type`: `parent_of`, `spouse_of`, `sibling_of`, `witness_for`, `neighbor_of`, `associated_with`, `possible_same_as`, `dna_match`.

#### `dna_matches.jsonl`
```json
{
  "id": "DNA-0001",
  "tester_id": "P-0000",
  "match_name": "Cousin A (Kit #...)",
  "match_person_id": "P-0045",
  "shared_cm": 118.5,
  "segments": 6,
  "longest_segment_cm": 38.2,
  "predicted_relationship": "2c",
  "triangulated_group": "TG-Ladd-1830",
  "ydna_haplogroup": "",
  "mtdna_haplogroup": "",
  "endogamy_caveat": false,
  "plausibility": "plausible",
  "linked_claim_ids": ["C-0012"],
  "source_id": "SRC-0584",
  "sha256": "29956fcb000b...",
  "source_path": "sources/dna/leeds_clusters.csv"
}
```
Always record `sha256` on `dna_matches.jsonl`, `claims.jsonl`, and contradiction `sides[].sources[]` so `gw sync-sources` / `gw ingest` can track files cleanly across moves, renames, and deletions.

---

## 3b. Persistent Content-Addressed Source Registry (`01_catalog/source_registry.json`)

Maintained automatically by `cli/gw.py ingest` and `cli/gw.py sync-sources`:
- `next_id_num`: monotonic counter ensuring `fXXXX` / `SRC-XXXX` IDs are never renumbered or reused.
- `by_sha256`: maps every 64-char SHA-256 to its permanent `canonical_id`, `archive_status` (`present` | `deleted` | `superseded`), `live_paths`, `path_history`, `deleted_at`, `superseded_by_sha256`, and `last_entry_snapshot` (enabling zero-loss resurrection if a deleted file returns).
- `path_redirects`: chained old-path -> current-path redirect map.
- `stat_cache`: `(size_bytes, mtime_ns, sha256)` for `--fast` syncs.
- Append-only sync audit log at `01_catalog/sync_history.jsonl` and latest human summary at `01_catalog/last_sync_report.md`.
- Optional evidence flags written non-destructively when a cited file disappears or changes bytes in place: `archive_status: "missing_from_sources"` or `archive_status: "source_modified_reverify"` (+ `superseded_by_sha256`).

---

## 4. Human Input & Decisions (`human_input/`)

Never overwritten by agents.
- `human_input/goals.md` — Target proband, lines of interest, research priorities.
- `human_input/testimony.md` — Dated first-hand family statements (scored per GPS).
- `human_input/decisions.jsonl` — Append-only decision events written by the Workbench UI or `cli/gw.py decision`:
  - `adjudicate_contradiction`: `{"ts","action":"adjudicate_contradiction","target_id":"X-001","accepted_value":"...","rationale":"...","lock":true}`
  - `review_research_source`: `{"ts","action":"review_research_source","target_id":"RES-2026-0001","status":"accepted"|"quarantined","notes":"..."}`
  - `resolve_merge`: `{"ts","action":"resolve_merge","pair":["P-001","P-042"],"decision":"merge"|"distinct","canonical_id":"P-001","notes":"..."}`
  - `lock_claim`: `{"ts","action":"lock_claim","target_id":"C-0001","locked":true,"notes":"..."}`

---

## 5. Audit & Research Logs (`04_audit/` & `05_research_log/`)

- `04_audit/contradictions/X-###.md` — YAML frontmatter (`id`, `severity`, `line`, `subject`, `person_id`, `attribute`, `status`, `accepted_value`, `human_locked`, `sides` JSON/YAML) + side-by-side verbatim quotes, Mills forensic weighing, and decisive record needed.
- `04_audit/proof_arguments/PA-###.md` — Formal BCG Proof Argument linking resolved contradictions or indirect evidence chains.
- `04_audit/research_queue.json` — Prioritized Tier 1–4 tickets (`ticket_id`, `tier`, `person_id`, `subject`, `claim_or_contradiction_id`, `goal`, `recommended_repositories`, `status`).
- `05_research_log/search_log.jsonl` — Anti-duplication log:
  ```json
  {"ts":"2026-11-29T21:20:00Z","ticket_id":"X-014","person_id":"P-001","repository":"Chronicling America","query":"\"John Doe\" Oswego 1923","result":"NIL","new_clue_key":"","notes":"0 hits across NY 1923 issues"}
  ```
