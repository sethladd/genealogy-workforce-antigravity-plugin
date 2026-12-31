#!/usr/bin/env python3
"""
Anti-Duplication Research Log & Quarantined Research Artifact Intake (`gw log-search`, `gw add-research-source`).
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_query(q: str) -> str:
    return re.sub(r"\s+", " ", (q or "").strip().lower())


def check_search_log(workspace: str, person_id: str, repository: str, query: str) -> list[dict]:
    """Return prior log entries matching the same person/repository/normalized query."""
    log_path = os.path.join(workspace, "05_research_log", "search_log.jsonl")
    if not os.path.isfile(log_path):
        return []
    nq = normalize_query(query)
    nrepo = normalize_query(repository)
    hits = []
    with open(log_path, "r", encoding="utf-8") as f:
        for ln in f:
            s = ln.strip()
            if not s:
                continue
            row = json.loads(s)
            if (
                row.get("person_id", "") == person_id
                and normalize_query(row.get("repository", "")) == nrepo
                and normalize_query(row.get("query", "")) == nq
            ):
                hits.append(row)
    return hits


def append_search_log(
    workspace: str,
    ticket_id: str,
    person_id: str,
    repository: str,
    query: str,
    result: str,
    notes: str = "",
    new_clue_key: str = "",
    force: bool = False,
) -> dict:
    prior = check_search_log(workspace, person_id, repository, query)
    if prior and not force and not new_clue_key:
        last = prior[-1]
        raise RuntimeError(
            f"DUPLICATE SEARCH BLOCKED: Already searched '{query}' at '{repository}' for {person_id} "
            f"(last result={last.get('result')} on {last.get('ts')}). Supply --new-clue-key or --force to re-query."
        )
    log_dir = os.path.join(workspace, "05_research_log")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "search_log.jsonl")
    entry = {
        "ts": utc_now(),
        "ticket_id": ticket_id,
        "person_id": person_id,
        "repository": repository,
        "query": query,
        "result": result,
        "new_clue_key": new_clue_key,
        "notes": notes,
    }
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def next_research_id(research_root: str) -> str:
    year = datetime.datetime.now(datetime.timezone.utc).year
    prefix = f"RES-{year}-"
    max_num = 0
    if os.path.isdir(research_root):
        for dn in os.listdir(research_root):
            m = re.match(rf"^RES-(\d{{4}})-(\d+)$", dn)
            if m:
                max_num = max(max_num, int(m.group(2)))
    return f"{prefix}{max_num + 1:04d}"


def add_research_source(
    workspace: str,
    artifact_path: str,
    url: str,
    repository: str,
    citation: str,
    source_layer: str = "original",
    info_layer: str = "primary",
    target_ticket: str = "",
    person_id: str = "",
    notes: str = "",
) -> dict:
    src_abs = os.path.abspath(artifact_path)
    if not os.path.isfile(src_abs):
        raise FileNotFoundError(f"Artifact file not found: {src_abs}")

    # Guard: never allow modifying or copying paths inside sources/ in place
    sources_dir = os.path.abspath(os.path.join(workspace, "sources"))
    if src_abs.startswith(sources_dir + os.sep):
        raise ValueError("Refusing to intake a file directly from sources/ as agent_research.")

    research_root = os.path.join(workspace, "research_sources")
    os.makedirs(research_root, exist_ok=True)
    res_id = next_research_id(research_root)
    res_dir = os.path.join(research_root, res_id)
    os.makedirs(res_dir, exist_ok=True)

    ext = os.path.splitext(src_abs)[1] or ".bin"
    dest_name = f"artifact{ext}"
    dest_path = os.path.join(res_dir, dest_name)
    shutil.copy2(src_abs, dest_path)
    digest = sha256_file(dest_path)
    captured_at = utc_now()

    prov_lines = [
        f"id: {json.dumps(res_id)}",
        f"target_ticket: {json.dumps(target_ticket)}",
        f"person_id: {json.dumps(person_id)}",
        f"captured_at: {json.dumps(captured_at)}",
        f"artifact_filename: {json.dumps(dest_name)}",
        f"sha256: {json.dumps(digest)}",
        "origin: agent_research",
        "review_status: unreviewed",
        f"url: {json.dumps(url)}",
        f"repository: {json.dumps(repository)}",
        f"citation: {json.dumps(citation)}",
        f"source_layer: {json.dumps(source_layer)}",
        f"info_layer: {json.dumps(info_layer)}",
        f"notes: {json.dumps(notes)}",
        "",
    ]
    prov_path = os.path.join(res_dir, "provenance.yaml")
    with open(prov_path, "w", encoding="utf-8") as pf:
        pf.write("\n".join(prov_lines))

    if target_ticket or person_id:
        append_search_log(
            workspace=workspace,
            ticket_id=target_ticket or "UNASSIGNED",
            person_id=person_id or "UNASSIGNED",
            repository=repository,
            query=url or citation,
            result="HIT",
            notes=f"Captured {res_id}: {notes}",
            force=True,
        )

    return {
        "id": res_id,
        "workspace_path": f"research_sources/{res_id}/{dest_name}",
        "provenance_path": f"research_sources/{res_id}/provenance.yaml",
        "sha256": digest,
        "origin": "agent_research",
        "review_status": "unreviewed",
    }


def append_critic_review(
    workspace: str,
    score: float,
    blockers: int,
    majors: int = 0,
    minors: int = 0,
    summary: str = "",
    reviewer: str = "gw-blind-critic",
) -> dict:
    """Append an Independent Blind Critic review result to 04_audit/blind_critic_reviews.jsonl."""
    score_f = round(float(score), 2)
    if not (0.0 <= score_f <= 10.0):
        raise ValueError(f"Score must be between 0.0 and 10.0 (got {score})")
    b_int = int(blockers)
    maj_int = int(majors)
    min_int = int(minors)
    if b_int < 0 or maj_int < 0 or min_int < 0:
        raise ValueError("Finding counts must be non-negative integers.")

    ws = os.path.abspath(workspace)
    report_path = os.path.join(ws, "06_published", "AUDIT_REPORT.md")
    report_sha = sha256_file(report_path) if os.path.isfile(report_path) else ""

    audit_dir = os.path.join(ws, "04_audit")
    os.makedirs(audit_dir, exist_ok=True)
    log_path = os.path.join(audit_dir, "blind_critic_reviews.jsonl")
    entry = {
        "ts": utc_now(),
        "reviewer": (reviewer or "gw-blind-critic").strip(),
        "score": score_f,
        "blockers": b_int,
        "majors": maj_int,
        "minors": min_int,
        "passed": bool(score_f >= 9.0 and b_int == 0),
        "report_sha256": report_sha,
        "summary": (summary or "").strip(),
    }
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def main():
    parser = argparse.ArgumentParser(description="Research log & quarantined research_sources vault helpers.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_log = sub.add_parser("log-search", help="Check or append to 05_research_log/search_log.jsonl")
    p_log.add_argument("--workspace", required=True)
    p_log.add_argument("--check", action="store_true", help="Only check for prior identical search without appending")
    p_log.add_argument("--ticket-id", default="")
    p_log.add_argument("--person-id", required=True)
    p_log.add_argument("--repository", required=True)
    p_log.add_argument("--query", required=True)
    p_log.add_argument("--result", choices=["HIT", "NIL", "PAYWALL", "AUTH_NEEDED"], default="NIL")
    p_log.add_argument("--notes", default="")
    p_log.add_argument("--new-clue-key", default="")
    p_log.add_argument("--force", action="store_true")

    p_add = sub.add_parser("add-research-source", help="Capture external artifact into research_sources/RES-YYYY-NNNN/")
    p_add.add_argument("--workspace", required=True)
    p_add.add_argument("--artifact", required=True)
    p_add.add_argument("--url", default="")
    p_add.add_argument("--repository", required=True)
    p_add.add_argument("--citation", required=True)
    p_add.add_argument("--source-layer", choices=["original", "derivative", "authored"], default="original")
    p_add.add_argument("--info-layer", choices=["primary", "secondary", "primary_mixed", "indeterminate"], default="primary")
    p_add.add_argument("--ticket-id", default="")
    p_add.add_argument("--person-id", default="")
    p_add.add_argument("--notes", default="")

    p_critic = sub.add_parser("log-critic", help="Record an Independent Blind Critic review in 04_audit/blind_critic_reviews.jsonl")
    p_critic.add_argument("--workspace", required=True)
    p_critic.add_argument("--score", type=float, required=True, help="Score out of 10.0 (PASS >= 9.0)")
    p_critic.add_argument("--blockers", type=int, required=True, help="Count of BLOCKER findings (PASS == 0)")
    p_critic.add_argument("--majors", type=int, default=0, help="Count of MAJOR findings")
    p_critic.add_argument("--minors", type=int, default=0, help="Count of MINOR findings")
    p_critic.add_argument("--summary", default="", help="Brief summary of review findings")
    p_critic.add_argument("--reviewer", default="gw-blind-critic")

    args = parser.parse_args()
    ws = os.path.abspath(args.workspace)

    if args.cmd == "log-search":
        if args.check:
            prior = check_search_log(ws, args.person_id, args.repository, args.query)
            print(json.dumps({"already_searched": bool(prior), "prior_entries": prior}, indent=2))
            return
        try:
            row = append_search_log(
                ws, args.ticket_id, args.person_id, args.repository, args.query,
                args.result, args.notes, args.new_clue_key, args.force
            )
            print(json.dumps(row, indent=2))
        except RuntimeError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            sys.exit(2)

    elif args.cmd == "add-research-source":
        res = add_research_source(
            ws, args.artifact, args.url, args.repository, args.citation,
            args.source_layer, args.info_layer, args.ticket_id, args.person_id, args.notes
        )
        print(json.dumps(res, indent=2))

    elif args.cmd == "log-critic":
        res = append_critic_review(
            ws, args.score, args.blockers, args.majors, args.minors, args.summary, args.reviewer
        )
        print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
