#!/usr/bin/env python3
"""
Pure Static Read-Only Family Story & Tree Generator (`gw build-story`).

Reads canonical Split-SSoT (`01_catalog/`, `02_extractions/`, `03_knowledge/`, `04_audit/`)
and emits a self-contained zero-dependency HTML/JS/CSS bundle in `06_published/family_story/`.
"""
import argparse
import json
import os
import re
import shutil
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import source_registry  # noqa: E402
import state_graph  # noqa: E402

STORY_UI_DIR = os.path.join(SCRIPT_DIR, "story_ui")
SHARED_UI_DIR = os.path.join(SCRIPT_DIR, "shared_ui")


def compile_ssot_bundle(workspace: str) -> dict:
    """Compile canonical Split-SSoT into a single JSON-serializable object for Story Site & Workbench."""
    ws = os.path.abspath(workspace)
    claims = state_graph.read_jsonl(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"))
    links = state_graph.read_jsonl(os.path.join(ws, "03_knowledge", "ledger", "links.jsonl"))
    dna_matches = state_graph.read_jsonl(os.path.join(ws, "03_knowledge", "ledger", "dna_matches.jsonl"))
    decisions = state_graph.read_jsonl(os.path.join(ws, "human_input", "decisions.jsonl"))
    search_log = state_graph.read_jsonl(os.path.join(ws, "05_research_log", "search_log.jsonl"))

    manifest = {}
    man_path = os.path.join(ws, "01_catalog", "manifest.json")
    if os.path.isfile(man_path):
        with open(man_path, "r", encoding="utf-8") as mf:
            manifest = json.load(mf)

    research_queue = {"tickets": []}
    rq_path = os.path.join(ws, "04_audit", "research_queue.json")
    if os.path.isfile(rq_path):
        with open(rq_path, "r", encoding="utf-8") as rqf:
            research_queue = json.load(rqf)

    # People profiles
    people_dir = os.path.join(ws, "03_knowledge", "people")
    people: list[dict] = []
    seen_pids: set[str] = set()
    if os.path.isdir(people_dir):
        for fn in sorted(os.listdir(people_dir)):
            if fn.endswith(".md") and not fn.startswith("_"):
                meta, body = state_graph.parse_md_frontmatter(os.path.join(people_dir, fn))
                pid = str(meta.get("id") or fn[:-3])
                seen_pids.add(pid)
                people.append({
                    "id": pid,
                    "name": meta.get("name", pid),
                    "sex": meta.get("sex", "U"),
                    "birth_year": meta.get("birth_year", ""),
                    "death_year": meta.get("death_year", ""),
                    "lineage_branch": meta.get("lineage_branch", ""),
                    "direct_ancestor": bool(meta.get("direct_ancestor", False)),
                    "aliases": meta.get("aliases") if isinstance(meta.get("aliases"), list) else [],
                    "gps_summary": meta.get("gps_summary") if isinstance(meta.get("gps_summary"), dict) else {},
                    "bio_markdown": body.strip(),
                })
    for cl in claims:
        pid = cl.get("person_id")
        if pid and pid not in seen_pids:
            seen_pids.add(pid)
            people.append({
                "id": pid,
                "name": re.sub(r"\s*\([^)]*\)\s*$", "", cl.get("subject", pid)),
                "sex": "U",
                "birth_year": "",
                "death_year": "",
                "lineage_branch": cl.get("line", ""),
                "direct_ancestor": "direct" in (cl.get("relationship_to_subject") or "").lower(),
                "aliases": [],
                "gps_summary": {},
                "bio_markdown": "",
            })

    # Family units (marriages & parent-child groupings)
    fam_dir = os.path.join(ws, "03_knowledge", "families")
    families: list[dict] = []
    if os.path.isdir(fam_dir):
        for fn in sorted(os.listdir(fam_dir)):
            if fn.endswith(".md") and not fn.startswith("_"):
                meta, _body = state_graph.parse_md_frontmatter(os.path.join(fam_dir, fn))
                raw_children = meta.get("children") or []
                norm_children = []
                if isinstance(raw_children, list):
                    for ch in raw_children:
                        if isinstance(ch, dict) and ch.get("person_id"):
                            norm_children.append({
                                "person_id": str(ch["person_id"]),
                                "name": str(ch.get("name") or ch["person_id"]),
                            })
                        elif isinstance(ch, str) and ch.strip():
                            norm_children.append({"person_id": ch.strip(), "name": ch.strip()})
                families.append({
                    "id": str(meta.get("id") or fn[:-3]),
                    "husband_id": str(meta.get("husband_id") or "") if meta.get("husband_id") not in (None, "null", "None") else "",
                    "husband_name": str(meta.get("husband_name") or "") if meta.get("husband_name") not in (None, "null", "None") else "",
                    "wife_id": str(meta.get("wife_id") or "") if meta.get("wife_id") not in (None, "null", "None") else "",
                    "wife_name": str(meta.get("wife_name") or "") if meta.get("wife_name") not in (None, "null", "None") else "",
                    "marriage_date": str(meta.get("marriage_date") or "") if meta.get("marriage_date") not in (None, "null", "None") else "",
                    "marriage_place": str(meta.get("marriage_place") or "") if meta.get("marriage_place") not in (None, "null", "None") else "",
                    "children": norm_children,
                })

    # Contradictions
    contras_dir = os.path.join(ws, "04_audit", "contradictions")
    contradictions: list[dict] = []
    if os.path.isdir(contras_dir):
        for fn in sorted(os.listdir(contras_dir)):
            if fn.endswith(".md") and not fn.startswith("_"):
                meta, body = state_graph.parse_md_frontmatter(os.path.join(contras_dir, fn))
                contradictions.append({
                    "id": meta.get("id", fn[:-3]),
                    "severity": meta.get("severity", "MEDIUM"),
                    "line": meta.get("line", ""),
                    "subject": meta.get("subject", ""),
                    "person_id": meta.get("person_id", ""),
                    "attribute": meta.get("attribute", ""),
                    "status": meta.get("status", "open"),
                    "accepted_value": meta.get("accepted_value", ""),
                    "rationale": meta.get("rationale", ""),
                    "human_locked": bool(meta.get("human_locked", False)),
                    "sides": meta.get("sides", []),
                    "analysis": body.strip(),
                })

    # Proof Arguments
    pa_dir = os.path.join(ws, "04_audit", "proof_arguments")
    proof_arguments: list[dict] = []
    if os.path.isdir(pa_dir):
        for fn in sorted(os.listdir(pa_dir)):
            if fn.endswith(".md") and not fn.startswith("_"):
                meta, body = state_graph.parse_md_frontmatter(os.path.join(pa_dir, fn))
                proof_arguments.append({"id": meta.get("id", fn[:-3]), "title": meta.get("title", fn[:-3]), "body": body.strip()})

    # Human Action Packets
    hp_dir = os.path.join(ws, "05_research_log", "human_packets")
    human_packets: list[dict] = []
    if os.path.isdir(hp_dir):
        for fn in sorted(os.listdir(hp_dir)):
            if fn.endswith(".md"):
                with open(os.path.join(hp_dir, fn), "r", encoding="utf-8", errors="replace") as hpf:
                    human_packets.append({"filename": fn, "content": hpf.read()})

    # Thumbs & content-addressed source lookup (hash-first + tombstoned fallback)
    thumb_by_source: dict[str, str] = {}
    thumb_by_hash: dict[str, str] = {}
    source_by_hash: dict[str, dict] = {}
    thumbs_dir = os.path.join(ws, "02_extractions", "thumbs")
    for rec in manifest.get("files", []):
        wp = rec.get("workspace_path") or f"sources/{rec['rel_path']}"
        short = rec.get("sha256", "")[:12]
        cand = f"{short}_p1.jpg"
        if short and os.path.isfile(os.path.join(thumbs_dir, cand)):
            thumb_by_source[wp] = cand
            thumb_by_hash[short] = cand
        if short and (short not in source_by_hash or not rec.get("is_duplicate")):
            source_by_hash[short] = {
                "path": wp,
                "id": rec.get("canonical_id") or rec.get("id", ""),
                "status": "present",
            }

    reg = source_registry.load_registry(ws)
    deleted_files_count = 0
    cited_missing_sources_count = 0
    citations_by_sha = source_registry.collect_citations_by_sha(ws) if reg else {}
    for sha, rrec in reg.get("by_sha256", {}).items():
        arch_st = rrec.get("archive_status", "present")
        if arch_st == "present":
            continue
        deleted_files_count += 1
        if sha in citations_by_sha and any(citations_by_sha[sha].values()):
            cited_missing_sources_count += 1
        short = sha[:12]
        last_path = rrec.get("canonical_path", "")
        cand = f"{short}_p1.jpg"
        if short and os.path.isfile(os.path.join(thumbs_dir, cand)):
            thumb_by_hash[short] = cand
            if last_path and last_path not in thumb_by_source:
                thumb_by_source[last_path] = cand
        source_by_hash[short] = {
            "path": last_path,
            "id": rrec.get("canonical_id", ""),
            "status": "missing_from_sources" if arch_st == "deleted" else "source_modified_reverify",
        }

    # Research inbox from manifest
    research_sources = [
        {
            "id": r.get("research_id") or r["id"],
            "workspace_path": r.get("workspace_path"),
            "review_status": r.get("review_status", "unreviewed"),
            "url": r.get("research_url", ""),
            "status": r.get("status"),
            "sha256": r.get("sha256"),
        }
        for r in manifest.get("files", [])
        if r.get("origin") == "agent_research" and not r.get("is_duplicate")
    ]

    goals_text = ""
    goals_p = os.path.join(ws, "human_input", "goals.md")
    if os.path.isfile(goals_p):
        with open(goals_p, "r", encoding="utf-8", errors="replace") as gf:
            goals_text = gf.read().strip()

    return {
        "goals": goals_text,
        "people": people,
        "families": families,
        "claims": claims,
        "links": links,
        "dna_matches": dna_matches,
        "contradictions": contradictions,
        "proof_arguments": proof_arguments,
        "research_queue": research_queue.get("tickets", []),
        "research_sources": research_sources,
        "search_log": search_log,
        "human_packets": human_packets,
        "decisions": decisions,
        "thumb_by_source": thumb_by_source,
        "thumb_by_hash": thumb_by_hash,
        "source_by_hash": source_by_hash,
        "archive_health": {
            "total_real_files": manifest.get("total_real_files", 0),
            "unique_files": manifest.get("unique_files", 0),
            "exact_duplicates": manifest.get("exact_duplicates", 0),
            "duplicate_groups": manifest.get("duplicate_groups", 0),
            "user_archive_files": manifest.get("user_archive_files", 0),
            "agent_research_files": manifest.get("agent_research_files", 0),
            "status_counts": manifest.get("status_counts", {}),
            "pii_warning_files": manifest.get("pii_warning_files", []),
            "deleted_files_count": deleted_files_count,
            "cited_missing_sources_count": cited_missing_sources_count,
        },
    }


def build_story_site(workspace: str, out_dir: str | None = None, quiet: bool = False) -> dict:
    ws = os.path.abspath(workspace)
    out = os.path.abspath(out_dir or os.path.join(ws, "06_published", "family_story"))
    os.makedirs(out, exist_ok=True)

    bundle = compile_ssot_bundle(ws)
    thumbs_out = os.path.join(out, "thumbs")
    os.makedirs(thumbs_out, exist_ok=True)
    thumbs_src = os.path.join(ws, "02_extractions", "thumbs")
    copied_thumbs = 0
    thumb_files = set(bundle.get("thumb_by_source", {}).values()) | set(bundle.get("thumb_by_hash", {}).values())
    for fname in sorted(thumb_files):
        sp = os.path.join(thumbs_src, fname)
        if os.path.isfile(sp):
            shutil.copy2(sp, os.path.join(thumbs_out, fname))
            copied_thumbs += 1

    for fname in ("index.html", "styles.css", "app.js"):
        src = os.path.join(STORY_UI_DIR, fname)
        if not os.path.isfile(src):
            raise FileNotFoundError(f"Missing story UI asset: {src}")
        shutil.copy2(src, os.path.join(out, fname))
    md_src = os.path.join(SHARED_UI_DIR, "markdown.js")
    if os.path.isfile(md_src):
        shutil.copy2(md_src, os.path.join(out, "markdown.js"))

    with open(os.path.join(out, "data.js"), "w", encoding="utf-8") as f:
        f.write("window.FAMILY_STORY_DATA = " + json.dumps(bundle, ensure_ascii=False) + ";\n")

    pii_files = bundle["archive_health"].get("pii_warning_files", [])
    if pii_files and not quiet:
        print(f"PII WARNING BEFORE SHARING: {len(pii_files)} source file(s) flagged with possible SSN/account numbers.")
    return {"out_dir": out, "people": len(bundle["people"]), "claims": len(bundle["claims"]), "thumbs_copied": copied_thumbs, "pii_warnings": len(pii_files)}


def main():
    parser = argparse.ArgumentParser(description="Build static read-only Family Story & Tree site.")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--out", help="Optional output directory")
    args = parser.parse_args()
    res = build_story_site(args.workspace, args.out)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
