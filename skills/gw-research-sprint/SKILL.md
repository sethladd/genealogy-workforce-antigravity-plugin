---
name: gw-research-sprint
description: >-
  Bounded closed-loop archival research sprint to resolve contradictions, weak claims,
  and brick walls without duplicating searches or altering original sources/.
---

# Closed-Loop Bounded Research Sprint

CLI path: `GW=~/.gemini/config/plugins/genealogy-workforce/cli/gw.py`

## Modes
- **Single-Ticket Mode:** Investigate one specific `X-###` contradiction or `C-###` weak claim requested by the user or queued in `04_audit/research_requests.jsonl`.
- **Bounded Batch Mode:** Select up to `max_tickets` (default `5`) highest-leverage open Tier 1 / Tier 2 tickets from `04_audit/research_queue.json`, capped at `max_rounds = 3` search rounds per ticket.

## Execution Protocol per Ticket (`gw-researcher`)

1. **Internal-First Check:** Search `01_catalog/manifest.json` and `02_extractions/by_hash/` globally to confirm the needed record is not already archived locally.
2. **Jurisdiction & FAN-Club Plan:** Determine historical county/parish boundaries, vital registration start dates, target record types, and FAN-club associates from `03_knowledge/families/`.
3. **Anti-Duplication Check (Mandatory Before Every Query):**
   ```bash
   python3 "$GW" log-search --workspace "<ws>" --check --person-id "<P-id>" --repository "<repo>" --query "<query>"
   ```
   If `already_searched: true` and no new clue invalidates the old query, skip it and pick a different repository or clue angle.
4. **Best-Fit Search Execution (Max 3 Rounds):**
   - **Pick the best site/service for the job, and if that one doesn't work, try the next best.** Choose the highest-yield repository for the specific record and jurisdiction across both **free high-value online archives** ([`references/free-online-archives.md`](../../references/free-online-archives.md) — e.g., NYC DORIS, NYS Historic Newspapers, FultonHistory, Reclaim the Records, NY State Military Museum, Michiganology, Chronicling America, HathiTrust, Archive.org, GRO UK, FreeBMD/FreeREG/FreeCEN, Library and Archives Canada, BAnQ Numérique, IrishGenealogy.ie, JRI-Poland, JewishGen, Szukaj w Archiwach, Poznań Project, Landesarchiv Baden-Württemberg, Matricula Online) and **user-authenticated/paid repositories** (FamilySearch, Ancestry, Newspapers.com, Fold3, Findmypast, ScotlandsPeople, PRDH-IGD).
   - **Direct Access via `search_web` or `browser` (`Model: "flash"`):** Use `search_web` for Google-indexed open sites, and invoke the `browser` subagent for internal-search free archives (where Google `site:` queries miss records) as well as user-authenticated/paid repositories. Pause cleanly for user login/CAPTCHA/payment if prompted, or move to the next-best repository if blocked.
   - **Human Action Packet (Fallback):** If online repositories are exhausted or blocked by paywalls without user access, paid certificate orders, sealed records, physical county courthouses, or DNA testing/exports, stop the ticket and write a self-contained request packet in `05_research_log/human_packets/<ticket_id>.md`.
5. **Log Every Search & Capture Found Artifacts:**
   - Log `NIL` / `PAYWALL` / `AUTH_NEEDED` attempts via `gw.py log-search`.
   - Capture every discovered record via `gw.py add-research-source` into `research_sources/RES-YYYY-NNNN/` (never write into `sources/` or edit `03_knowledge/` directly).
6. **Incremental Re-Ingest, Re-Audit & Publish:**
   - Run `gw.py ingest` -> `gw.py media-extract` -> `gw.py sync-state`.
   - Re-run `gw-synthesizer` only on `dirty_people` listed in `01_catalog/state.json`, keeping new evidence tagged `origin: agent_research` and `review_status: unreviewed`.
   - Run `gw.py verify`, spot-check with `gw-blind-critic`, and rebuild `06_published/`.

## Family Review Email Format (Contradiction Resolution Updates)

When emailing a family stakeholder (e.g., Steve Ladd at `steve@stephenladd.com`) to review a resolved contradiction before locking it in `human_input/decisions.jsonl`, follow this exact structure, tone, and Markdown formatting (sent via `gmail mutate send-with-attachment --md --body-file <scratch_file> --file <clean_named_attachment>`):

- **Zero Internal Jargon:** Never include pipeline IDs (`X-###`, `P-####`, `RES-YYYY-NNNN`, `TQ-###`, `C-####`, `SRC-####`) in the email. Use plain names, dates, places, and source titles.
- **Verify Exact Relationship from the Family Graph (Mandatory):** Before stating an ancestor's relationship to the user or recipient, trace the exact parent-child chain hop-by-hop through `03_knowledge/families/` or `03_knowledge/ledger/links.jsonl` (verifying both generation count and paternal/maternal side—for example, `Seth -> Dorothea -> Arthur Newgarden -> Dorothy Smith -> Anna Liberty` = Dorothea's paternal great-grandmother / Seth's 2nd great-grandmother). Never rely solely on relationship labels in biographical prose summaries.
- **Subject Pattern:** `Quick genealogy update: resolved <Person>'s <attribute> (<short conflict>)` (e.g., `Quick Ladd genealogy update: resolved Edgar Ladd's birth year (1871 vs. 1872)`).
- **Attachment Naming:** Copy the single most decisive primary record artifact into the scratch directory with a clean, human-readable filename (`<Place>_<Record_Type>_<Year>_<Person>.<ext>`, e.g., `Bay_County_MI_Birth_Register_1871_Edgar_Ladd.png` or `Brooklyn_NY_Death_Certificate_1914_Anna_Liberty_Smith.pdf`) before attaching.
- **Body Structure (Markdown rendered via `--md`):**
  1. **Greeting & 1-sentence intro:** `Hi <Name>,` followed by a brief, warm intro naming the ancestor and their exact relationship to the recipient.
  2. **`### The Contradiction`:** One lead-in sentence plus a bullet list of the competing assertions (`- **<Assertion>** — <source(s) and brief context>.`).
  3. **`### Recommended Conclusion`:** A single bolded sentence stating the proposed resolved claim clearly and completely.
  4. **`### Supporting Evidence`:** One lead-in sentence plus a bullet list of primary records:
     - Each primary record starts with `- **<Record Title>:** <concise verified details>`, with a nested sub-bullet (`  - [<Repository> Record](<url>)`) for external archive links (Find a Grave memorials may be linked inline in parentheses).
     - Optional italicized `*(Bonus find: ...)*` paragraph right below the list for noteworthy corroborating discoveries.
  5. **`### How "<Erroneous Claim>" Likely Crept In`:** Short explanation of the chronology or error mechanism behind the refuted source(s).
  6. **Closing & Call to Action:** Reference the attached primary document so the recipient can inspect it firsthand, explicitly ask whether they agree with locking in the updated claim or have feedback/notes to share, and sign warmly (`Love,  \nSeth`).
- **Confirmation Follow-Up:** Once the recipient confirms and the adjudication is locked via `gw.py`, send a short reply-thread confirmation summarizing: (1) the locked claim recorded in the decision log, (2) the newly archived primary records (noting original files remain untouched), and (3) the updated tree/report/site rebuild.
