#!/usr/bin/env python3
"""
Deterministic Workflow State Engine for the Genealogy Workforce Workbench.

Computes a clear, plain-English view of where a genealogy workspace currently sits
across the 6 stages of the Genealogy Workforce pipeline, along with prioritized,
actionable next steps (live local actions, review views, and ready-to-copy agent prompts).
"""
from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import research_io  # noqa: E402
import state_graph  # noqa: E402
import verify  # noqa: E402


def _iso_mtime(path: str) -> str | None:
    try:
        ts = os.path.getmtime(path)
        return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return None


def _read_json(path: str, default):
    if not os.path.isfile(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _parse_simple_yaml(path: str) -> dict:
    """Parse flat key: value YAML provenance files without external dependencies."""
    if not os.path.isfile(path):
        return {}
    out: dict = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for ln in f:
                s = ln.strip()
                if not s or s.startswith("#") or ":" not in s:
                    continue
                k, v = s.split(":", 1)
                k = k.strip()
                v = v.strip()
                if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                    try:
                        v = json.loads(v) if v.startswith('"') else v[1:-1]
                    except Exception:
                        v = v[1:-1]
                out[k] = v
    except OSError:
        pass
    return out


def _extract_focus_person(goals_text: str) -> str:
    if not goals_text:
        return ""
    m = re.search(r"\*\*Focus Person:\*\*\s*(.+)", goals_text)
    if m:
        return m.group(1).strip().strip("*").strip()
    return ""


def _humanize_workspace_name(ws: str, focus_person: str) -> str:
    if focus_person:
        return f"{focus_person} Family Archive"
    base = os.path.basename(os.path.abspath(ws))
    return re.sub(r"[_-]+", " ", base).strip().title() or "Genealogy Archive"


def run_verify_structured(workspace: str) -> dict:
    """Run verify_workspace and capture structured results without mutating files."""
    ws = os.path.abspath(workspace)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = verify.verify_workspace(ws)
        raw = buf.getvalue()
    except Exception as exc:
        return {
            "passed": False,
            "returncode": 1,
            "errors": [f"Verification check failed to run: {exc}"],
            "warnings": [],
            "pii_warnings": [],
            "summary_line": "",
            "raw_output": str(exc),
            "checked_at": state_graph.utc_now(),
        }

    errors: list[str] = []
    warnings: list[str] = []
    pii_warnings: list[str] = []
    summary_line = ""

    for ln in raw.splitlines():
        s = ln.strip()
        if s.startswith("Report citations verified:"):
            summary_line = s
        elif s.startswith("ERROR:"):
            errors.append(s[len("ERROR:"):].strip())
        elif s.startswith("WARN:"):
            warnings.append(s[len("WARN:"):].strip())
        elif s.startswith("PII:"):
            pii_warnings.append(s[len("PII:"):].strip())

    return {
        "passed": rc == 0,
        "returncode": rc,
        "errors": errors,
        "warnings": warnings,
        "pii_warnings": pii_warnings,
        "summary_line": summary_line,
        "raw_output": raw.strip(),
        "checked_at": state_graph.utc_now(),
    }


def enrich_research_sources(workspace: str, research_sources: list[dict], people_by_id: dict[str, dict]) -> list[dict]:
    """Attach provenance.yaml details (repository, citation, notes, ticket, person name) to research sources."""
    ws = os.path.abspath(workspace)
    enriched: list[dict] = []
    for item in research_sources:
        row = dict(item)
        rid = row.get("id", "")
        prov = _parse_simple_yaml(os.path.join(ws, "research_sources", rid, "provenance.yaml"))
        if prov:
            row["repository"] = prov.get("repository", "")
            row["citation"] = prov.get("citation", "")
            row["notes"] = prov.get("notes", "")
            row["target_ticket"] = prov.get("target_ticket", "")
            row["person_id"] = prov.get("person_id", "")
            row["captured_at"] = prov.get("captured_at", "")
            row["source_layer"] = prov.get("source_layer", "")
            row["info_layer"] = prov.get("info_layer", "")
            if not row.get("url") and prov.get("url"):
                row["url"] = prov["url"]
            pid = row.get("person_id", "")
            if pid and pid in people_by_id:
                row["person_name"] = people_by_id[pid].get("name", pid)
        enriched.append(row)
    return enriched


def _detect_synthesis_and_publish_gaps(
    ws: str,
    people: list[dict],
    claims: list[dict],
    links: list[dict],
    proof_arguments: list[dict],
    contradictions: list[dict],
    accepted_rs: list[dict],
) -> tuple[list[str], list[dict], list[str]]:
    """Detect accepted sources not yet synthesized, locked merges not yet consolidated, and stale published files."""
    res_id_re = re.compile(r"\bRES-\d{4}-\d{4}\b")
    referenced_rs: set[str] = set()

    for cl in claims:
        for ev in cl.get("evidence") or []:
            sid = str(ev.get("source_id") or "")
            sp = str(ev.get("source_path") or "")
            if sid.startswith("RES-"):
                referenced_rs.add(sid)
            elif sp.startswith("research_sources/"):
                parts = sp.split("/")
                if len(parts) >= 2 and parts[1].startswith("RES-"):
                    referenced_rs.add(parts[1])

    for item in people + proof_arguments + contradictions:
        blob = " ".join(
            str(item.get(k) or "")
            for k in ("body", "summary", "rationale", "notes", "evidence", "sources")
        )
        if "RES-" in blob:
            referenced_rs.update(res_id_re.findall(blob))

    fam_dir = os.path.join(ws, "03_knowledge", "families")
    if os.path.isdir(fam_dir):
        for fn in os.listdir(fam_dir):
            if fn.endswith(".md") and not fn.startswith("_"):
                try:
                    with open(os.path.join(fam_dir, fn), "r", encoding="utf-8", errors="replace") as ff:
                        txt = ff.read()
                    if "RES-" in txt:
                        referenced_rs.update(res_id_re.findall(txt))
                except OSError:
                    pass

    unsynthesized_accepted = sorted(
        str(r.get("id"))
        for r in accepted_rs
        if r.get("id") and str(r.get("id")) not in referenced_rs
    )

    people_ids = {str(p.get("id")) for p in people if p.get("id")}
    claim_person_ids = {str(cl.get("person_id")) for cl in claims if cl.get("person_id")}
    active_link_person_ids: set[str] = set()
    for lk in links:
        if lk.get("rel_type") != "possible_same_as":
            if lk.get("from_id"):
                active_link_person_ids.add(str(lk["from_id"]))
            if lk.get("to_id"):
                active_link_person_ids.add(str(lk["to_id"]))

    unconsolidated_merges: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()
    for lk in links:
        if lk.get("rel_type") == "possible_same_as" and lk.get("resolution") == "merge":
            from_id = str(lk.get("from_id") or "")
            to_id = str(lk.get("to_id") or "")
            canon = str(lk.get("canonical_id") or from_id)
            retired = to_id if from_id == canon else from_id
            if (
                retired
                and canon
                and retired != canon
                and (retired, canon) not in seen_pairs
                and (retired in people_ids or retired in claim_person_ids or retired in active_link_person_ids)
            ):
                seen_pairs.add((retired, canon))
                unconsolidated_merges.append({
                    "retired_id": retired,
                    "canonical_id": canon,
                    "link_id": str(lk.get("id") or ""),
                })

    latest_ssot = verify._latest_ssot_mtime(ws)
    dec_path = os.path.join(ws, "human_input", "decisions.jsonl")
    if os.path.isfile(dec_path):
        try:
            latest_ssot = max(latest_ssot, os.path.getmtime(dec_path))
        except OSError:
            pass

    stale_published: list[str] = []
    if latest_ssot > 0:
        for rel_pub in (
            "06_published/family_story/data.js",
            "06_published/family_tree.ged",
            "06_published/AUDIT_REPORT.md",
        ):
            pub_p = os.path.join(ws, rel_pub)
            try:
                if os.path.isfile(pub_p) and (latest_ssot - os.path.getmtime(pub_p)) > 2.0:
                    stale_published.append(rel_pub)
            except OSError:
                pass

    return unsynthesized_accepted, unconsolidated_merges, stale_published


def _detect_critic_status(workspace: str, latest_ssot_mtime: float, report_path: str) -> dict:
    """Read 04_audit/blind_critic_reviews.jsonl and determine latest Blind Critic pass & freshness."""
    ws = os.path.abspath(workspace)
    log_path = os.path.join(ws, "04_audit", "blind_critic_reviews.jsonl")
    reviews = state_graph.read_jsonl(log_path)
    if not reviews:
        return {
            "has_review": False,
            "latest": None,
            "passed": False,
            "stale": False,
            "review_count": 0,
        }
    latest = reviews[-1]
    score = float(latest.get("score") or 0.0)
    blockers = int(latest.get("blockers") or 0)
    passed = bool(latest.get("passed", score >= 9.0 and blockers == 0))

    stale = False
    rep_sha = latest.get("report_sha256") or ""
    if rep_sha and os.path.isfile(report_path):
        try:
            if research_io.sha256_file(report_path) != rep_sha:
                stale = True
        except OSError:
            pass

    ts_str = latest.get("ts") or ""
    if ts_str:
        try:
            dt = datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            rev_mtime = dt.timestamp()
            ref_mtime = latest_ssot_mtime
            if os.path.isfile(report_path):
                ref_mtime = max(ref_mtime, os.path.getmtime(report_path))
            if ref_mtime - rev_mtime > 5.0:
                stale = True
        except Exception:
            pass

    return {
        "has_review": True,
        "latest": latest,
        "passed": passed,
        "stale": stale,
        "review_count": len(reviews),
    }


def _detect_story_deploy(workspace: str, latest_ssot_mtime: float) -> dict:
    """Detect public Family Story hosting/deploy configuration and freshness."""
    ws = os.path.abspath(workspace)
    deploy_script = os.path.join(ws, "scripts", "build_family_story_site.py")
    firebase_json = os.path.join(ws, "firebase.json")
    firebaserc = os.path.join(ws, ".firebaserc")

    has_deploy_script = os.path.isfile(deploy_script)
    has_firebase = os.path.isfile(firebase_json)

    project_id = ""
    if os.path.isfile(firebaserc):
        rc_data = _read_json(firebaserc, {})
        if isinstance(rc_data, dict):
            projects = rc_data.get("projects") or {}
            if isinstance(projects, dict):
                project_id = str(projects.get("default") or "").strip()

    live_url = f"https://{project_id}.web.app" if project_id else ""

    last_deploy_mtime = 0.0
    fb_cache_dir = os.path.join(ws, ".firebase")
    if os.path.isdir(fb_cache_dir):
        try:
            for fn in os.listdir(fb_cache_dir):
                if fn.startswith("hosting.") and fn.endswith(".cache"):
                    last_deploy_mtime = max(last_deploy_mtime, os.path.getmtime(os.path.join(fb_cache_dir, fn)))
        except OSError:
            pass

    last_deployed_at = (
        datetime.datetime.fromtimestamp(last_deploy_mtime, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if last_deploy_mtime > 0
        else None
    )

    latest_local_mtime = latest_ssot_mtime
    for rel_p in (
        "06_published/family_story/data.js",
        "06_published/family_story/index.html",
        "06_published/family_story_site/data.js",
    ):
        fp = os.path.join(ws, rel_p)
        try:
            if os.path.isfile(fp):
                latest_local_mtime = max(latest_local_mtime, os.path.getmtime(fp))
        except OSError:
            pass

    configured = has_deploy_script or has_firebase
    deploy_stale = bool(
        configured
        and latest_local_mtime > 0
        and (last_deploy_mtime <= 0 or (latest_local_mtime - last_deploy_mtime) > 2.0)
    )

    return {
        "configured": configured,
        "has_deploy_script": has_deploy_script,
        "has_firebase": has_firebase,
        "project_id": project_id,
        "live_url": live_url,
        "last_deployed_at": last_deployed_at,
        "deploy_stale": deploy_stale,
    }


def compute_workflow_status(workspace: str, bundle: dict, include_verify: bool = True) -> dict:
    """Compute full 6-stage workflow state, current focus diagnosis, and prioritized next actions."""
    ws = os.path.abspath(workspace)
    gw_cli = os.path.join(SCRIPT_DIR, "gw.py")

    state_json = _read_json(os.path.join(ws, "01_catalog", "state.json"), {})
    media_queue = _read_json(os.path.join(ws, "01_catalog", "media_subagent_queue.json"), {})
    sync_history = state_graph.read_jsonl(os.path.join(ws, "01_catalog", "sync_history.jsonl"))
    research_requests = state_graph.read_jsonl(os.path.join(ws, "04_audit", "research_requests.jsonl"))

    last_sync = sync_history[-1] if sync_history else None
    ah = bundle.get("archive_health") or {}
    total_real_files = int(ah.get("total_real_files") or 0)
    unique_files = int(ah.get("unique_files") or 0)
    exact_duplicates = int(ah.get("exact_duplicates") or 0)
    status_counts = ah.get("status_counts") or {}
    other_binary = int(status_counts.get("other_binary") or 0)
    deleted_files_count = int(ah.get("deleted_files_count") or 0)
    cited_missing_count = int(ah.get("cited_missing_sources_count") or 0)
    pii_warnings = ah.get("pii_warning_files") or []

    # Check raw sources directory presence
    sources_dir = os.path.join(ws, "sources")
    has_raw_sources = False
    if os.path.isdir(sources_dir):
        for _root, _dirs, files in os.walk(sources_dir):
            if any(not f.startswith(".") for f in files):
                has_raw_sources = True
                break

    manifest_path = os.path.join(ws, "01_catalog", "manifest.json")
    has_manifest = os.path.isfile(manifest_path)

    # Extraction cache metrics
    uncached_hashes = state_json.get("uncached_unique_hashes")
    if isinstance(uncached_hashes, list):
        uncached_count = len(uncached_hashes)
    else:
        by_hash_dir = os.path.join(ws, "02_extractions", "by_hash")
        cached_files = len([f for f in os.listdir(by_hash_dir) if f.endswith(".md")]) if os.path.isdir(by_hash_dir) else 0
        uncached_count = max(0, unique_files - cached_files)

    extracted_count = max(0, unique_files - uncached_count) if unique_files > 0 else 0
    extraction_pct = round((extracted_count / unique_files) * 100, 1) if unique_files > 0 else 0.0

    media_pending = int(media_queue.get("pending_count") or 0) if isinstance(media_queue, dict) else 0
    raw_batches = media_queue.get("batches_of_3") if isinstance(media_queue, dict) else None
    media_batches = len(raw_batches) if isinstance(raw_batches, list) else int(raw_batches or 0)

    dirty_people = state_json.get("dirty_people") or []
    dirty_hashes = state_json.get("dirty_hashes") or []

    # Knowledge & Audit metrics
    people = bundle.get("people") or []
    claims = bundle.get("claims") or []
    dna_matches = bundle.get("dna_matches") or []
    proof_arguments = bundle.get("proof_arguments") or []
    contradictions = bundle.get("contradictions") or []
    links = bundle.get("links") or []
    research_sources = bundle.get("research_sources") or []
    research_queue = bundle.get("research_queue") or []
    search_log = bundle.get("search_log") or []
    human_packets = bundle.get("human_packets") or []
    decisions = bundle.get("decisions") or []

    open_contras = [c for c in contradictions if c.get("status") != "resolved"]
    resolved_contras = [c for c in contradictions if c.get("status") == "resolved"]
    open_by_sev = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for c in open_contras:
        sev = str(c.get("severity") or "MEDIUM").upper()
        open_by_sev[sev] = open_by_sev.get(sev, 0) + 1

    unreviewed_rs = [r for r in research_sources if r.get("review_status") == "unreviewed"]
    accepted_rs = [r for r in research_sources if r.get("review_status") == "accepted"]
    quarantined_rs = [r for r in research_sources if r.get("review_status") == "quarantined"]

    merges = [l for l in links if l.get("rel_type") == "possible_same_as"]
    pending_merges = [l for l in merges if not l.get("resolution") or l.get("resolution") == "pending"]

    weak_claims = [cl for cl in claims if (cl.get("score") or 0) < 65]
    strong_claims = [cl for cl in claims if (cl.get("score") or 0) >= 80]
    moderate_claims = [cl for cl in claims if 65 <= (cl.get("score") or 0) < 80]
    locked_claims = [cl for cl in claims if cl.get("human_locked")]

    open_tickets = [t for t in research_queue if t.get("status", "open") != "resolved"]
    tickets_by_tier = {1: 0, 2: 0, 3: 0, 4: 0}
    for t in open_tickets:
        try:
            tr = int(t.get("tier") or 2)
        except Exception:
            tr = 2
        tickets_by_tier[tr] = tickets_by_tier.get(tr, 0) + 1

    # Published outputs & optional scripts
    pull_drive_path = os.path.join(ws, "scripts", "pull_drive.sh")
    has_drive_sync = os.path.isfile(pull_drive_path)
    story_index = os.path.join(ws, "06_published", "family_story", "index.html")
    audit_report = os.path.join(ws, "06_published", "AUDIT_REPORT.md")
    gedcom_path = os.path.join(ws, "06_published", "family_tree.ged")

    has_story = os.path.isfile(story_index)
    has_report = os.path.isfile(audit_report)
    has_gedcom = os.path.isfile(gedcom_path)

    unsynthesized_accepted, unconsolidated_merges, stale_published = _detect_synthesis_and_publish_gaps(
        ws, people, claims, links, proof_arguments, contradictions, accepted_rs
    )
    latest_ssot_mtime = verify._latest_ssot_mtime(ws)
    dec_file = os.path.join(ws, "human_input", "decisions.jsonl")
    if os.path.isfile(dec_file):
        try:
            latest_ssot_mtime = max(latest_ssot_mtime, os.path.getmtime(dec_file))
        except OSError:
            pass
    deploy_info = _detect_story_deploy(ws, latest_ssot_mtime)
    critic_info = _detect_critic_status(ws, latest_ssot_mtime, audit_report)
    needs_synthesis = bool(dirty_people or dirty_hashes or unsynthesized_accepted or unconsolidated_merges)

    synth_reasons: list[str] = []
    if unsynthesized_accepted:
        n = len(unsynthesized_accepted)
        synth_reasons.append(f"{n} accepted research source{'s' if n != 1 else ''} not yet synthesized")
    if unconsolidated_merges:
        n = len(unconsolidated_merges)
        synth_reasons.append(f"{n} locked merge{'s' if n != 1 else ''} awaiting duplicate consolidation")
    if dirty_people:
        n = len(dirty_people)
        synth_reasons.append(f"{n} updated ancestor profile{'s' if n != 1 else ''}")
    elif dirty_hashes:
        n = len(dirty_hashes)
        synth_reasons.append(f"{n} newly added/changed source file{'s' if n != 1 else ''}")

    synth_prompt_parts: list[str] = []
    if unsynthesized_accepted:
        synth_prompt_parts.append(f"accepted research sources ({', '.join(unsynthesized_accepted[:10])})")
    if unconsolidated_merges:
        pairs_txt = ", ".join(f"{m['retired_id']}->{m['canonical_id']}" for m in unconsolidated_merges[:8])
        synth_prompt_parts.append(f"locked merges ({pairs_txt})")
    if dirty_people:
        synth_prompt_parts.append(f"{len(dirty_people)} dirty people in 01_catalog/state.json")
    elif dirty_hashes:
        synth_prompt_parts.append(f"{len(dirty_hashes)} dirty source hashes in 01_catalog/state.json")
    if synth_prompt_parts:
        synthesize_prompt = (
            f"Run an incremental synthesis pass (gw-synthesize-audit) in workspace {ws} to incorporate "
            + ", ".join(synth_prompt_parts)
            + ", then run `gw sync-state`, `gw verify`, and rebuild 06_published/."
        )
    else:
        synthesize_prompt = (
            f"Run an incremental synthesis pass (gw-synthesize-audit) in workspace {ws} to reconcile any recent "
            "human decisions and accepted sources, then run `gw sync-state`, `gw verify`, and rebuild 06_published/."
        )

    verify_info = run_verify_structured(ws) if (include_verify and has_manifest) else {
        "passed": False,
        "returncode": -1,
        "errors": [],
        "warnings": [],
        "pii_warnings": [],
        "summary_line": "Not verified yet",
        "raw_output": "",
        "checked_at": None,
    }

    # --- Determine 6 Workflow Stages ---
    # Stage 1: Sources & Sync
    if not has_manifest:
        s1_status = "attention" if has_raw_sources else "not_started"
        s1_summary = "Raw files found in sources/, ready to catalog." if has_raw_sources else "Add your family records into the sources/ folder to begin."
        s1_pct = 15 if has_raw_sources else 0
    elif other_binary > 0:
        s1_status = "attention"
        s1_summary = f"{total_real_files:,} files cataloged, but {other_binary} unhandled file format(s) need review."
        s1_pct = 85
    else:
        s1_status = "complete"
        s1_summary = f"{total_real_files:,} files cataloged ({unique_files:,} unique, {exact_duplicates:,} exact duplicates grouped)."
        s1_pct = 100

    s1_details = [
        f"Total archived files: {total_real_files:,} ({unique_files:,} unique)",
        f"Exact duplicates collapsed: {exact_duplicates:,}",
    ]
    if last_sync:
        lc = last_sync.get("counts") or {}
        s1_details.append(
            f"Last source sync: {last_sync.get('ts', 'unknown')} "
            f"(+{lc.get('added', 0)} added, {lc.get('moved', 0)} moved, {lc.get('deleted', 0)} removed)"
        )
    if deleted_files_count:
        s1_details.append(
            f"{deleted_files_count} missing/moved source(s) safely tombstoned ({cited_missing_count} cited — cached text & thumbnails preserved)"
        )
    if pii_warnings:
        s1_details.append(f"{len(pii_warnings)} file(s) flagged with possible PII (review before sharing publicly)")

    # Stage 2: Extract & Transcribe Media
    if not has_manifest or unique_files == 0:
        s2_status = "not_started"
        s2_summary = "Waiting for Stage 1 ingestion to finish."
        s2_pct = 0
    elif uncached_count == 0 and media_pending == 0:
        s2_status = "complete"
        s2_summary = f"All {unique_files:,} unique sources extracted into the content-addressed cache."
        s2_pct = 100
    else:
        s2_status = "in_progress"
        parts = [f"{extracted_count:,} of {unique_files:,} unique files extracted ({extraction_pct:.0f}%)."]
        if media_pending > 0:
            parts.append(f"{media_pending:,} scans/photos/media queued ({media_batches} batches).")
        else:
            parts.append(f"{uncached_count:,} remaining files need extraction.")
        s2_summary = " ".join(parts)
        s2_pct = int(round(extraction_pct))

    s2_details = [
        f"Extracted unique files: {extracted_count:,} / {unique_files:,} ({extraction_pct:.1f}%)",
        f"Remaining uncached files: {uncached_count:,}",
        f"Queued media/image items: {media_pending:,} ({media_batches} subagent batches of 3)",
        f"Gemini API accelerator: {'configured' if os.environ.get('GEMINI_API_KEY') else 'not set (using Antigravity vision subagents)'}",
    ]

    # Stage 3: Synthesize & Audit
    has_synthesis = len(people) > 0 or len(claims) > 0
    if not has_manifest:
        s3_status = "not_started"
        s3_summary = "Begins after source ingestion and extraction."
        s3_pct = 0
    elif not has_synthesis:
        s3_status = "ready" if uncached_count == 0 else "not_started"
        s3_summary = "Ready to resolve people, score claims (GPS 0–100), and identify contradictions."
        s3_pct = 0
    elif needs_synthesis:
        s3_status = "attention"
        s3_summary = f"Synthesis pass needed: {'; '.join(synth_reasons)}."
        s3_pct = 85
    elif uncached_count > 0:
        s3_status = "in_progress"
        s3_summary = f"{len(people):,} people, {len(claims):,} claims, {len(proof_arguments)} proof arguments built. Will incorporate {uncached_count:,} new files once extracted."
        s3_pct = 90
    else:
        s3_status = "complete"
        s3_summary = f"{len(people):,} people, {len(claims):,} scored claims, {len(dna_matches)} DNA matches, and {len(proof_arguments)} proof arguments."
        s3_pct = 100

    s3_details = [
        f"People documented: {len(people):,}",
        f"Scored claims: {len(claims):,} ({len(strong_claims)} Strong, {len(moderate_claims)} Moderate, {len(weak_claims)} Weak/Disputed)",
        f"DNA matches correlated: {len(dna_matches)} | Proof Arguments: {len(proof_arguments)}",
    ]
    if unsynthesized_accepted:
        preview = ", ".join(unsynthesized_accepted[:5]) + ("…" if len(unsynthesized_accepted) > 5 else "")
        s3_details.append(f"Accepted research sources awaiting synthesis: {len(unsynthesized_accepted)} ({preview})")
    if unconsolidated_merges:
        preview = ", ".join(f"{m['retired_id']} → {m['canonical_id']}" for m in unconsolidated_merges[:5])
        s3_details.append(f"Locked merges awaiting duplicate consolidation: {len(unconsolidated_merges)} ({preview})")
    s3_details.append(f"Entities awaiting incremental update: {len(dirty_people)}")

    # Stage 4: Your Review Queue (Human Adjudication)
    review_items_total = len(unreviewed_rs) + len(pending_merges) + len(open_contras) + len(human_packets)
    critical_review_count = len(unreviewed_rs) + open_by_sev["CRITICAL"] + len(pending_merges)
    if not has_synthesis:
        s4_status = "not_started"
        s4_summary = "Your review queue will populate once synthesis identifies contradictions and merges."
        s4_pct = 0
    elif review_items_total == 0:
        s4_status = "complete"
        s4_summary = f"All caught up! {len(decisions)} human decision(s) recorded and locked."
        s4_pct = 100
    else:
        s4_status = "attention" if critical_review_count > 0 else "in_progress"
        bits = []
        if unreviewed_rs:
            bits.append(f"{len(unreviewed_rs)} new research find{'s' if len(unreviewed_rs) != 1 else ''}")
        if open_contras:
            crit_note = f" ({open_by_sev['CRITICAL']} critical)" if open_by_sev["CRITICAL"] else ""
            bits.append(f"{len(open_contras)} open contradiction{'s' if len(open_contras) != 1 else ''}{crit_note}")
        if pending_merges:
            bits.append(f"{len(pending_merges)} possible duplicate{'s' if len(pending_merges) != 1 else ''}")
        if human_packets:
            bits.append(f"{len(human_packets)} offline action packet{'s' if len(human_packets) != 1 else ''}")
        s4_summary = "Waiting on your review: " + ", ".join(bits) + "."
        resolved_ratio = len(resolved_contras) + len(accepted_rs) + len(quarantined_rs) + (len(merges) - len(pending_merges))
        denom = max(1, len(contradictions) + len(research_sources) + len(merges))
        s4_pct = int(round((resolved_ratio / denom) * 100))

    s4_details = [
        f"Research Inbox: {len(unreviewed_rs)} unreviewed / {len(research_sources)} total agent discoveries",
        f"Contradictions: {len(open_contras)} open ({open_by_sev['CRITICAL']} Critical, {open_by_sev['HIGH']} High) · {len(resolved_contras)} resolved",
        f"Possible duplicate people: {len(pending_merges)} pending / {len(merges)} total",
        f"Human decisions locked: {len(decisions)} | Offline action packets: {len(human_packets)}",
    ]

    # Stage 5: Active Research Sprints
    if not has_synthesis:
        s5_status = "not_started"
        s5_summary = "Research tickets are prioritized automatically after synthesis."
        s5_pct = 0
    elif len(open_tickets) == 0 and len(weak_claims) == 0:
        s5_status = "complete"
        s5_summary = f"All research tickets completed ({len(search_log)} archival searches logged)."
        s5_pct = 100
    else:
        s5_status = "in_progress" if (len(search_log) > 0 or len(research_sources) > 0) else "ready"
        t1 = tickets_by_tier.get(1, 0)
        t2 = tickets_by_tier.get(2, 0)
        s5_summary = (
            f"{len(open_tickets)} open research ticket{'s' if len(open_tickets) != 1 else ''} "
            f"({t1} Tier 1, {t2} Tier 2) · {len(search_log)} searches logged, {len(research_sources)} records captured."
        )
        done_t = len(research_queue) - len(open_tickets)
        s5_pct = int(round((done_t / max(1, len(research_queue))) * 100))

    s5_details = [
        f"Open research tickets: {len(open_tickets)} (Tier 1: {tickets_by_tier[1]}, Tier 2: {tickets_by_tier[2]}, Tier 3: {tickets_by_tier[3]}, Tier 4: {tickets_by_tier[4]})",
        f"Weak or disputed claims (< 65 GPS): {len(weak_claims)}",
        f"Archival searches logged (anti-duplication): {len(search_log)}",
        f"Queued on-demand requests: {len(research_requests)}",
    ]

    # Stage 6: Verify & Publish
    stale_cli_published = [p for p in stale_published if p != "06_published/AUDIT_REPORT.md"]
    report_stale = "06_published/AUDIT_REPORT.md" in stale_published
    deploy_configured = deploy_info["configured"]
    deploy_stale = deploy_info["deploy_stale"]
    deploy_url = deploy_info["live_url"]
    deploy_host = deploy_url.replace("https://", "") if deploy_url else "public hosting"

    published_count = sum([has_story, has_report, has_gedcom])
    if not has_synthesis:
        s6_status = "not_started"
        s6_summary = "Verification and publishing unlock after synthesis."
        s6_pct = 0
    elif not verify_info["passed"]:
        s6_status = "attention"
        s6_summary = f"Verification gate found {len(verify_info['errors'])} error(s) that must be fixed before publishing."
        s6_pct = 40
    elif published_count < 3:
        s6_status = "in_progress"
        s6_summary = f"Verification passed (0 errors). {published_count}/3 published outputs built."
        s6_pct = 70
    elif stale_cli_published:
        s6_status = "attention"
        s6_summary = (
            f"Family Story or GEDCOM export is out of date after recent changes "
            f"({len(stale_cli_published)} file{'s' if len(stale_cli_published) != 1 else ''}) — click Rebuild Story & GEDCOM."
        )
        s6_pct = 80
    elif report_stale or deploy_stale:
        s6_status = "in_progress"
        pending_bits = []
        if report_stale:
            pending_bits.append("Audit Report needs an AI refresh")
        if deploy_stale:
            pending_bits.append(f"Family Story needs redeploy to {deploy_host}")
        s6_summary = "Verified with 0 errors. Local Story & GEDCOM are up to date — " + "; ".join(pending_bits) + "."
        s6_pct = 90 if not (report_stale and deploy_stale) else 85
    else:
        s6_status = "complete"
        warn_txt = f" ({len(verify_info['warnings'])} warnings)" if verify_info["warnings"] else ""
        deploy_txt = f" Deployed to {deploy_host}." if deploy_configured and deploy_info["last_deployed_at"] else ""
        s6_summary = f"Verified with 0 errors{warn_txt}. Family Story site, Audit Report, and GEDCOM 7.0 are live.{deploy_txt}"
        s6_pct = 100

    err_count = len(verify_info["errors"])
    gate_label = "PASSED (0 errors)" if verify_info["passed"] else f"FAILED ({err_count} errors)"
    story_label = (
        "Out of date — rebuild needed"
        if has_story and "06_published/family_story/data.js" in stale_cli_published
        else ("Up to date" if has_story else "Not built yet")
    )
    report_label = (
        "Out of date — AI refresh needed (gw-publish-verify)"
        if has_report and report_stale
        else ("Up to date" if has_report else "Not built yet")
    )
    gedcom_label = (
        "Out of date — rebuild needed"
        if has_gedcom and "06_published/family_tree.ged" in stale_cli_published
        else ("Up to date" if has_gedcom else "Not built yet")
    )
    s6_details = [
        f"Audit Report (Antigravity): {report_label}",
        f"Mechanical Verification Gate (Local): {gate_label}",
        f"Family Story Site (Local): {story_label}",
        f"GEDCOM 7.0 Export (Local): {gedcom_label}",
    ]

    story_and_gedcom_stale = bool(stale_cli_published) or not has_story or not has_gedcom
    s6_substeps = [
        {
            "step": 1,
            "id": "audit_report",
            "title": "Draft / Refresh Audit Report (AUDIT_REPORT.md)",
            "runner": "antigravity",
            "runner_label": "Run in Antigravity",
            "status": (
                "not_started"
                if not has_synthesis
                else ("attention" if (not has_report or report_stale) else "complete")
            ),
            "status_label": (
                "Waiting"
                if not has_synthesis
                else ("Not built yet" if not has_report else ("Needs AI refresh" if report_stale else "Up to date"))
            ),
            "note": (
                "Narrative report written by Antigravity from your verified claims, contradictions, and decisions (cannot be overwritten by the local rebuild button)."
                if report_stale or not has_report
                else "Up to date with your latest canonical records and decisions."
            ),
            "primary_action": {
                "type": "wf_prompt",
                "prompt_key": "refresh_report",
                "label": "Copy Refresh Report Prompt" if has_report else "Copy Generate Report Prompt",
                "style": "primary" if (has_synthesis and (not has_report or report_stale)) else "subtle",
            },
            "secondary_action": (
                {"type": "open_report", "label": "Read Report"}
                if has_report
                else None
            ),
        },
        {
            "step": 2,
            "id": "verify_gate",
            "title": "Run Mechanical Verification Gate",
            "runner": "local",
            "runner_label": "1-Click Local",
            "status": (
                "not_started"
                if not has_synthesis
                else ("complete" if verify_info["passed"] else "attention")
            ),
            "status_label": (
                "Waiting"
                if not has_synthesis
                else (
                    f"Passed · {len(verify_info['warnings'])} warn"
                    if verify_info["passed"] and verify_info["warnings"]
                    else ("Passed · 0 errors" if verify_info["passed"] else f"Failed · {err_count} errors")
                )
            ),
            "note": (
                verify_info["summary_line"]
                if verify_info.get("summary_line")
                else "Verifies every source path, GPS score calculation, Dual-Source contradiction, and human lock."
            ),
            "primary_action": {
                "type": "api",
                "endpoint": "/api/verify",
                "payload": {},
                "title": "Mechanical Verification Gate",
                "label": "Run Verify Gate",
                "style": "primary" if (has_synthesis and not verify_info["passed"]) else "subtle",
            },
        },
        {
            "step": 3,
            "id": "blind_critic",
            "title": "Independent Blind Critic Review",
            "runner": "antigravity",
            "runner_label": "Run in Antigravity",
            "status": (
                "not_started"
                if not has_synthesis
                else (
                    "ready"
                    if not critic_info["has_review"]
                    else (
                        "attention"
                        if not critic_info["passed"]
                        else ("in_progress" if critic_info["stale"] else "complete")
                    )
                )
            ),
            "status_label": (
                "Waiting"
                if not has_synthesis
                else (
                    "Not run yet"
                    if not critic_info["has_review"]
                    else (
                        f"Failed · {critic_info['latest']['score']:.1f}/10 ({critic_info['latest']['blockers']} blocker{'s' if critic_info['latest']['blockers'] != 1 else ''})"
                        if not critic_info["passed"]
                        else (
                            f"Passed {critic_info['latest']['score']:.1f}/10 · Stale"
                            if critic_info["stale"]
                            else f"Passed · {critic_info['latest']['score']:.1f}/10 (0 blockers)"
                        )
                    )
                )
            ),
            "note": (
                "Adversarial peer-review subagent checking raw evidence, GPS math, and zero-jargon compliance (>= 9.0/10 & 0 Blockers before sharing). Run in Antigravity or click Log Result if already completed."
                if not critic_info["has_review"]
                else (
                    (f"{critic_info['latest'].get('summary')} " if critic_info["latest"].get("summary") else "")
                    + f"(Reviewed {critic_info['latest'].get('ts', '')}; "
                    + f"{critic_info['latest'].get('majors', 0)} major, {critic_info['latest'].get('minors', 0)} minor"
                    + ("; newer edits detected — re-run before final release" if critic_info["stale"] else "")
                    + ")."
                )
            ),
            "primary_action": {
                "type": "wf_prompt",
                "prompt_key": "blind_critic",
                "label": "Copy Blind Critic Prompt",
                "style": "primary" if (has_synthesis and critic_info["has_review"] and not critic_info["passed"]) else "subtle",
            },
            "secondary_action": {
                "type": "log_critic",
                "label": "Log Result",
            },
        },
        {
            "step": 4,
            "id": "story_and_gedcom",
            "title": "Build Family Story Site & Export GEDCOM 7.0",
            "runner": "local",
            "runner_label": "1-Click Local",
            "status": (
                "not_started"
                if not has_synthesis
                else ("attention" if story_and_gedcom_stale else "complete")
            ),
            "status_label": (
                "Waiting"
                if not has_synthesis
                else ("Needs rebuild" if story_and_gedcom_stale else "Up to date")
            ),
            "note": (
                "Compiles your verified people, family tree, claims, and thumbnails into 06_published/family_story/ and exports family_tree.ged."
                if story_and_gedcom_stale
                else f"Family Story site ({len(people):,} people, {len(claims):,} claims) and GEDCOM 7.0 export are up to date."
            ),
            "primary_action": {
                "type": "api",
                "endpoint": "/api/rebuild",
                "payload": {},
                "title": "Rebuild Family Story & GEDCOM",
                "label": "Rebuild Story & GEDCOM",
                "style": "primary" if (has_synthesis and story_and_gedcom_stale) else "subtle",
            },
            "secondary_action": (
                {"type": "link", "href": "/story/", "label": "Open Local Preview ↗"}
                if has_story
                else None
            ),
        },
        {
            "step": 5,
            "id": "deploy_story",
            "title": (
                f"Redeploy Public Family Story ({deploy_host})"
                if deploy_configured and deploy_url
                else "Redeploy Public Family Story Site"
            ),
            "runner": "local" if deploy_configured else "antigravity",
            "runner_label": "1-Click Local" if deploy_configured else "Hosting Setup",
            "status": (
                "not_started"
                if not has_synthesis
                else (
                    "ready"
                    if not deploy_configured
                    else ("attention" if deploy_stale else "complete")
                )
            ),
            "status_label": (
                "Waiting"
                if not has_synthesis
                else (
                    "Not configured"
                    if not deploy_configured
                    else (
                        "Never deployed"
                        if not deploy_info["last_deployed_at"]
                        else ("Needs redeploy" if deploy_stale else "Deployed")
                    )
                )
            ),
            "note": (
                "Configure Firebase Hosting (firebase.json + .firebaserc) or a deploy script to publish 06_published/family_story/ online."
                if not deploy_configured
                else (
                    f"Rebuilds the sanitized public bundle (stripping internal Workbench/audit state), refreshes individual stories, runs verify, and deploys to {deploy_url}."
                    if deploy_stale
                    else f"Public Family Story site is up to date on {deploy_url or 'Firebase Hosting'}."
                )
            ),
            "primary_action": (
                {
                    "type": "api",
                    "endpoint": "/api/deploy-story",
                    "payload": {},
                    "title": f"Redeploy Family Story ({deploy_host})",
                    "label": "Redeploy Family Story",
                    "style": "primary" if (has_synthesis and deploy_stale and verify_info["passed"]) else "subtle",
                    "confirm": f"Build the sanitized public bundle, run verify, and deploy Family Story live to {deploy_url or 'Firebase Hosting'}?",
                }
                if deploy_configured
                else {
                    "type": "wf_prompt",
                    "prompt_key": "deploy_story",
                    "label": "Copy Deploy Prompt",
                    "style": "subtle",
                }
            ),
            "secondary_action": (
                {"type": "link", "href": deploy_url, "label": "Open Live Site ↗"}
                if deploy_url
                else None
            ),
        },
    ]

    stages = [
        {
            "id": "ingest",
            "step": 1,
            "short_title": "Sources & Sync",
            "title": "Gather & Sync Sources",
            "status": s1_status,
            "progress_pct": s1_pct,
            "summary": s1_summary,
            "details": s1_details,
            "tab_target": "health",
        },
        {
            "id": "extract",
            "step": 2,
            "short_title": "Extract Media",
            "title": "Extract & Transcribe Media",
            "status": s2_status,
            "progress_pct": s2_pct,
            "summary": s2_summary,
            "details": s2_details,
            "tab_target": "overview",
        },
        {
            "id": "synthesize",
            "step": 3,
            "short_title": "Synthesize",
            "title": "Synthesize Knowledge & Audit",
            "status": s3_status,
            "progress_pct": s3_pct,
            "summary": s3_summary,
            "details": s3_details,
            "tab_target": "overview",
        },
        {
            "id": "review",
            "step": 4,
            "short_title": "Your Review",
            "title": "Human Review & Decisions",
            "status": s4_status,
            "progress_pct": s4_pct,
            "summary": s4_summary,
            "details": s4_details,
            "tab_target": "inbox" if unreviewed_rs else "contradictions",
        },
        {
            "id": "research",
            "step": 5,
            "short_title": "Research Sprints",
            "title": "Active Archival Research",
            "status": s5_status,
            "progress_pct": s5_pct,
            "summary": s5_summary,
            "details": s5_details,
            "tab_target": "research",
        },
        {
            "id": "publish",
            "step": 6,
            "short_title": "Verify & Publish",
            "title": "Verify & Publish Outputs",
            "status": s6_status,
            "progress_pct": s6_pct,
            "summary": s6_summary,
            "details": s6_details,
            "substeps": s6_substeps,
            "tab_target": "health",
        },
    ]

    # --- Build Prioritized Plain-English Next Actions ---
    next_actions: list[dict] = []

    if not has_manifest:
        next_actions.append({
            "id": "initial_ingest",
            "priority": "high",
            "category": "agent",
            "badge": "Step 1",
            "title": "Catalog your raw family archive",
            "why": "Scans sources/ without touching original files, deduplicates copies, and prepares everything for extraction.",
            "button_label": "Copy Start Prompt",
            "action_type": "prompt",
            "prompt_text": f"Run gw-ingest-extract on workspace {ws} to initialize, catalog sources/, and start extraction.",
            "cli_command": f'python3 "{gw_cli}" ingest --workspace "{ws}"',
        })
    else:
        if not verify_info["passed"] and has_synthesis:
            next_actions.append({
                "id": "fix_verify_errors",
                "priority": "high",
                "category": "agent",
                "badge": f"{len(verify_info['errors'])} Verify Errors",
                "title": "Resolve mechanical verification errors",
                "why": "The release gate flagged broken paths, score mismatches, or unapplied locks that block clean publishing.",
                "button_label": "Inspect Errors",
                "action_type": "tab",
                "tab_target": "health",
                "prompt_text": f"Run `gw verify --workspace {ws}` and fix all reported errors in the canonical SSoT, then re-verify and rebuild 06_published/.",
                "cli_command": f'python3 "{gw_cli}" verify --workspace "{ws}"',
            })

        if unreviewed_rs:
            next_actions.append({
                "id": "review_inbox",
                "priority": "high",
                "category": "human",
                "badge": f"{len(unreviewed_rs)} Waiting",
                "title": f"Review {len(unreviewed_rs)} new agent-discovered record{'s' if len(unreviewed_rs) != 1 else ''}",
                "why": "Archival records found during research sprints are held in quarantine until you accept or reject them.",
                "button_label": "Open Research Inbox",
                "action_type": "tab",
                "tab_target": "inbox",
            })

        if uncached_count > 0 or media_pending > 0:
            rem_label = f"{media_pending:,} queued scans/media" if media_pending > 0 else f"{uncached_count:,} uncached files"
            next_actions.append({
                "id": "drain_extraction",
                "priority": "high",
                "category": "agent",
                "badge": f"{extraction_pct:.0f}% Done",
                "title": f"Extract {rem_label} into the knowledge base",
                "why": (
                    f"After your recent archive sync, {uncached_count:,} unique file(s) haven't been transcribed yet. "
                    "Extracting them lets the workforce cross-check new evidence against your family tree."
                ),
                "button_label": "Copy Extraction Prompt",
                "action_type": "prompt",
                "secondary_api": {
                    "label": "Run Local Text Extract",
                    "endpoint": "/api/media-extract",
                    "payload": {},
                },
                "prompt_text": (
                    f"Drain the pending extraction queue in {ws} ({media_pending} media items / {uncached_count} uncached hashes) "
                    "following gw-ingest-extract, then run incremental re-synthesis on any newly affected people and rebuild 06_published/."
                ),
                "cli_command": f'python3 "{gw_cli}" media-extract --workspace "{ws}" --include-text --workers 4',
            })

        if needs_synthesis:
            pending_synth_count = len(unsynthesized_accepted) + len(unconsolidated_merges) + len(dirty_people)
            badge_txt = f"{pending_synth_count} Pending" if pending_synth_count > 0 else "Synthesis Needed"
            next_actions.append({
                "id": "incremental_resynth",
                "priority": "high",
                "category": "agent",
                "badge": badge_txt,
                "title": "Run an incremental synthesis pass",
                "why": (
                    f"Changes waiting to be folded into your knowledge graph: {'; '.join(synth_reasons)}. "
                    "Accepting evidence or locking a merge records your decision, but a synthesis pass is needed to author new claims, consolidate duplicate people, and update narratives."
                ),
                "button_label": "Copy Synthesis Prompt",
                "action_type": "prompt",
                "prompt_text": synthesize_prompt,
                "cli_command": f'python3 "{gw_cli}" sync-state --workspace "{ws}"',
            })

        if open_by_sev["CRITICAL"] > 0 or open_contras:
            crit = open_by_sev["CRITICAL"]
            title = (
                f"Adjudicate {crit} critical family-tree contradiction{'s' if crit != 1 else ''}"
                if crit > 0
                else f"Review {len(open_contras)} open source contradiction{'s' if len(open_contras) != 1 else ''}"
            )
            next_actions.append({
                "id": "review_contradictions",
                "priority": "medium" if unreviewed_rs else "high",
                "category": "human",
                "badge": f"{crit} Critical · {len(open_contras)} Open" if crit > 0 else f"{len(open_contras)} Open",
                "title": title,
                "why": "Compare conflicting primary and secondary sources side-by-side to lock the truth or queue targeted research.",
                "button_label": "Review Contradictions",
                "action_type": "tab",
                "tab_target": "contradictions",
                "filter_preset": {"status": "open", "severity": "CRITICAL" if crit > 0 else "ALL"},
            })

        if pending_merges:
            next_actions.append({
                "id": "review_merges",
                "priority": "medium",
                "category": "human",
                "badge": f"{len(pending_merges)} Pairs",
                "title": f"Decide {len(pending_merges)} possible duplicate person match{'es' if len(pending_merges) != 1 else ''}",
                "why": "Borderline name/date matches are held here so the system never merges two distinct ancestors by mistake.",
                "button_label": "Open Merge Queue",
                "action_type": "tab",
                "tab_target": "merges",
            })

        if open_tickets:
            t1 = tickets_by_tier.get(1, 0)
            next_actions.append({
                "id": "run_research_sprint",
                "priority": "medium",
                "category": "agent",
                "badge": f"{t1} Tier 1 · {len(open_tickets)} Open" if t1 else f"{len(open_tickets)} Open",
                "title": "Run a bounded archival research sprint",
                "why": "Send the research agent after your highest-leverage brick walls and weak claims using open and supervised archives.",
                "button_label": "Copy Sprint Prompt",
                "action_type": "prompt",
                "tab_target": "research",
                "prompt_text": f"Run a bounded gw-research-sprint (up to 5 top Tier-1 tickets) on workspace {ws}, capture new records into research_sources/, re-verify, and rebuild 06_published/.",
            })

        if has_drive_sync:
            next_actions.append({
                "id": "sync_drive",
                "priority": "low",
                "category": "sync",
                "badge": "Google Drive",
                "title": "Check Google Drive for newly added family files",
                "why": "Safely previews any added, moved, or updated records in your shared Genealogy Drive folder before pulling.",
                "button_label": "Preview Drive Sync",
                "action_type": "api",
                "endpoint": "/api/pull-drive",
                "payload": {"dry_run": True},
            })

        if has_synthesis and (not has_story or not has_gedcom or stale_cli_published):
            is_stale_only = has_story and has_gedcom and bool(stale_cli_published)
            next_actions.append({
                "id": "build_published",
                "priority": "high" if is_stale_only else "medium",
                "category": "cli",
                "badge": f"{len(stale_cli_published)} Stale" if is_stale_only else "Publish",
                "title": (
                    "Rebuild Family Story site & GEDCOM export"
                    if is_stale_only
                    else "Build Family Story site & GEDCOM 7.0 export"
                ),
                "why": (
                    "Recent decisions or ledger updates are newer than your published Family Story site or GEDCOM export. Click to rebuild them locally."
                    if is_stale_only
                    else "Compiles all verified claims, people, and proof arguments into a browsable family website and tree file."
                ),
                "button_label": "Rebuild Now",
                "action_type": "api",
                "endpoint": "/api/rebuild",
                "payload": {},
            })

        if has_synthesis and deploy_configured and deploy_stale and verify_info["passed"]:
            next_actions.append({
                "id": "deploy_story",
                "priority": "medium",
                "category": "cli",
                "badge": "Public Site",
                "title": f"Redeploy Family Story to {deploy_host}",
                "why": "Your local Family Story site has newer changes than the last Firebase Hosting deploy. Redeploy to share the updated tree & stories with family.",
                "button_label": "Redeploy Now",
                "action_type": "api",
                "endpoint": "/api/deploy-story",
                "payload": {},
                "confirm": f"Build the sanitized public bundle, run verify, and deploy Family Story live to {deploy_url or 'Firebase Hosting'}?",
            })

        if has_synthesis and (not has_report or report_stale):
            next_actions.append({
                "id": "refresh_audit_report",
                "priority": "low" if has_report else "medium",
                "category": "agent",
                "badge": "AI Report" if has_report else "Publish",
                "title": (
                    "Refresh AUDIT_REPORT.md after recent updates"
                    if has_report
                    else "Generate AUDIT_REPORT.md"
                ),
                "why": (
                    "Your Family Story site and GEDCOM rebuild automatically, while the narrative Audit Report is refreshed by Antigravity from your latest verified claims and decisions."
                ),
                "button_label": "Copy Report Prompt",
                "action_type": "prompt",
                "prompt_text": (
                    f"Refresh 06_published/AUDIT_REPORT.md in workspace {ws} following gw-publish-verify from the current canonical SSoT "
                    "(01_catalog/manifest.json, 03_knowledge/, 04_audit/), run `gw verify --workspace "
                    f"{ws}`, and confirm 0 errors."
                ),
            })

    _prio_rank = {"high": 0, "medium": 1, "low": 2}
    next_actions.sort(key=lambda a: _prio_rank.get(a.get("priority", "medium"), 1))

    # --- Compute Hero Focus Narrative & Overall Progress ---
    focus_person = _extract_focus_person(bundle.get("goals", ""))
    workspace_title = _humanize_workspace_name(ws, focus_person)

    if not has_manifest:
        phase_label = "Phase 1 · Ready to Ingest"
        headline = "Ready to catalog your family archive"
        subheadline = (
            "Drop your documents, photos, PDFs, and notes into sources/, then run the initial ingestion pass."
            if not has_raw_sources
            else "Original files are waiting in sources/. Run ingestion to index, deduplicate, and start extracting them."
        )
        active_stage_id = "ingest"
    elif not has_synthesis:
        phase_label = "Phase 2 · Extracting Archive" if uncached_count > 0 else "Phase 3 · Ready to Synthesize"
        headline = (
            f"Extraction is {extraction_pct:.0f}% complete ({extracted_count:,} of {unique_files:,} files)"
            if uncached_count > 0
            else "All sources extracted — ready to build your family tree"
        )
        subheadline = (
            f"{media_pending:,} scans and photos are still queued for visual transcription."
            if media_pending > 0
            else "Next, synthesize people, score claims against the Genealogical Proof Standard, and flag contradictions."
        )
        active_stage_id = "extract" if uncached_count > 0 else "synthesize"
    elif not verify_info["passed"]:
        phase_label = "Verification Gate · Action Needed"
        headline = f"{len(verify_info['errors'])} verification issue(s) need attention before publishing"
        subheadline = "Review the errors in Archive Health & Publish so your reports and Family Story site stay 100% consistent."
        active_stage_id = "publish"
    else:
        # Published & verified live workspace (like ladd_fam!)
        if uncached_count > 0 and unreviewed_rs:
            phase_label = "Active Cycle · Post-Sync Extraction & Human Review"
            headline = f"Published & verified — {len(unreviewed_rs)} new finds to review & {uncached_count:,} files to extract"
            subheadline = (
                f"Your Family Story site ({len(people):,} people, {len(claims):,} scored claims) passes all automated checks. "
                f"Accept or quarantine {len(unreviewed_rs)} research discoveries, and drain the {media_pending:,}-item media queue from your recent Drive sync."
            )
            active_stage_id = "review"
        elif uncached_count > 0:
            phase_label = "Active Cycle · Extracting Newly Synced Files"
            headline = f"Published & verified — {uncached_count:,} newly synced files await extraction"
            subheadline = (
                f"{extraction_pct:.0f}% of your {unique_files:,} unique sources are extracted. "
                "Finish extracting the remaining queue to fold new records into your family history."
            )
            active_stage_id = "extract"
        elif needs_synthesis:
            phase_label = "Phase 3 · Synthesis Pass Needed"
            headline = "Run a synthesis pass to fold your recent changes into the tree"
            subheadline = (
                f"Pending synthesis: {'; '.join(synth_reasons)}. "
                "Copy the synthesis prompt below to update claims, consolidate merged people, and refresh published outputs."
            )
            active_stage_id = "synthesize"
        elif unreviewed_rs or open_by_sev["CRITICAL"] > 0 or pending_merges:
            phase_label = "Phase 4 · Your Review & Research Cycle"
            headline = (
                "Recent decisions recorded — rebuild Family Story & continue review"
                if stale_cli_published
                else "Published & verified — your family history is ready for your review"
            )
            subheadline = (
                f"You have {len(unreviewed_rs)} unreviewed research find(s), {open_by_sev['CRITICAL']} critical contradiction(s), "
                f"and {len(pending_merges)} possible duplicate match(es) waiting for your decision."
            )
            active_stage_id = "review"
        elif stale_cli_published:
            phase_label = "Phase 6 · Rebuild Published Outputs"
            headline = "Recent decisions recorded — rebuild to update Family Story & GEDCOM"
            subheadline = (
                f"{len(stale_cli_published)} published output(s) are older than your latest decisions and claims. "
                "Click Rebuild Now to publish the updated tree."
            )
            active_stage_id = "publish"
        else:
            phase_label = "Published & Up to Date"
            headline = "Everything is extracted, verified, and published"
            subheadline = (
                f"{len(people):,} people and {len(claims):,} scored claims are live in your Family Story site. "
                "Run a new research sprint or sync Google Drive whenever you discover new material."
            )
            active_stage_id = "publish"

    overall_pct = int(round(sum(s["progress_pct"] for s in stages) / len(stages)))

    return {
        "workspace_title": workspace_title,
        "focus_person": focus_person,
        "workspace_path": ws,
        "gw_cli_path": gw_cli,
        "phase_label": phase_label,
        "headline": headline,
        "subheadline": subheadline,
        "active_stage_id": active_stage_id,
        "overall_pct": overall_pct,
        "stages": stages,
        "next_actions": next_actions,
        "verify": verify_info,
        "blind_critic": critic_info,
        "capabilities": {
            "has_drive_sync": has_drive_sync,
            "has_gemini_key": bool(os.environ.get("GEMINI_API_KEY")),
            "has_story_site": has_story,
            "has_audit_report": has_report,
            "has_gedcom": has_gedcom,
            "has_story_deploy": deploy_configured,
            "deploy_url": deploy_url,
            "deploy_project": deploy_info["project_id"],
        },
        "timestamps": {
            "state_updated_at": state_json.get("updated_at"),
            "manifest_updated_at": _iso_mtime(manifest_path),
            "story_updated_at": _iso_mtime(story_index),
            "report_updated_at": _iso_mtime(audit_report),
            "gedcom_updated_at": _iso_mtime(gedcom_path),
            "last_sync_at": last_sync.get("ts") if last_sync else None,
            "last_deployed_at": deploy_info["last_deployed_at"],
        },
        "last_sync": last_sync,
        "counts": {
            "total_real_files": total_real_files,
            "unique_files": unique_files,
            "extracted_files": extracted_count,
            "uncached_files": uncached_count,
            "extraction_pct": extraction_pct,
            "media_queue_pending": media_pending,
            "media_queue_batches": media_batches,
            "dirty_people": len(dirty_people),
            "unsynthesized_accepted_sources": len(unsynthesized_accepted),
            "unconsolidated_merges": len(unconsolidated_merges),
            "needs_synthesis": needs_synthesis,
            "stale_published_outputs": len(stale_published),
            "stale_cli_published_outputs": len(stale_cli_published),
            "report_stale": report_stale,
            "deploy_stale": deploy_stale,
            "people": len(people),
            "claims": len(claims),
            "claims_strong": len(strong_claims),
            "claims_moderate": len(moderate_claims),
            "claims_weak": len(weak_claims),
            "claims_locked": len(locked_claims),
            "dna_matches": len(dna_matches),
            "proof_arguments": len(proof_arguments),
            "contradictions_total": len(contradictions),
            "contradictions_open": len(open_contras),
            "contradictions_resolved": len(resolved_contras),
            "contradictions_by_severity": open_by_sev,
            "research_sources_total": len(research_sources),
            "research_sources_unreviewed": len(unreviewed_rs),
            "research_sources_accepted": len(accepted_rs),
            "research_sources_quarantined": len(quarantined_rs),
            "merges_total": len(merges),
            "merges_pending": len(pending_merges),
            "research_queue_total": len(research_queue),
            "research_queue_open": len(open_tickets),
            "research_queue_by_tier": tickets_by_tier,
            "research_requests": len(research_requests),
            "search_log": len(search_log),
            "human_packets": len(human_packets),
            "decisions": len(decisions),
            "deleted_files": deleted_files_count,
            "cited_missing_files": cited_missing_count,
            "pii_warnings": len(pii_warnings),
        },
        "prompts": {
            "synthesize": synthesize_prompt,
            "blind_critic": (
                f"Run an independent gw-blind-critic review on workspace {ws} against references/blind-critic-checklist.md, "
                "report any blockers, major flaws, and overall readiness score, and then persist the review result via: "
                f'python3 "{gw_cli}" log-critic --workspace "{ws}" --score <score> --blockers <n> --majors <n> --minors <n> --summary "<one-line summary>"'
            ),
            "research_sprint": (
                f"Run a bounded gw-research-sprint on the highest-priority open Tier-1 tickets in workspace {ws}, "
                "capturing discovered records into research_sources/ and rebuilding 06_published/."
            ),
            "extract_queue": (
                f"Drain the pending media extraction queue in workspace {ws} following gw-ingest-extract, "
                "then run incremental synthesis on dirty people, verify, and rebuild 06_published/."
            ),
            "refresh_report": (
                f"Refresh 06_published/AUDIT_REPORT.md in workspace {ws} following gw-publish-verify from the current canonical SSoT "
                "(01_catalog/manifest.json, 03_knowledge/, 04_audit/), run `gw verify`, and confirm 0 errors."
            ),
            "deploy_story": (
                f"Build and deploy the public Family Story site in workspace {ws} to Firebase Static Hosting (confirming 0 verify errors and stripping internal Workbench/audit state)."
            ),
        },
    }
