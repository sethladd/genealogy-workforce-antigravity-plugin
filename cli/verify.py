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


def verify_workspace(ws: str, report_path: str | None = None) -> int:
    errors: list[str] = []
    warnings: list[str] = []

    manifest_path = os.path.join(ws, "01_catalog", "manifest.json")
    claims_path = os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl")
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
    for dm in state_graph.read_jsonl(dna_path):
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
    print(f"Report citations verified: {refs_checked} | Claims verified: {len(claims)} | Contradictions verified: {contra_count}")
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
