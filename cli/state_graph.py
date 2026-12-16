#!/usr/bin/env python3
"""
Incremental Dependency DAG, Non-Destructive Workspace Init, Decision Replay & Index Dashboards (`gw init`, `gw sync-state`, `gw decision`).
"""
import argparse
import datetime
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gps_math  # noqa: E402
import source_registry  # noqa: E402


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_jsonl(path: str) -> list[dict]:
    if not os.path.isfile(path):
        return []
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for ln in f:
            s = ln.strip()
            if s:
                rows.append(json.loads(s))
    return rows


def write_jsonl(path: str, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def init_workspace(workspace: str) -> dict:
    """Create non-destructive genealogy workspace layout without touching sources/ or overwriting human_input/."""
    ws = os.path.abspath(workspace)
    dirs = [
        "sources",
        "research_sources",
        "human_input",
        "01_catalog/raw_text",
        "02_extractions/by_hash",
        "02_extractions/thumbs",
        "03_knowledge/people",
        "03_knowledge/families",
        "03_knowledge/places",
        "03_knowledge/ledger",
        "04_audit/contradictions",
        "04_audit/weak_claims",
        "04_audit/merge_queue",
        "04_audit/proof_arguments",
        "05_research_log/human_packets",
        "06_published/family_story",
        "06_published/workbench",
    ]
    for d in dirs:
        os.makedirs(os.path.join(ws, d), exist_ok=True)

    created_files = []
    goals_path = os.path.join(ws, "human_input", "goals.md")
    if not os.path.exists(goals_path):
        with open(goals_path, "w", encoding="utf-8") as f:
            f.write("# Research Goals\n\nDescribe the focus person(s), priority family lines, and key questions.\n")
        created_files.append("human_input/goals.md")

    testimony_path = os.path.join(ws, "human_input", "testimony.md")
    if not os.path.exists(testimony_path):
        with open(testimony_path, "w", encoding="utf-8") as f:
            f.write("# Family Testimony\n\nRecord dated first-hand family statements here.\n")
        created_files.append("human_input/testimony.md")

    for rel_empty in [
        "human_input/decisions.jsonl",
        "03_knowledge/ledger/claims.jsonl",
        "03_knowledge/ledger/links.jsonl",
        "03_knowledge/ledger/dna_matches.jsonl",
        "05_research_log/search_log.jsonl",
    ]:
        p = os.path.join(ws, rel_empty)
        if not os.path.exists(p):
            open(p, "w", encoding="utf-8").close()
            created_files.append(rel_empty)

    rq_path = os.path.join(ws, "04_audit", "research_queue.json")
    if not os.path.exists(rq_path):
        with open(rq_path, "w", encoding="utf-8") as f:
            json.dump({"tickets": []}, f, indent=2)
        created_files.append("04_audit/research_queue.json")

    return {"workspace": ws, "created_files": created_files}


def parse_md_frontmatter(path: str) -> tuple[dict, str]:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        txt = f.read()
    if not txt.startswith("---\n"):
        return {}, txt
    end = txt.find("\n---\n", 4)
    if end == -1:
        return {}, txt
    fm_block = txt[4:end]
    body = txt[end + 5 :]
    meta: dict = {}
    for ln in fm_block.splitlines():
        if ":" not in ln or ln.startswith(" ") or ln.startswith("-"):
            continue
        k, v = ln.split(":", 1)
        k = k.strip()
        v = v.strip()
        if v.startswith("{") or v.startswith("["):
            try:
                meta[k] = json.loads(v)
                continue
            except Exception:
                pass
        if v in ("true", "false"):
            meta[k] = (v == "true")
        elif v.startswith('"') and v.endswith('"'):
            try:
                meta[k] = json.loads(v)
            except Exception:
                meta[k] = v.strip('"')
        else:
            meta[k] = v.strip("'")
    return meta, body


def update_md_frontmatter_fields(path: str, updates: dict) -> bool:
    if not os.path.isfile(path):
        return False
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        txt = f.read()
    if not txt.startswith("---\n"):
        return False
    end = txt.find("\n---\n", 4)
    if end == -1:
        return False
    fm_lines = txt[4:end].splitlines()
    body = txt[end + 5 :]
    seen = set()
    new_lines = []
    for ln in fm_lines:
        if ":" in ln and not ln.startswith(" ") and not ln.startswith("-"):
            k = ln.split(":", 1)[0].strip()
            if k in updates:
                v = updates[k]
                val_str = json.dumps(v) if isinstance(v, (bool, list, dict)) else json.dumps(str(v))
                new_lines.append(f"{k}: {val_str}")
                seen.add(k)
                continue
        new_lines.append(ln)
    for k, v in updates.items():
        if k not in seen:
            val_str = json.dumps(v) if isinstance(v, (bool, list, dict)) else json.dumps(str(v))
            new_lines.append(f"{k}: {val_str}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("---\n" + "\n".join(new_lines) + "\n---\n" + body)
    return True


def append_decision(workspace: str, decision: dict) -> dict:
    ws = os.path.abspath(workspace)
    dec_path = os.path.join(ws, "human_input", "decisions.jsonl")
    os.makedirs(os.path.dirname(dec_path), exist_ok=True)
    row = dict(decision)
    row.setdefault("ts", utc_now())
    with open(dec_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def replay_decisions(workspace: str) -> dict:
    """Deterministically apply all human_input/decisions.jsonl events onto canonical state."""
    ws = os.path.abspath(workspace)
    dec_path = os.path.join(ws, "human_input", "decisions.jsonl")
    decisions = read_jsonl(dec_path)

    claims_path = os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl")
    links_path = os.path.join(ws, "03_knowledge", "ledger", "links.jsonl")
    dedup_path = os.path.join(ws, "01_catalog", "dedup_groups.json")
    manifest_path = os.path.join(ws, "01_catalog", "manifest.json")
    contras_dir = os.path.join(ws, "04_audit", "contradictions")
    by_hash_dir = os.path.join(ws, "02_extractions", "by_hash")

    claims = read_jsonl(claims_path)
    links = read_jsonl(links_path)
    dedup_groups = {}
    if os.path.isfile(dedup_path):
        with open(dedup_path, "r", encoding="utf-8") as df:
            dedup_groups = json.load(df).get("groups", {})

    res_status_map: dict[str, str] = {}
    applied = 0

    for d in decisions:
        act = d.get("action")
        if act == "adjudicate_contradiction":
            tid = d.get("target_id", "")
            val = d.get("accepted_value", "")
            rat = d.get("rationale", "")
            lock = bool(d.get("lock", True))
            if os.path.isdir(contras_dir):
                for fn in os.listdir(contras_dir):
                    if fn.endswith(".md") and (fn == f"{tid}.md" or fn.startswith(f"{tid}_")):
                        update_md_frontmatter_fields(
                            os.path.join(contras_dir, fn),
                            {
                                "status": "resolved",
                                "accepted_value": val,
                                "rationale": rat,
                                "human_locked": lock,
                            },
                        )
            for cl in claims:
                if tid and (tid in cl.get("contradiction_ids", []) or cl.get("contradiction_id") == tid):
                    if val:
                        cl["value"] = val
                    cl["human_locked"] = lock
                    cl["penalties"] = 0
            applied += 1

        elif act == "review_research_source":
            rid = d.get("target_id", "")
            st = d.get("status", "accepted")
            if rid and st in ("accepted", "quarantined", "unreviewed"):
                res_status_map[rid] = st
                prov_path = os.path.join(ws, "research_sources", rid, "provenance.yaml")
                if os.path.isfile(prov_path):
                    with open(prov_path, "r", encoding="utf-8") as pf:
                        lines = pf.read().splitlines()
                    new_lines = [
                        f"review_status: {st}" if ln.startswith("review_status:") else ln
                        for ln in lines
                    ]
                    with open(prov_path, "w", encoding="utf-8") as pf:
                        pf.write("\n".join(new_lines) + "\n")
            applied += 1

        elif act == "resolve_merge":
            pair = sorted(d.get("pair", []))
            decision = d.get("decision", "merge")
            canon_id = d.get("canonical_id", pair[0] if pair else "")
            for lk in links:
                if lk.get("rel_type") == "possible_same_as":
                    lp = sorted([lk.get("from_id", ""), lk.get("to_id", "")])
                    if pair and lp == pair:
                        lk["resolution"] = decision
                        lk["canonical_id"] = canon_id
                        lk["human_locked"] = True
            applied += 1

        elif act == "lock_claim":
            cid = d.get("target_id", "")
            locked = bool(d.get("locked", True))
            for cl in claims:
                if cl.get("id") == cid:
                    cl["human_locked"] = locked
            applied += 1

    # Propagate research source review_status to manifest, extraction cache, and claims
    if res_status_map:
        if os.path.isfile(manifest_path):
            with open(manifest_path, "r", encoding="utf-8") as mf:
                man = json.load(mf)
            changed = False
            for r in man.get("files", []):
                rid = r.get("research_id")
                if rid in res_status_map and r.get("review_status") != res_status_map[rid]:
                    r["review_status"] = res_status_map[rid]
                    changed = True
            if changed:
                with open(manifest_path, "w", encoding="utf-8") as mf:
                    json.dump(man, mf, indent=2)

        if os.path.isdir(by_hash_dir):
            for fn in os.listdir(by_hash_dir):
                if fn.endswith(".md"):
                    p = os.path.join(by_hash_dir, fn)
                    meta, _ = parse_md_frontmatter(p)
                    cid = meta.get("canonical_source_id", "")
                    if cid in res_status_map and meta.get("review_status") != res_status_map[cid]:
                        update_md_frontmatter_fields(p, {"review_status": res_status_map[cid]})

    # Recompute GPS math for claims affected by research source reviews or adjudications
    for cl in claims:
        ev_changed = False
        for ev in cl.get("evidence", []):
            sid = ev.get("source_id", "")
            sp = ev.get("source_path", "")
            rid = sid if sid.startswith("RES-") else ""
            if not rid and sp.startswith("research_sources/"):
                parts = sp.split("/")
                if len(parts) >= 2:
                    rid = parts[1]
            if rid in res_status_map and ev.get("review_status") != res_status_map[rid]:
                ev["review_status"] = res_status_map[rid]
                ev_changed = True

        if "base_score" in cl and (ev_changed or not cl.get("human_locked")):
            ind_cnt, _ = gps_math.count_independent_sources(cl.get("evidence", []), dedup_groups)
            cl["independent_source_count"] = ind_cnt
            if ind_cnt == 0:
                cl["score"] = 0
                cl["tier"] = gps_math.expected_tier(0)
                cl["corroboration_bonus"] = 0
                cl["score_breakdown"] = "All supporting sources quarantined or absent = 0"
            else:
                calc = gps_math.compute_gps_score(
                    base=int(cl["base_score"]),
                    indirect=int(cl.get("indirect_penalty", 0)),
                    independent_sources=ind_cnt,
                    provenance=int(cl.get("provenance_bonus", 0)),
                    precision=int(cl.get("precision_bonus", 0)),
                    penalties=int(cl.get("penalties", 0)),
                    dna_corroborated=bool(cl.get("dna_corroborated", False)),
                )
                cl["corroboration_bonus"] = calc["corroboration_bonus"]
                cl["score"] = calc["score"]
                cl["tier"] = calc["tier"]
                cl["score_breakdown"] = calc["breakdown"]

    if os.path.isfile(claims_path):
        write_jsonl(claims_path, claims)
    if os.path.isfile(links_path):
        write_jsonl(links_path, links)

    return {"decisions_applied": applied, "research_statuses": res_status_map, "claims_total": len(claims)}


def regenerate_dashboards(workspace: str) -> dict:
    """Regenerate readable Markdown index dashboards from canonical SSoT."""
    ws = os.path.abspath(workspace)
    claims = read_jsonl(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"))
    links = read_jsonl(os.path.join(ws, "03_knowledge", "ledger", "links.jsonl"))
    dna_matches = read_jsonl(os.path.join(ws, "03_knowledge", "ledger", "dna_matches.jsonl"))

    # People inventory
    people_dir = os.path.join(ws, "03_knowledge", "people")
    people = []
    if os.path.isdir(people_dir):
        for fn in sorted(os.listdir(people_dir)):
            if fn.endswith(".md") and not fn.startswith("_"):
                meta, _ = parse_md_frontmatter(os.path.join(people_dir, fn))
                people.append({"file": fn, **meta})

    # Contradictions inventory
    contras_dir = os.path.join(ws, "04_audit", "contradictions")
    contras = []
    if os.path.isdir(contras_dir):
        for fn in sorted(os.listdir(contras_dir)):
            if fn.endswith(".md") and not fn.startswith("_"):
                meta, _ = parse_md_frontmatter(os.path.join(contras_dir, fn))
                contras.append({"file": fn, **meta})

    # 1. 03_knowledge/_index.md
    k_lines = [
        "# Knowledge Wiki Index",
        "",
        f"- **People:** {len(people)} | **Claims:** {len(claims)} | **Graph Links:** {len(links)} | **DNA Matches:** {len(dna_matches)}",
        "",
        "## People Directory",
        "| ID | Name | Lifespan | Branch | File |",
        "|---|---|---|---|---|",
    ]
    for p in people:
        life = f"{p.get('birth_year', '?')}–{p.get('death_year', '?')}"
        k_lines.append(f"| {p.get('id', '?')} | {p.get('name', p['file'])} | {life} | {p.get('lineage_branch', '')} | [{p['file']}](./people/{p['file']}) |")
    with open(os.path.join(ws, "03_knowledge", "_index.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(k_lines) + "\n")

    # 2. 04_audit/contradictions/_index.md
    c_lines = [
        "# Contradictions Dashboard",
        "",
        "| ID | Severity | Subject | Attribute | Status | Accepted Value | File |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in contras:
        c_lines.append(
            f"| {c.get('id', '?')} | {c.get('severity', '?')} | {c.get('subject', '')} | "
            f"{c.get('attribute', '')} | {c.get('status', 'open')} | {c.get('accepted_value', '')} | [{c['file']}](./{c['file']}) |"
        )
    os.makedirs(contras_dir, exist_ok=True)
    with open(os.path.join(contras_dir, "_index.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(c_lines) + "\n")

    # 3. 04_audit/weak_claims/_index.md
    weak = sorted([cl for cl in claims if int(cl.get("score", 0)) < 65], key=lambda x: int(x.get("score", 0)))
    w_lines = [
        "# Weak Claims & Brick Walls (< 65 GPS)",
        "",
        "| Claim ID | Score | Tier | Subject | Claim Type | Weaknesses | Recommended Action |",
        "|---|---:|---|---|---|---|---|",
    ]
    for cl in weak:
        w_lines.append(
            f"| {cl.get('id')} | {cl.get('score')} | {cl.get('tier')} | {cl.get('subject', '')} | "
            f"{cl.get('claim_type', '')} | {(cl.get('weaknesses') or '').replace('|', '/')} | {(cl.get('recommended_action') or '').replace('|', '/')} |"
        )
    os.makedirs(os.path.join(ws, "04_audit", "weak_claims"), exist_ok=True)
    with open(os.path.join(ws, "04_audit", "weak_claims", "_index.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(w_lines) + "\n")

    # 4. 04_audit/merge_queue/_index.md
    merges = [lk for lk in links if lk.get("rel_type") == "possible_same_as" and not lk.get("resolution")]
    m_lines = [
        "# Borderline Entity Merge Queue",
        "",
        "| Link ID | Person A | Person B | Confidence | Notes |",
        "|---|---|---|---|---|",
    ]
    for lk in merges:
        m_lines.append(
            f"| {lk.get('id')} | {lk.get('from_id')} | {lk.get('to_id')} | {lk.get('confidence', 'BORDERLINE')} | {(lk.get('notes') or '').replace('|', '/')} |"
        )
    os.makedirs(os.path.join(ws, "04_audit", "merge_queue"), exist_ok=True)
    with open(os.path.join(ws, "04_audit", "merge_queue", "_index.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(m_lines) + "\n")

    return {"people": len(people), "claims": len(claims), "weak_claims": len(weak), "contradictions": len(contras), "pending_merges": len(merges)}


def compute_state(workspace: str) -> dict:
    """Build 01_catalog/state.json dependency DAG and dirty set."""
    ws = os.path.abspath(workspace)
    manifest_path = os.path.join(ws, "01_catalog", "manifest.json")
    state_path = os.path.join(ws, "01_catalog", "state.json")
    by_hash_dir = os.path.join(ws, "02_extractions", "by_hash")

    prev_state = {}
    if os.path.isfile(state_path):
        with open(state_path, "r", encoding="utf-8") as sf:
            prev_state = json.load(sf)
    prev_hashes = set(prev_state.get("known_hashes", []))

    manifest = {"files": []}
    if os.path.isfile(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as mf:
            manifest = json.load(mf)

    current_hashes = set()
    hash_to_sources: dict[str, list[str]] = {}
    for rec in manifest.get("files", []):
        h = rec["sha256"]
        current_hashes.add(h)
        hash_to_sources.setdefault(h, []).append(rec.get("workspace_path") or f"sources/{rec['rel_path']}")

    cached_hashes = set()
    if os.path.isdir(by_hash_dir):
        for fn in os.listdir(by_hash_dir):
            if fn.endswith(".md"):
                cached_hashes.add(fn[:-3])

    claims = read_jsonl(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"))
    hash_to_people: dict[str, list[str]] = {}
    person_to_claims: dict[str, list[str]] = {}
    for cl in claims:
        pid = cl.get("person_id", "")
        cid = cl.get("id", "")
        if pid and cid:
            person_to_claims.setdefault(pid, []).append(cid)
        for ev in cl.get("evidence", []):
            sh = ev.get("sha256", "")
            if sh and pid:
                hash_to_people.setdefault(sh, [])
                if pid not in hash_to_people[sh]:
                    hash_to_people[sh].append(pid)

    citations_by_sha = source_registry.collect_citations_by_sha(ws)
    tomb_shas, _, _ = source_registry.get_tombstoned_info(ws)
    missing_source_hashes = sorted(tomb_shas)
    cited_missing_hashes = sorted(
        sh for sh in tomb_shas if sh in citations_by_sha and any(citations_by_sha[sh].values())
    )

    added_hashes = current_hashes - prev_hashes
    removed_hashes = prev_hashes - current_hashes
    dirty_hashes = sorted(added_hashes)
    dirty_people_set = set()
    for h in added_hashes | removed_hashes:
        dirty_people_set.update(hash_to_people.get(h, []))
        if h in citations_by_sha:
            dirty_people_set.update(citations_by_sha[h].get("people", []))
    dirty_people = sorted(dirty_people_set)

    state = {
        "updated_at": utc_now(),
        "known_hashes": sorted(current_hashes),
        "cached_short_hashes": sorted(cached_hashes),
        "uncached_unique_hashes": sorted({h[:12] for h in current_hashes} - cached_hashes),
        "dirty_hashes": dirty_hashes,
        "dirty_people": dirty_people,
        "missing_source_hashes": missing_source_hashes,
        "cited_missing_hashes": cited_missing_hashes,
        "hash_to_people": hash_to_people,
        "person_to_claims": person_to_claims,
    }
    source_registry.atomic_write_json(state_path, state)
    return state


def sync_state(workspace: str) -> dict:
    replay_res = replay_decisions(workspace)
    dash_res = regenerate_dashboards(workspace)
    state_res = compute_state(workspace)
    return {
        "replay": replay_res,
        "dashboards": dash_res,
        "dirty_hashes": len(state_res["dirty_hashes"]),
        "uncached_unique_hashes": len(state_res["uncached_unique_hashes"]),
    }


def main():
    parser = argparse.ArgumentParser(description="Workspace init, state DAG sync & decision replay.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init")
    p_init.add_argument("--workspace", required=True)

    p_sync = sub.add_parser("sync-state")
    p_sync.add_argument("--workspace", required=True)

    p_dec = sub.add_parser("decision")
    p_dec.add_argument("--workspace", required=True)
    p_dec.add_argument("--json", required=True, help="JSON string of decision object")

    args = parser.parse_args()
    if args.cmd == "init":
        print(json.dumps(init_workspace(args.workspace), indent=2))
    elif args.cmd == "sync-state":
        print(json.dumps(sync_state(args.workspace), indent=2))
    elif args.cmd == "decision":
        dec = json.loads(args.json)
        row = append_decision(args.workspace, dec)
        sync_res = sync_state(args.workspace)
        print(json.dumps({"recorded": row, "sync": sync_res}, indent=2))


if __name__ == "__main__":
    main()
