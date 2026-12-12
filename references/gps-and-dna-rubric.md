# Genealogical Proof Standard, Evidence Explained & BCG DNA Rubric

Adapted from the Board for Certification of Genealogists' **Genealogical Proof Standard (GPS)** (including DNA Standards 51–57) and Elizabeth Shown Mills' ***Evidence Explained***.

---

## 1. BCG Genealogical Proof Standard (5 Elements)

| Element | Workforce Implementation |
|---|---|
| **1. Reasonably exhaustive research** | Whole-archive search across `01_catalog/manifest.json` & `02_extractions/` before marking any gap; Research Strategist jurisdictional checklists; mandatory `05_research_log/search_log.jsonl` (positive & negative `NIL` searches). |
| **2. Complete & accurate citations** | Structured *Evidence Explained* layered metadata (`citation`, `source_layer`, `info_layer`, `informant`, `creation_date`) plus immutable `canonical_source_id`, `rel_path`/`url`, `sha256`, and `locator`. |
| **3. Analysis & correlation of evidence** | Mills 3×2 **Evidence Analysis Process Map** (`Source`: Original / Derivative / Authored; `Information`: Primary / Secondary / Indeterminate; `Evidence`: Direct / Indirect / Negative) correlated across all independent sources and DNA matches. |
| **4. Resolution of conflicting evidence** | Dual-Source Contradiction Law (≥ 2 real assertions in `sources/` or `research_sources/`); forensic weighing by informant proximity, timing, and motive—never majority vote. |
| **5. Soundly written conclusion** | Tiered output: **Proof Statement** (uncontested primary), **Proof Summary** (corroborated multi-source), or **Proof Argument** (`04_audit/proof_arguments/PA-###.md` for indirect reasoning or resolved conflicts). |

---

## 2. Quantitative Evidence Strength Scoring (0–100 Scale)

```text
GPS Score = clamp(0..100) of:
  Base (5–50) - Indirect (0 or 5) + Corroboration (0–30) + Provenance & Precision (0–20) - Penalties
```

### A. Best Single-Source Quality (`Base`: Discrete Values Only)
Classify the **strongest supporting independent source** (excluding `quarantined` research sources):

| Base | Classification | Examples |
|---:|---|---|
| **50** | **Primary Information + Original Record + Direct Evidence** | Original civil birth/marriage/death certificate *for the event itself*; original census *for household/residence*; original ship manifest; military CMSR/pension; recorded deed/will/probate; original church register; passport/*Wanderbuch*; contemporaneous eyewitness letter. |
| **38** | **Primary Information + Derivative/Transcribed Record + Direct Evidence** (or **Contemporaneous Eyewitness News Report**) | Certified modern transcript of a vital register; database index/extract of an original primary record; contemporaneous local newspaper wedding/birth/death report published within days of the event. |
| **28** | **Secondary Information + Contemporaneous/Original Record** | Parents' names or DOB on a death certificate supplied by a child/spouse; obituary (for birth/earlier life); gravestone inscription; delayed birth cert; census ages/birthplaces decades later; first-hand dated family testimony (`human_input/testimony.md`) for personally witnessed recent facts. |
| **15** | **Secondary Information + Authored/Derivative Compilation** | Family history essay, Word/PowerPoint bio, cousin research email, newsletter, Ancestry/FamilySearch/FTM user tree, DAR/SAR application, county mug book, Find a Grave memorial text without gravestone photo. |
| **5** | **Unsourced Assertion / Oral Lore / Filename-Only** | Undated pedigree chart with zero citations, distant hearsay legend, or a filename label with no verified underlying document. |

- **Indirect Evidence Adjustment (`-5`):** Subtract **5 pts** if the assertion relies solely on indirect/inferential reasoning without a corroborating direct statement.

### B. Independent Corroboration Bonus (`0–30 pts`) & Strict Anti-Inflation Rule
Award points **only** for genuinely independent records (different creation events and different informants):
- **`+15`**: 2nd genuinely independent corroborating source
- **`+10`**: 3rd genuinely independent corroborating source (`+25` total)
- **`+5`**: 4th+ genuinely independent source OR plausible corroborating DNA match/triangulation (`+30` max)

**Anti-Inflation Rule (Non-Negotiable):**
- Exact SHA-256 duplicates, re-saved `.docx`/`.pdf`/`.pptx` drafts (`Essay.docx`, `Essay.pdf`), dual-resolution scans of the same paper, multi-copy Fold3/NARA pension downloads, and cousin trees copying the same unsourced online tree count strictly as **1 source**, NEVER as independent corroboration.
- **Never** count a conflicting or `quarantined` source as a corroborating source.

### C. Provenance & Precision Bonus (`0–20 pts`)
- **Provenance (`+10` full / `+5` partial / `+0` none):** `+10` when original scan or full repository/volume/page/informant citation is verifiable in `sources/` or `research_sources/`; `+5` when source is named but lacks full locator/informant details.
- **Precision (`+10` high / `+5` partial / `+0` low):** `+10` for exact day/month/year, specific locality, and internally consistent chronology; `+5` for year-and-state or approximate range only.

### D. Contradiction & Defect Penalties (Subtracted)
- **`-35`**: Major unresolved contradiction by an equal-or-higher-quality independent source (parentage, identity, maiden name, origin country/town, or vital date differing by `> 3` years), OR implausible DNA exclusion.
- **`-15`**: Minor unresolved discrepancy (1–3 year drift, spelling/middle-name variance, secondary obituary differing from primary record, or single mislabeled duplicate).
- **`-15`**: Chronological impossibility (marriage at age 9, child born before parent's birth, burial 2 months before death), proven informant error, or severe provenance red flag.

### E. Final Score Tiers (Strict Thresholds)

| Score | Tier | Research Posture |
|---:|---|---|
| **85–100** | `STRONG` | Proven by primary/contemporaneous corroborated evidence; no material conflict. |
| **65–84** | `MODERATE` | Probable; backed by good secondary or single primary record. Worth obtaining original civil/church copy. |
| **40–64** | `WEAK` | Tentative; rests on authored essays, derivative indexes, or uncorroborated secondary claims. Needs primary verification. |
| **15–39** | `DISPUTED / FRAGILE` | Actively contradicted by credible evidence OR unsupported lore with major gaps. Immediate priority on direct lines. |
| **0–14** | `UNSUBSTANTIATED / REFUTED` | Refuted by stronger primary/DNA evidence, chronologically impossible, or pure speculation. Quarantine or excise. |

---

## 3. BCG DNA Standards (Standards 51–57)

1. **Documentary Integration (Std 51):** Genetic evidence never stands alone without documentary context; correlate DNA matches with paper pedigrees and shared ancestral couples.
2. **Shared cM Plausibility (Std 52–53):** Validate every claimed genetic relationship against Shared cM Project empirical ranges (`cli/gps_math.py` checks `parent_child`, `full_sibling`, `grandparent_aunt_uncle_half_sib`, `1c`, `1c1r`, `2c`, `2c1r`, `3c`, `4c_plus`).
   - `plausible` + `triangulated`: eligible for the `+5` corroboration bonus (4th+ independent line) or to break ties in a Proof Argument.
   - `possible_outlier`: record caveat; do not award full corroboration bonus without segment/triangulation proof.
   - `implausible_refutes`: triggers `-35` penalty and opens/escalates a `CRITICAL` or `HIGH` contradiction when shared cM excludes the hypothesized close relationship (unless explained by adoption/NPE or half-relationship).
3. **Endogamy & Pedigree Collapse Guard (Std 54):** When `endogamy_caveat: true`, single small shared-cM totals (`< 90 cM`) or un-phased small segments (`< 15 cM`) do **not** establish a specific recent MRCA; require larger segments, multiple independent descendants, or Y-DNA/mtDNA confirmation.
4. **Lineal Markers (Y-DNA / mtDNA, Std 55–56):** Y-DNA STR/SNP terminal haplogroups confirm/refute direct paternal lines; mtDNA confirms/refutes direct maternal lines; always verify documentary continuity of surnames/adoption/NPE possibilities.
5. **Actionable DNA Test Planning (Std 57):** When documentary records fail (burned courthouses, pre-1850 gaps, disputed paternity), Tier 1–3 roadmaps should specify **exact target testers** (e.g., oldest living descendant of branch X, Leeds cluster candidates, Big Y-700 on a male-line cousin).

---

## 4. Contradiction Severity & Triage Tiers

### Contradiction Severity
- **`CRITICAL`**: Identity, parentage/filiation, maiden name, or lineage link on a direct ancestral line (or core spouse direct line).
- **`HIGH`**: Vital date conflicts `> 3` years, conflicting origins/birthplaces, conflicting spouses/children, biologically impossible timelines, or identity conflations.
- **`MEDIUM`**: 1–3 year date drift, consequential spelling/middle-name variants, military/residential timeline shifts, confirmed archive mislabelings/misfilings, or collateral conflicts.
- **`LOW`**: Minor clerical/typographical variants, 1–2 year census age rounding, or trivial anecdote differences.

### Research Roadmap Tiers
- **Tier 1 — Immediate Direct-Line Blockers:** Direct ancestors with `CRITICAL`/`HIGH` contradictions, unproven parent-child bridges (`score < 40`), or DNA-resolvable parentage forks. *(Never list `STRONG` or `human_locked` resolved items.)*
- **Tier 2 — High-Value Verification:** Direct-line ancestors scoring `WEAK`/`MODERATE` solvable via targeted vital certs, parish registers, probate, or census pulls.
- **Tier 3 — Spouse/Extended & FAN-Club Follow-Ups:** In-law/regional brick walls, FAN-club associates, and collateral DNA dossiers.
- **Tier 4 — Archive Housekeeping & Quick-Win Cleanup:** Confirmed mislabeled/misfiled files, corrupted PDFs, exact duplicate cleanup, and slide/essay typos.
