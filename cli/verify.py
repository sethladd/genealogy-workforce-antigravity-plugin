#!/usr/bin/env python3
"""
Zero-Tolerance Mechanical Verification Gate & PII Scanner (`gw verify`).

Supports both:
- Split-SSoT Workspace mode (`--workspace <dir>`)
- Legacy master_audit.json + REPORT.md mode (`--workspace <dir> --master ... --report ...`)
"""
import argparse
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gps_math  # noqa: E402
import source_registry  # noqa: E402
import state_graph  # noqa: E402


def github_slug(heading: str) -> str:
    s = heading.strip().lower()
    s = re.sub(r"[`*_]", "", s)
    s = re.sub(r"[^a-z0-9\s-]", "", s)
    s = re.sub(r"\s", "-", s)
    return s


JARGON_PATTERNS = [
    ("analyst-", r"analyst-[a-z0-9_-]+"),
    ("packet_", r"packet_[a-z0-9_]+"),
    ("shard", r"\bshards?\b"),
    ("f####", r"\bf\d{4}\b"),
    ("backbone summary", r"backbone summary"),
    ("misrouted", r"\bmisrout\w*\b"),
    ("Coordinate with", r"[Cc]oordinate with"),
    ("raw_thumb_file", r"\b(?:h[AB]_\d+_[a-zA-Z0-9_.-]+|my_\d+_[a-zA-Z0-9_.-]+)\b"),
    ("raw_thumb_code", r"\(\s*(?:visual(?:\s+inspection)?\s+)?[bcd]\d+\s*(?:;|\))"),
    ("shard-local missing", r"not in this (?:shard|partition)|in another (?:shard|partition)"),
]


def check_report_text(
    workspace: str,
    report_text: str,
    errors: list[str],
    warnings: list[str],
    tombstoned_paths: set[str] | None = None,
) -> tuple[int, int]:
    tombstoned_paths = tombstoned_paths or set()
    lines = report_text.splitlines()
    raw_refs = re.findall(r"`((?:sources|research_sources)/[^`]+)`", report_text)
    real_refs = [r for r in raw_refs if r not in ("sources/...", "sources/", "research_sources/...", "research_sources/")]
    bad_paths = []
    tomb_report_paths = []
    for raw in real_refs:
        p = raw.replace("\\|", "|")
        full = os.path.join(workspace, p)
        if not (os.path.isfile(full) or os.path.isdir(full)):
            if source_registry.norm_nfc(p) in tombstoned_paths:
                tomb_report_paths.append(p)
            else:
                bad_paths.append(p)
    if bad_paths:
        errors.append(f"BROKEN REPORT PATHS ({len(bad_paths)}): {bad_paths[:10]}")
    if tomb_report_paths:
        warnings.append(f"TOMBSTONED REPORT PATHS ({len(tomb_report_paths)} missing from sources/, cached extractions preserved): {tomb_report_paths[:5]}")

    for pat in (r"`extracted/", r"`contradictions/", r"`gaps/", r"`knowledge/"):
        hits = re.findall(pat, report_text)
        if hits:
            errors.append(f"FORBIDDEN DERIVED DIRECTORY CITATION {pat}: {len(hits)} hits")

    for label, pat in JARGON_PATTERNS:
        hits = [f"L{i}" for i, ln in enumerate(lines, 1) if re.search(pat, ln)]
        if hits:
            errors.append(f"LEAKED PIPELINE JARGON [{label}] ({len(hits)} lines): {hits[:8]}")

    headings = set()
    for ln in lines:
        m = re.match(r"^#{1,6}\s+(.+)$", ln)
        if m:
            headings.add(github_slug(m.group(1)))
    toc_links = re.findall(r"\[[^\]]+\]\(#([^)]+)\)", report_text)
    broken_anchors = [a for a in toc_links if a not in headings]
    if broken_anchors:
        errors.append(f"BROKEN TOC ANCHORS ({len(broken_anchors)}): {broken_anchors[:10]}")

    table_mismatches = 0
    in_tbl = False
    expected_cols = 0
    for ln in lines:
        if ln.startswith("|") and ln.endswith("|"):
            cols = len(re.findall(r"(?<!\\)\|", ln)) - 1
            if not in_tbl:
                in_tbl = True
                expected_cols = cols
            elif cols != expected_cols:
                table_mismatches += 1
        else:
            in_tbl = False
    if table_mismatches:
        errors.append(f"MARKDOWN TABLE COLUMN MISMATCHES: {table_mismatches} rows")

    return len(real_refs), table_mismatches


def check_manifest_health(manifest_path: str, report_text: str, errors: list[str], warnings: list[str]) -> list[dict]:
    with open(manifest_path, "r", encoding="utf-8") as mf:
        man = json.load(mf)
    mfiles = man.get("files", [])
    tot = man.get("total_real_files") or len(mfiles)
    if report_text and f"{tot:,}" not in report_text and str(tot) not in report_text:
        warnings.append(f"Manifest total file count ({tot:,}) not explicitly stated in report")

    other_bins = [f.get("workspace_path") or f["rel_path"] for f in mfiles if f.get("status") == "other_binary"]
    if other_bins:
        errors.append(f"UNHANDLED FORMATS IN MANIFEST (other_binary={len(other_bins)}): {other_bins[:5]}")
    bad_scans = [f.get("workspace_path") or f["rel_path"] for f in mfiles if f.get("status") == "scanned_pdf" and (f.get("text_chars") or 0) > 0]
    if bad_scans:
        errors.append(f"SCANNED PDF WITH NON-ZERO TEXT IN MANIFEST ({len(bad_scans)}): {bad_scans[:5]}")

    by_hash: dict[str, set] = {}
    for f in mfiles:
        h = f.get("sha256")
        if h:
            by_hash.setdefault(h, set()).add(f.get("status"))
    dup_conflicts = [h[:12] for h, sts in by_hash.items() if len(sts) > 1]
    if dup_conflicts:
        errors.append(f"SHA-256 DUPLICATE GROUP STATUS CONFLICT ({len(dup_conflicts)} groups): {dup_conflicts[:5]}")

    return man.get("pii_warning_files", [])


def _compute_person_gps_summary(person_claims: list[dict]) -> dict:
    scores = [int(c.get("score", 0)) for c in person_claims]
    return {
        "claim_count": len(scores),
        "strong": sum(1 for s in scores if s >= 85),
        "moderate": sum(1 for s in scores if 65 <= s < 85),
        "weak": sum(1 for s in scores if 40 <= s < 65),
        "disputed": sum(1 for s in scores if s < 40),
        "max_score": max(scores) if scores else 0,
        "min_score": min(scores) if scores else 0,
    }


def _collect_merged_people(decisions: list[dict], links: list[dict]) -> dict[str, str]:
    """Return mapping of merged/retired person_id -> canonical_id from decisions & links."""
    merged: dict[str, str] = {}
    for d in decisions:
        if d.get("action") == "resolve_merge" and d.get("decision") == "merge":
            pair = d.get("pair") or []
            canon = d.get("canonical_id") or (pair[0] if pair else "")
            if canon:
                for pid in pair:
                    if pid and pid != canon:
                        merged[pid] = canon
    for lk in links:
        if lk.get("rel_type") == "possible_same_as" and lk.get("resolution") == "merge":
            canon = lk.get("canonical_id") or ""
            if canon:
                for pid in (lk.get("from_id"), lk.get("to_id")):
                    if pid and pid != canon:
                        merged[pid] = canon
    return merged


def _load_md_entities(directory: str, default_prefix_re: str | None = None) -> tuple[dict[str, tuple[str, dict, str]], list[str]]:
    entities: dict[str, tuple[str, dict, str]] = {}
    dup_errors: list[str] = []
    if not os.path.isdir(directory):
        return entities, dup_errors
    for fn in sorted(os.listdir(directory)):
        if not fn.endswith(".md") or fn.startswith("_"):
            continue
        full = os.path.join(directory, fn)
        meta, body = state_graph.parse_md_frontmatter(full)
        eid = str(meta.get("id") or "").strip()
        if not eid:
            if default_prefix_re:
                m = re.match(default_prefix_re, fn)
                eid = m.group(1) if m else fn[:-3]
            else:
                eid = fn[:-3]
        if eid in entities:
            dup_errors.append(f"DUPLICATE CANONICAL ID {eid} in {os.path.basename(directory)}/ ({entities[eid][0]} vs {fn})")
        else:
            entities[eid] = (fn, meta, body)
    return entities, dup_errors


def _parse_flat_yaml_value(path: str, key: str) -> str:
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for ln in f:
            s = ln.strip()
            if s.startswith(f"{key}:"):
                val = s.split(":", 1)[1].strip()
                if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                    val = val[1:-1]
                return val
    return ""


def _latest_ssot_mtime(ws: str) -> float:
    latest = 0.0
    for rel in (
        "03_knowledge/ledger/claims.jsonl",
        "03_knowledge/ledger/links.jsonl",
        "03_knowledge/ledger/dna_matches.jsonl",
        "04_audit/research_queue.json",
    ):
        p = os.path.join(ws, rel)
        if os.path.isfile(p):
            latest = max(latest, os.path.getmtime(p))
    for rel_dir in (
        "03_knowledge/people",
        "03_knowledge/families",
        "03_knowledge/places",
        "04_audit/contradictions",
        "04_audit/proof_arguments",
    ):
        d = os.path.join(ws, rel_dir)
        if os.path.isdir(d):
            for fn in os.listdir(d):
                if fn.endswith(".md") and not fn.startswith("_"):
                    latest = max(latest, os.path.getmtime(os.path.join(d, fn)))
    return latest


def check_referential_integrity(
    ws: str,
    claims: list[dict],
    links: list[dict],
    dna_matches: list[dict],
    contra_meta_by_id: dict[str, dict],
    decisions: list[dict],
    manifest_path: str,
    registry: dict,
    tombstoned_paths: set[str],
    report_path: str | None,
    errors: list[str],
    warnings: list[str],
) -> dict:
    """Validate canonical cross-references, proof arguments, research artifacts, relative links, and drift."""
    people_map, dup_p = _load_md_entities(os.path.join(ws, "03_knowledge", "people"))
    family_map, dup_f = _load_md_entities(os.path.join(ws, "03_knowledge", "families"))
    place_map, dup_pl = _load_md_entities(os.path.join(ws, "03_knowledge", "places"))
    pa_map, dup_pa = _load_md_entities(os.path.join(ws, "04_audit", "proof_arguments"), r"^(PA-\d+)")
    errors.extend(dup_p + dup_f + dup_pl + dup_pa)

    people_ids = set(people_map.keys())
    family_ids = set(family_map.keys())
    place_ids = set(place_map.keys())
    pa_ids = set(pa_map.keys())
    contra_ids = set(contra_meta_by_id.keys())
    claim_ids = {str(c["id"]) for c in claims if c.get("id")}
    dna_ids = {str(d["id"]) for d in dna_matches if d.get("id")}
    merged_people = _collect_merged_people(decisions, links)

    # Research queue tickets
    tickets: list[dict] = []
    rq_path = os.path.join(ws, "04_audit", "research_queue.json")
    if os.path.isfile(rq_path):
        try:
            with open(rq_path, "r", encoding="utf-8") as rqf:
                tickets = json.load(rqf).get("tickets", [])
        except Exception as exc:
            errors.append(f"INVALID research_queue.json: {exc}")
    ticket_ids = {str(t["ticket_id"]) for t in tickets if t.get("ticket_id")}

    # Research sources on disk & provenance integrity
    res_ids: set[str] = set()
    rs_root = os.path.join(ws, "research_sources")
    if os.path.isdir(rs_root):
        for entry in sorted(os.listdir(rs_root)):
            ep = os.path.join(rs_root, entry)
            if os.path.isdir(ep) and entry.startswith("RES-"):
                res_ids.add(entry)
                prov_p = os.path.join(ep, "provenance.yaml")
                if not os.path.isfile(prov_p):
                    errors.append(f"RESEARCH SOURCE MISSING provenance.yaml: research_sources/{entry}/")
                else:
                    art = _parse_flat_yaml_value(prov_p, "artifact_filename")
                    if art and not os.path.isfile(os.path.join(ep, art)):
                        errors.append(f"RESEARCH SOURCE MISSING ARTIFACT: research_sources/{entry}/{art}")

    # Valid SRC-#### / f#### & RES-#### IDs from manifest + persistent source registry
    src_ids: set[str] = set()
    if os.path.isfile(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as mf:
            man_data = json.load(mf)
        for rec in man_data.get("files", []):
            fid = str(rec.get("id") or "")
            if fid:
                src_ids.add(fid)
                if fid.startswith("f") and fid[1:].isdigit():
                    src_ids.add(f"SRC-{fid[1:]}")
            rid = str(rec.get("research_id") or "")
            if rid:
                res_ids.add(rid)
    if registry:
        for info in registry.get("by_sha256", {}).values():
            cid = str(info.get("canonical_id") or "")
            if cid:
                src_ids.add(cid)
                if cid.startswith("f") and cid[1:].isdigit():
                    src_ids.add(f"SRC-{cid[1:]}")

    def _check_person_fk(owner: str, field: str, pid: str, allow_placeholder_p0000: bool = False) -> None:
        if not pid or not str(pid).startswith("P-"):
            return
        if not people_ids:
            return
        if pid in people_ids:
            return
        if allow_placeholder_p0000 and pid == "P-0000":
            warnings.append(f"{owner}.{field} uses placeholder proband ID 'P-0000' (no P-0000.md)")
            return
        if pid in merged_people:
            errors.append(f"ACTIVE REF TO MERGED PERSON on {owner}.{field}: {pid} was merged into {merged_people[pid]}")
        else:
            errors.append(f"MISSING PERSON REF on {owner}.{field}: {pid}")

    def _check_source_id(owner: str, sid: str) -> None:
        if not sid:
            return
        if sid.startswith("RES-") and sid not in res_ids:
            errors.append(f"MISSING RESEARCH SOURCE ID on {owner}: {sid}")
        elif sid.startswith("SRC-") and src_ids and sid not in src_ids:
            errors.append(f"MISSING SOURCE ID on {owner}: {sid}")

    # 1. Structured FK checks: claims
    claims_by_person: dict[str, list[dict]] = {}
    for cl in claims:
        cid = cl.get("id", "?")
        pid = cl.get("person_id", "")
        if pid:
            claims_by_person.setdefault(pid, []).append(cl)
            _check_person_fk(f"Claim {cid}", "person_id", pid)
        c_xids = list(cl.get("contradiction_ids") or [])
        if cl.get("contradiction_id"):
            c_xids.append(cl["contradiction_id"])
        for xid in c_xids:
            if xid and xid not in contra_ids:
                errors.append(f"MISSING CONTRADICTION REF on Claim {cid}: {xid}")
        for ev in cl.get("evidence", []):
            _check_source_id(f"Claim {cid}", str(ev.get("source_id") or ""))

    # 2. Structured FK checks: links
    for lk in links:
        lid = lk.get("id", "?")
        is_resolved_merge = lk.get("rel_type") == "possible_same_as" and lk.get("resolution") == "merge"
        for field in ("from_id", "to_id"):
            val = str(lk.get(field) or "")
            if not val:
                continue
            if val.startswith("P-"):
                if is_resolved_merge and (val in people_ids or val in merged_people):
                    continue
                _check_person_fk(f"Link {lid}", field, val)
            elif val.startswith("F-") and family_ids and val not in family_ids:
                errors.append(f"MISSING FAMILY REF on Link {lid}.{field}: {val}")
        for cid in lk.get("claim_ids") or []:
            if cid and cid not in claim_ids:
                errors.append(f"MISSING CLAIM REF on Link {lid}.claim_ids: {cid}")

    # 3. Structured FK checks: DNA matches
    for dm in dna_matches:
        did = dm.get("id", "?")
        _check_person_fk(f"DNA {did}", "tester_id", str(dm.get("tester_id") or ""), allow_placeholder_p0000=True)
        _check_person_fk(f"DNA {did}", "match_person_id", str(dm.get("match_person_id") or ""))
        for cid in dm.get("linked_claim_ids") or []:
            if cid and cid not in claim_ids:
                errors.append(f"MISSING CLAIM REF on DNA {did}.linked_claim_ids: {cid}")
        _check_source_id(f"DNA {did}", str(dm.get("source_id") or ""))

    # 4. Structured FK checks: families
    for fid, (_fn, fmeta, _fbody) in family_map.items():
        for field in ("husband_id", "wife_id"):
            val = fmeta.get(field)
            if val and val not in (None, "null", "None"):
                _check_person_fk(f"Family {fid}", field, str(val))
        for ch in fmeta.get("children") or []:
            cpid = ch.get("person_id") if isinstance(ch, dict) else (ch if isinstance(ch, str) else "")
            if cpid:
                _check_person_fk(f"Family {fid}", "children", str(cpid))

    # 5. Structured FK checks: contradictions
    for xid, cmeta in contra_meta_by_id.items():
        _check_person_fk(f"Contradiction {xid}", "person_id", str(cmeta.get("person_id") or ""))
        for side in cmeta.get("sides") or []:
            for sc in side.get("sources") or []:
                _check_source_id(f"Contradiction {xid}", str(sc.get("source_id") or ""))

    # 6. Structured FK & path checks: proof arguments
    for paid, (pafn, pameta, pabody) in pa_map.items():
        m_fn = re.match(r"^(PA-\d+)", pafn)
        if m_fn and m_fn.group(1) != paid:
            errors.append(f"PROOF ARGUMENT ID MISMATCH: file {pafn} declares id='{paid}'")
        _check_person_fk(f"ProofArgument {paid}", "person_id", str(pameta.get("person_id") or ""))
        for cid in pameta.get("related_claims") or []:
            if cid and cid not in claim_ids:
                errors.append(f"MISSING CLAIM REF on ProofArgument {paid}.related_claims: {cid}")
        for xid in pameta.get("related_contradictions") or []:
            if xid and xid not in contra_ids:
                errors.append(f"MISSING CONTRADICTION REF on ProofArgument {paid}.related_contradictions: {xid}")
        for raw_sp in re.findall(r"`((?:sources|research_sources)/[^`]+)`", pabody):
            if raw_sp in ("sources/...", "sources/", "research_sources/...", "research_sources/"):
                continue
            sp = raw_sp.replace("\\|", "|")
            full = os.path.join(ws, sp)
            if not (os.path.isfile(full) or os.path.isdir(full)):
                if source_registry.norm_nfc(sp) not in tombstoned_paths:
                    errors.append(f"BROKEN SOURCE PATH on ProofArgument {paid}: {sp}")

    # 7. Structured FK checks: research queue
    for t in tickets:
        tid = t.get("ticket_id", "?")
        _check_person_fk(f"Ticket {tid}", "person_id", str(t.get("person_id") or ""))
        ref = str(t.get("claim_or_contradiction_id") or "")
        for tok in re.findall(r"\b(?:C-\d{3,4}|X-\d{3,4}|PA-\d{3,4})\b", ref):
            if tok.startswith("C-") and tok not in claim_ids:
                errors.append(f"MISSING CLAIM REF on Ticket {tid}: {tok}")
            elif tok.startswith("X-") and tok not in contra_ids:
                errors.append(f"MISSING CONTRADICTION REF on Ticket {tid}: {tok}")
            elif tok.startswith("PA-") and tok not in pa_ids:
                errors.append(f"MISSING PROOF ARGUMENT REF on Ticket {tid}: {tok}")

    # 8. Global dangling-ID & relative Markdown link scanner across SSoT, audit, research logs & report
    id_specs: list[tuple[str, re.Pattern, set[str]]] = [
        ("PA", re.compile(r"(?<![A-Za-z0-9/_-])\b(PA-\d{3,4})\b(?![A-Za-z0-9-])"), pa_ids),
        ("X", re.compile(r"(?<![A-Za-z0-9/_-])\b(X-\d{3,4})\b(?![A-Za-z0-9-])"), contra_ids),
        ("C", re.compile(r"(?<![A-Za-z0-9/_-])\b(C-\d{3,4})\b(?![A-Za-z0-9-])"), claim_ids),
        ("P", re.compile(r"(?<![A-Za-z0-9/_-])\b(P-\d{3,4})\b(?![A-Za-z0-9-])"), people_ids | set(merged_people.keys())),
        ("F", re.compile(r"(?<![A-Za-z0-9/_-])\b(F-\d{3,4})\b(?![A-Za-z0-9-])"), family_ids),
        ("PL", re.compile(r"(?<![A-Za-z0-9/_-])\b(PL-\d{3,4})\b(?![A-Za-z0-9-])"), place_ids),
        ("TQ", re.compile(r"(?<![A-Za-z0-9/_-])\b(TQ-\d{3,4})\b(?![A-Za-z0-9-])"), ticket_ids),
        ("DNA", re.compile(r"(?<![A-Za-z0-9/_-])\b(DNA-\d{3,4})\b(?![A-Za-z0-9-])"), dna_ids),
        ("RES", re.compile(r"(?<![A-Za-z0-9/_-])\b(RES-\d{4}-\d{4})\b(?![A-Za-z0-9-])"), res_ids),
    ]
    if src_ids:
        id_specs.append(("SRC", re.compile(r"(?<![A-Za-z0-9/_-])\b(SRC-\d{3,4})\b(?![A-Za-z0-9-])"), src_ids))

    scan_files: list[str] = []
    for rel_dir in ("03_knowledge", "04_audit", "05_research_log"):
        d = os.path.join(ws, rel_dir)
        if os.path.isdir(d):
            for root, _dirs, fns in os.walk(d):
                for fn in sorted(fns):
                    if fn.endswith((".md", ".json", ".jsonl", ".yaml")):
                        scan_files.append(os.path.join(root, fn))
    if report_path and os.path.isfile(report_path):
        scan_files.append(report_path)

    dangling_by_token: dict[tuple[str, str], list[str]] = {}
    broken_md_links: list[str] = []
    for fp in scan_files:
        rel = os.path.relpath(fp, ws)
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
        except OSError:
            continue

        for kind, pat, valid_set in id_specs:
            for tok in sorted(set(pat.findall(txt))):
                if tok in valid_set:
                    continue
                if kind == "P" and tok == "P-0000" and rel == os.path.join("03_knowledge", "ledger", "dna_matches.jsonl"):
                    continue
                dangling_by_token.setdefault((kind, tok), []).append(rel)

        if fp.endswith(".md") and (not report_path or os.path.abspath(fp) != os.path.abspath(report_path)):
            fdir = os.path.dirname(fp)
            for raw_target in re.findall(r"\]\(([^)\s]+)\)", txt):
                if raw_target.startswith(("http://", "https://", "mailto:", "file://", "#")):
                    continue
                target_path = raw_target.split("#", 1)[0]
                if not target_path:
                    continue
                resolved = os.path.normpath(os.path.join(fdir, target_path))
                if not os.path.exists(resolved):
                    broken_md_links.append(f"{rel} -> {raw_target}")

    for (kind, tok), locs in sorted(dangling_by_token.items()):
        sample = ", ".join(locs[:4])
        more = f" (+{len(locs) - 4} more)" if len(locs) > 4 else ""
        errors.append(f"DANGLING {kind} REFERENCE '{tok}' (no matching canonical record) cited in: {sample}{more}")
    if broken_md_links:
        errors.append(f"BROKEN RELATIVE MARKDOWN LINKS ({len(broken_md_links)}): {broken_md_links[:10]}")

    # 9. Ledger-to-person page drift checks (WARN -> healable via `gw sync-state`)
    gps_drifted: list[str] = []
    missing_claim_pages: list[str] = []
    for pid, (_pfn, pmeta, pbody) in sorted(people_map.items()):
        pclaims = claims_by_person.get(pid, [])
        gs = pmeta.get("gps_summary")
        if isinstance(gs, dict):
            expected_gs = _compute_person_gps_summary(pclaims)
            if gs != expected_gs:
                gps_drifted.append(pid)
        absent_cids = [c["id"] for c in pclaims if c.get("id") and c["id"] not in pbody]
        if absent_cids:
            missing_claim_pages.append(f"{pid} missing {','.join(absent_cids[:3])}")
    if gps_drifted:
        warnings.append(
            f"STALE PERSON gps_summary ({len(gps_drifted)} pages out of sync with claims.jsonl; run `gw sync-state`): "
            f"{', '.join(gps_drifted[:10])}{'...' if len(gps_drifted) > 10 else ''}"
        )
    if missing_claim_pages:
        warnings.append(
            f"PERSON PAGES MISSING CLAIMS FROM claims.jsonl ({len(missing_claim_pages)} pages; run `gw sync-state`): "
            f"{'; '.join(missing_claim_pages[:8])}{'...' if len(missing_claim_pages) > 8 else ''}"
        )

    # 10. Published output staleness check (WARN)
    latest_ssot = _latest_ssot_mtime(ws)
    if latest_ssot > 0:
        stale_pubs = []
        for rel_pub in (
            "06_published/family_story/data.js",
            "06_published/family_tree.ged",
            "06_published/AUDIT_REPORT.md",
        ):
            pub_p = os.path.join(ws, rel_pub)
            if os.path.isfile(pub_p) and (latest_ssot - os.path.getmtime(pub_p)) > 2.0:
                stale_pubs.append(rel_pub)
        if stale_pubs:
            warnings.append(f"STALE PUBLISHED OUTPUTS (older than canonical SSoT; rebuild via build-story/export-gedcom/report): {stale_pubs}")

    return {
        "people": len(people_ids),
        "families": len(family_ids),
        "places": len(place_ids),
        "proof_arguments": len(pa_ids),
        "dangling_refs": len(dangling_by_token),
    }


def verify_workspace(ws: str, report_path: str | None = None) -> int:
    errors: list[str] = []
    warnings: list[str] = []

    manifest_path = os.path.join(ws, "01_catalog", "manifest.json")
    claims_path = os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl")
    links_path = os.path.join(ws, "03_knowledge", "ledger", "links.jsonl")
    decisions_path = os.path.join(ws, "human_input", "decisions.jsonl")
    contras_dir = os.path.join(ws, "04_audit", "contradictions")
    if report_path is None:
        default_rep = os.path.join(ws, "06_published", "AUDIT_REPORT.md")
        report_path = default_rep if os.path.isfile(default_rep) else None

    tombstoned_shas, tombstoned_paths, registry = source_registry.get_tombstoned_info(ws)

    report_text = ""
    refs_checked = 0
    if report_path and os.path.isfile(report_path):
        with open(report_path, "r", encoding="utf-8") as rf:
            report_text = rf.read()
        refs_checked, _ = check_report_text(ws, report_text, errors, warnings, tombstoned_paths=tombstoned_paths)

    # Claims + GPS + Anti-Inflation + DNA
    claims = state_graph.read_jsonl(claims_path)
    links = state_graph.read_jsonl(links_path)
    c_errs, c_warns = gps_math.check_claims_ledger(ws)
    errors.extend(c_errs)
    warnings.extend(c_warns)

    for cl in claims:
        cid = cl.get("id", "?")
        for ev in cl.get("evidence", []):
            sp = ev.get("source_path", "")
            sha = ev.get("sha256", "")
            if sp.startswith(("sources/", "research_sources/")):
                full = os.path.join(ws, sp)
                if not (os.path.isfile(full) or os.path.isdir(full)):
                    if sha and sha in tombstoned_shas:
                        if ev.get("archive_status") in ("missing_from_sources", "source_modified_reverify"):
                            warnings.append(f"Claim {cid} cites {ev['archive_status']} source: {sp}")
                        else:
                            errors.append(f"Claim {cid} cites tombstoned source without archive_status flag: {sp} (run `gw sync-sources`)")
                    else:
                        errors.append(f"BROKEN CLAIM SOURCE PATH on {cid}: {sp}")
        weak = cl.get("weaknesses", "") or ""
        if re.search(r"\b(?:this shard|this partition|packet_|analyst-)\b", weak, re.I):
            errors.append(f"SHARD-BLIND WEAKNESS on {cid}: {weak[:100]}")

    # DNA matches source path check
    dna_path = os.path.join(ws, "03_knowledge", "ledger", "dna_matches.jsonl")
    dna_matches = state_graph.read_jsonl(dna_path)
    for dm in dna_matches:
        did = dm.get("id", "?")
        sp = dm.get("source_path", "")
        sha = dm.get("sha256", "")
        if sp and sp.startswith(("sources/", "research_sources/")):
            full = os.path.join(ws, sp)
            if not (os.path.isfile(full) or os.path.isdir(full)):
                if sha and sha in tombstoned_shas and dm.get("archive_status") in ("missing_from_sources", "source_modified_reverify"):
                    warnings.append(f"DNA match {did} cites {dm['archive_status']} source: {sp}")
                else:
                    errors.append(f"BROKEN DNA SOURCE PATH on {did}: {sp}")

    # Contradictions (Dual-Source Law)
    contra_count = 0
    contra_meta_by_id: dict[str, dict] = {}
    if os.path.isdir(contras_dir):
        for fn in sorted(os.listdir(contras_dir)):
            if not fn.endswith(".md") or fn.startswith("_"):
                continue
            contra_count += 1
            full_c = os.path.join(contras_dir, fn)
            meta, _ = state_graph.parse_md_frontmatter(full_c)
            xid = meta.get("id", fn[:-3])
            contra_meta_by_id[xid] = meta
            sides = meta.get("sides", [])
            if len(sides) < 2:
                errors.append(f"CONTRADICTION {xid} HAS <2 SIDES ({len(sides)}) — violates Dual-Source Law")
            blob = json.dumps(meta)
            if re.search(r"backbone summary|folder naming|misclassified under|packet_|placeholder.*refuted", blob, re.I):
                errors.append(f"SUSPECT PIPELINE-ARTIFACT CONTRADICTION {xid}")
            for s_idx, side in enumerate(sides):
                srcs = side.get("sources", [])
                if not srcs:
                    errors.append(f"CONTRADICTION {xid} SIDE {s_idx} HAS 0 SOURCES")
                for sc in srcs:
                    sp = sc.get("source_path", "")
                    sha = sc.get("sha256", "")
                    if sp.startswith(("sources/", "research_sources/")):
                        full = os.path.join(ws, sp)
                        if not (os.path.isfile(full) or os.path.isdir(full)):
                            if sha and sha in tombstoned_shas:
                                if sc.get("archive_status") in ("missing_from_sources", "source_modified_reverify"):
                                    warnings.append(f"Contradiction {xid} cites {sc['archive_status']} source: {sp}")
                                else:
                                    errors.append(f"Contradiction {xid} cites tombstoned source without archive_status flag: {sp}")
                            else:
                                errors.append(f"BROKEN CONTRADICTION SOURCE PATH on {xid}: {sp}")

    # Human decision lock integrity
    decisions = state_graph.read_jsonl(decisions_path)
    claims_by_id = {cl.get("id"): cl for cl in claims}
    for d in decisions:
        act = d.get("action")
        if act == "adjudicate_contradiction":
            tid = d.get("target_id", "")
            if tid in contra_meta_by_id:
                cm = contra_meta_by_id[tid]
                if cm.get("status") != "resolved" or (d.get("accepted_value") and cm.get("accepted_value") != d.get("accepted_value")):
                    errors.append(f"HUMAN DECISION OVERWRITTEN OR UNAPPLIED on {tid} (expected resolved/{d.get('accepted_value')})")
        elif act == "lock_claim" and d.get("locked", True):
            cid = d.get("target_id", "")
            if cid in claims_by_id and not claims_by_id[cid].get("human_locked"):
                errors.append(f"HUMAN LOCK DROPPED on claim {cid}")

    # Referential integrity, proof arguments, relative links & drift checks
    ref_stats = check_referential_integrity(
        ws=ws,
        claims=claims,
        links=links,
        dna_matches=dna_matches,
        contra_meta_by_id=contra_meta_by_id,
        decisions=decisions,
        manifest_path=manifest_path,
        registry=registry,
        tombstoned_paths=tombstoned_paths,
        report_path=report_path,
        errors=errors,
        warnings=warnings,
    )

    pii_files: list[dict] = []
    if os.path.isfile(manifest_path):
        pii_files = check_manifest_health(manifest_path, report_text, errors, warnings)
        if registry:
            with open(manifest_path, "r", encoding="utf-8") as mf:
                man_live = json.load(mf).get("files", [])
            live_ids = [r.get("id", "") for r in man_live]
            if len(live_ids) != len(set(live_ids)):
                errors.append("DUPLICATE FILE IDs IN MANIFEST")
            max_id = max((source_registry.parse_id_num(i) for i in live_ids), default=0)
            if int(registry.get("next_id_num", 0)) <= max_id:
                errors.append(f"SOURCE REGISTRY next_id_num ({registry.get('next_id_num')}) <= max live ID ({max_id})")

    print("=== GENEALOGY WORKFORCE VERIFICATION SUMMARY ===")
    print(
        f"Report citations verified: {refs_checked} | Claims verified: {len(claims)} | "
        f"Contradictions verified: {contra_count} | Proof arguments verified: {ref_stats['proof_arguments']} | "
        f"People verified: {ref_stats['people']}"
    )
    if pii_files:
        print(f"\nPII WARNINGS ({len(pii_files)} file(s) flagged for review before sharing):")
        for pf in pii_files[:10]:
            print(f"  PII: {pf['path']} -> {pf['warnings']}")
    if warnings:
        print(f"\nWARNINGS ({len(warnings)}):")
        for w in warnings[:15]:
            print(f"  WARN: {w}")
    if errors:
        print(f"\nFAILED CHECKS ({len(errors)}):")
        for e in errors:
            print(f"  ERROR: {e}")
        return 1

    print("\nALL AUTOMATED VERIFICATION CHECKS PASSED (0 ERRORS)!")
    return 0


def verify_legacy(ws: str, master_path: str, report_path: str, manifest_path: str | None) -> int:
    with open(master_path, "r", encoding="utf-8") as f:
        master = json.load(f)
    with open(report_path, "r", encoding="utf-8") as f:
        report_text = f.read()

    errors: list[str] = []
    warnings: list[str] = []
    refs_checked, _ = check_report_text(ws, report_text, errors, warnings)

    for cl in master.get("claims", []):
        cid = cl.get("id", "?")
        sc = cl.get("score")
        tr = cl.get("tier")
        if not isinstance(sc, int) or not (0 <= sc <= 100):
            errors.append(f"INVALID SCORE on {cid}: {sc}")
        elif tr != gps_math.expected_tier(sc):
            errors.append(f"TIER MISMATCH on {cid}: score={sc} vs tier='{tr}'")
        for ev in cl.get("evidence", []):
            sp = ev.get("source_path", "")
            if sp.startswith(("sources/", "research_sources/")) and not os.path.exists(os.path.join(ws, sp)):
                errors.append(f"BROKEN CLAIM SOURCE PATH on {cid}: {sp}")

    for x in master.get("contradictions", []):
        xid = x.get("id", "?")
        sides = x.get("sides", [])
        if len(sides) < 2:
            errors.append(f"CONTRADICTION {xid} HAS <2 SIDES")
        for s_idx, side in enumerate(sides):
            if not side.get("sources"):
                errors.append(f"CONTRADICTION {xid} SIDE {s_idx} HAS 0 SOURCES")

    if manifest_path and os.path.isfile(manifest_path):
        check_manifest_health(manifest_path, report_text, errors, warnings)

    print("=== GENEALOGY AUDIT VERIFICATION SUMMARY (LEGACY MODE) ===")
    print(f"Report citations verified: {refs_checked}")
    if errors:
        for e in errors:
            print(f"  ERROR: {e}")
        return 1
    print("ALL AUTOMATED VERIFICATION CHECKS PASSED (0 ERRORS)!")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Verify genealogy workforce SSoT & published outputs.")
    parser.add_argument("--workspace", required=True, help="Root workspace directory")
    parser.add_argument("--master", help="Optional legacy master_audit.json")
    parser.add_argument("--report", help="Optional explicit report Markdown path")
    parser.add_argument("--manifest", help="Optional explicit manifest.json path")
    args = parser.parse_args()

    ws = os.path.abspath(args.workspace)
    if args.master:
        if not args.report:
            parser.error("--master requires --report")
        rc = verify_legacy(ws, os.path.abspath(args.master), os.path.abspath(args.report), args.manifest)
    else:
        rc = verify_workspace(ws, os.path.abspath(args.report) if args.report else None)
    sys.exit(rc)


if __name__ == "__main__":
    main()
