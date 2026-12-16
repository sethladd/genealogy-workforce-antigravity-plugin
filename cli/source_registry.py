#!/usr/bin/env python3
"""
Content-Addressed Source Registry & Move/Delete/Modify Reconciliation Engine
(`gw sync-sources`, integrated natively into `gw ingest`).

Maintains `01_catalog/source_registry.json` so that files moved, renamed,
duplicated, added, modified in place, deleted, or later restored inside
`sources/` (for example, after syncing a remote Google Drive folder) never
renumber `fXXXX` / `SRC-XXXX` IDs, never trigger redundant OCR/extraction,
never silently destroy historical evidence, and automatically keep every
downstream ledger, extraction cache, Markdown profile, contradiction,
AUDIT_REPORT, Family Story bundle, and GEDCOM export in sync.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import sys
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

REGISTRY_SCHEMA_VERSION = "1.0.0"


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_nfc(path_str: str) -> str:
    return unicodedata.normalize("NFC", path_str.replace("\\", "/"))


def parse_id_num(file_id: str) -> int:
    m = re.match(r"^f(\d+)$", str(file_id or ""))
    return int(m.group(1)) if m else 0


def format_file_id(num: int) -> str:
    return f"f{num:04d}"


def file_id_to_src_id(file_id: str) -> str:
    num = parse_id_num(file_id)
    return f"SRC-{num:04d}" if num > 0 else str(file_id)


def yaml_quote(val: str) -> str:
    return json.dumps(str(val), ensure_ascii=False)


def atomic_write_text(path: str | Path, content: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: str | Path, data: Any, indent: int = 2) -> None:
    atomic_write_text(path, json.dumps(data, indent=indent, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Registry load / bootstrap / queries
# ---------------------------------------------------------------------------

def registry_path(workspace: str | Path) -> Path:
    return Path(workspace) / "01_catalog" / "source_registry.json"


def load_registry(workspace: str | Path) -> dict[str, Any]:
    rp = registry_path(workspace)
    if not rp.is_file():
        return {}
    return json.loads(rp.read_text(encoding="utf-8"))


def get_tombstoned_info(workspace: str | Path) -> tuple[set[str], set[str], dict[str, Any]]:
    """Return (tombstoned_shas, tombstoned_paths, registry) for verify/story/state."""
    reg = load_registry(workspace)
    tomb_shas: set[str] = set()
    tomb_paths: set[str] = set()
    for sha, rec in reg.get("by_sha256", {}).items():
        if rec.get("archive_status", "present") != "present":
            tomb_shas.add(sha)
            cp = rec.get("canonical_path")
            if cp:
                tomb_paths.add(norm_nfc(cp))
            for hp in rec.get("path_history", []):
                if hp:
                    tomb_paths.add(norm_nfc(hp))
    return tomb_shas, tomb_paths, reg


def bootstrap_registry_from_manifest(
    workspace: str | Path,
    manifest: dict[str, Any] | None,
    now: str,
) -> dict[str, Any]:
    ws = Path(workspace)
    files = (manifest or {}).get("files", [])
    max_id = max((parse_id_num(f.get("id", "")) for f in files), default=0)
    by_sha: dict[str, dict[str, Any]] = {}
    id_to_sha: dict[str, str] = {}
    stat_cache: dict[str, dict[str, Any]] = {}

    for f in files:
        sha = f.get("sha256", "")
        fid = f.get("id", "")
        wp = norm_nfc(f.get("workspace_path") or f"sources/{f.get('rel_path', '')}")
        if not sha or not fid:
            continue
        id_to_sha[fid] = sha

        full = ws / wp
        if full.is_file():
            try:
                st = full.stat()
                stat_cache[wp] = {
                    "size_bytes": st.st_size,
                    "mtime_ns": st.st_mtime_ns,
                    "sha256": sha,
                }
            except OSError:
                pass

        rec = by_sha.get(sha)
        if rec is None:
            canon_id = f.get("canonical_id") or fid
            rec = {
                "sha256": sha,
                "short_hash": sha[:12],
                "canonical_id": canon_id,
                "src_id": file_id_to_src_id(canon_id),
                "origin": f.get("origin", "user_archive"),
                "archive_status": "present",
                "canonical_path": wp if not f.get("is_duplicate") else "",
                "live_paths": [],
                "path_history": [],
                "member_ids": {},
                "id_aliases": [],
                "first_seen_at": now,
                "last_seen_at": now,
                "deleted_at": None,
                "restored_at": None,
                "superseded_by_sha256": None,
                "size_bytes": f.get("size_bytes", 0),
                "magic": f.get("magic", ""),
                "status": f.get("status", ""),
                "last_entry_snapshot": None,
            }
            by_sha[sha] = rec

        if wp not in rec["live_paths"]:
            rec["live_paths"].append(wp)
        if wp not in rec["path_history"]:
            rec["path_history"].append(wp)
        rec["member_ids"][wp] = fid
        if not f.get("is_duplicate"):
            rec["canonical_id"] = fid
            rec["src_id"] = file_id_to_src_id(fid)
            rec["canonical_path"] = wp
            rec["last_entry_snapshot"] = dict(f)

    for rec in by_sha.values():
        if not rec["canonical_path"] and rec["live_paths"]:
            rec["canonical_path"] = rec["live_paths"][0]

    return {
        "schema_version": REGISTRY_SCHEMA_VERSION,
        "updated_at": now,
        "next_id_num": max_id + 1,
        "by_sha256": by_sha,
        "id_to_sha256": id_to_sha,
        "path_redirects": {},
        "stat_cache": stat_cache,
    }


def load_or_init_registry(
    workspace: str | Path,
    prev_manifest: dict[str, Any] | None,
    now: str,
) -> tuple[dict[str, Any], bool]:
    rp = registry_path(workspace)
    if rp.is_file():
        reg = json.loads(rp.read_text(encoding="utf-8"))
        max_live = max((parse_id_num(f.get("id", "")) for f in (prev_manifest or {}).get("files", [])), default=0)
        max_reg = max((parse_id_num(k) for k in reg.get("id_to_sha256", {})), default=0)
        reg["next_id_num"] = max(int(reg.get("next_id_num", 1)), max_live + 1, max_reg + 1)
        reg.setdefault("by_sha256", {})
        reg.setdefault("id_to_sha256", {})
        reg.setdefault("path_redirects", {})
        reg.setdefault("stat_cache", {})
        return reg, False
    return bootstrap_registry_from_manifest(workspace, prev_manifest, now), True


# ---------------------------------------------------------------------------
# Similarity pairing & swap-safe simultaneous replacement
# ---------------------------------------------------------------------------

def path_similarity(old_path: str, new_path: str) -> tuple[int, int, int]:
    op = Path(old_path)
    np = Path(new_path)
    same_name = 1 if op.name == np.name else 0
    same_name_ci = 1 if op.name.lower() == np.name.lower() else 0
    old_parts = old_path.split("/")
    new_parts = new_path.split("/")
    shared_tokens = len(
        set(re.findall(r"[a-z0-9]+", old_path.lower()))
        & set(re.findall(r"[a-z0-9]+", new_path.lower()))
    )
    same_parent = 1 if op.parent == np.parent else 0
    return (same_name, same_name_ci, same_parent * 100 + shared_tokens + (10 if old_parts[-1:] == new_parts[-1:] else 0))


def pair_moved_paths(
    old_entries: list[dict[str, Any]],
    new_entries: list[dict[str, Any]],
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]]]:
    if not old_entries or not new_entries:
        return [], list(old_entries), list(new_entries)
    scored: list[tuple[tuple[int, int, int, int], int, int]] = []
    for oi, oe in enumerate(old_entries):
        is_canon = 1 if not oe.get("is_duplicate") else 0
        for ni, ne in enumerate(new_entries):
            sn, sn_ci, tok = path_similarity(oe["workspace_path"], ne["workspace_path"])
            scored.append(((sn, sn_ci, is_canon, tok), oi, ni))
    scored.sort(key=lambda x: (x[0], -x[1], -x[2]), reverse=True)
    used_o: set[int] = set()
    used_n: set[int] = set()
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for _, oi, ni in scored:
        if oi in used_o or ni in used_n:
            continue
        used_o.add(oi)
        used_n.add(ni)
        pairs.append((old_entries[oi], new_entries[ni]))
    rem_old = [oe for i, oe in enumerate(old_entries) if i not in used_o]
    rem_new = [ne for i, ne in enumerate(new_entries) if i not in used_n]
    return pairs, rem_old, rem_new


def compile_rename_regex(rename_map: dict[str, str]) -> re.Pattern[str] | None:
    clean = {k: v for k, v in rename_map.items() if k and v and k != v}
    if not clean:
        return None
    keys = sorted(clean.keys(), key=len, reverse=True)
    pattern = "|".join(re.escape(k) for k in keys)
    return re.compile(f"(?:{pattern})(?!/)")


def apply_simultaneous_replace(
    text: str,
    rename_map: dict[str, str],
    rx: re.Pattern[str] | None,
) -> tuple[str, int]:
    if rx is None or ("sources/" not in text and "research_sources/" not in text):
        return text, 0
    count = 0

    def _sub(m: re.Match[str]) -> str:
        nonlocal count
        val = m.group(0)
        new_val = rename_map.get(val, val)
        if new_val != val:
            count += 1
        return new_val

    return rx.sub(_sub, text), count


# ---------------------------------------------------------------------------
# Citation impact collector
# ---------------------------------------------------------------------------

def collect_citations_by_sha(
    workspace: str | Path,
    fallback_path_to_sha: dict[str, str] | None = None,
) -> dict[str, dict[str, list[str]]]:
    """Map sha256 -> {people, claims, contradictions, dna_matches}."""
    ws = Path(workspace)
    impact: dict[str, dict[str, set[str]]] = defaultdict(
        lambda: {"people": set(), "claims": set(), "contradictions": set(), "dna_matches": set()}
    )

    claims_path = ws / "03_knowledge" / "ledger" / "claims.jsonl"
    if claims_path.is_file():
        for line in claims_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            c = json.loads(line)
            cid = c.get("id", "")
            pid = c.get("person_id", "")
            for ev in c.get("evidence", []):
                sha = ev.get("sha256", "")
                if not sha and fallback_path_to_sha:
                    sha = fallback_path_to_sha.get(norm_nfc(ev.get("source_path", "")), "")
                if sha:
                    if cid:
                        impact[sha]["claims"].add(cid)
                    if pid:
                        impact[sha]["people"].add(pid)

    dna_path = ws / "03_knowledge" / "ledger" / "dna_matches.jsonl"
    if dna_path.is_file():
        for line in dna_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            did = d.get("id", "")
            sha = d.get("sha256", "")
            if not sha and fallback_path_to_sha:
                sha = fallback_path_to_sha.get(norm_nfc(d.get("source_path", "")), "")
            if sha:
                if did:
                    impact[sha]["dna_matches"].add(did)
                if d.get("tester_id"):
                    impact[sha]["people"].add(d["tester_id"])
                if d.get("match_person_id"):
                    impact[sha]["people"].add(d["match_person_id"])

    contras_dir = ws / "04_audit" / "contradictions"
    if contras_dir.is_dir():
        for xf in sorted(contras_dir.glob("X-*.md")):
            txt = xf.read_text(encoding="utf-8", errors="replace")
            m_id = re.search(r'^id:\s*"([^"]+)"', txt, re.M)
            m_pid = re.search(r'^person_id:\s*"([^"]+)"', txt, re.M)
            m_sides = re.search(r"^sides:\s*(\[.*\])\s*$", txt, re.M)
            if not m_sides:
                continue
            xid = m_id.group(1) if m_id else xf.name
            pid = m_pid.group(1) if m_pid else ""
            try:
                sides = json.loads(m_sides.group(1))
            except Exception:
                continue
            for s in sides:
                for sc in s.get("sources", []):
                    sha = sc.get("sha256", "")
                    if not sha and fallback_path_to_sha:
                        sha = fallback_path_to_sha.get(norm_nfc(sc.get("source_path", "")), "")
                    if sha:
                        impact[sha]["contradictions"].add(xid)
                        if pid:
                            impact[sha]["people"].add(pid)

    return {sha: {k: sorted(v) for k, v in buckets.items()} for sha, buckets in impact.items()}


# ---------------------------------------------------------------------------
# Core content-addressed ID assignment & diff computation (used by ingest.py)
# ---------------------------------------------------------------------------

def reconcile_scanned_files(
    workspace: str | Path,
    prev_manifest: dict[str, Any] | None,
    registry: dict[str, Any],
    scanned_files: list[dict[str, Any]],
    now: str,
) -> dict[str, Any]:
    """
    Reconcile scanned on-disk files (with `sha256`, `workspace_path`, `rel`,
    `full`, `origin`, `review_status`, `research_id`, `research_url`,
    `size_bytes`, `mtime_ns`) against `prev_manifest` and `registry`.

    Assigns permanent, monotonic `fXXXX` IDs, determines which records can reuse
    cached extraction metadata vs need Pass-2 extraction, detects moves,
    additions, duplicates, partial duplicate deletions, full deletions,
    resurrections, and in-place modifications, and updates `registry` in memory.
    """
    prev_files = (prev_manifest or {}).get("files", [])
    prev_by_path: dict[str, dict[str, Any]] = {
        norm_nfc(f.get("workspace_path") or f"sources/{f['rel_path']}"): f
        for f in prev_files
    }
    prev_by_sha: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in prev_files:
        if f.get("sha256"):
            prev_by_sha[f["sha256"]].append(f)

    prev_path_to_sha = {wp: f["sha256"] for wp, f in prev_by_path.items() if f.get("sha256")}
    citations_by_sha = collect_citations_by_sha(workspace, fallback_path_to_sha=prev_path_to_sha)

    disk_by_path: dict[str, dict[str, Any]] = {}
    disk_by_sha: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fe in scanned_files:
        wp = norm_nfc(fe["workspace_path"])
        fe = dict(fe)
        fe["workspace_path"] = wp
        fe["rel"] = norm_nfc(fe["rel"])
        disk_by_path[wp] = fe
        disk_by_sha[fe["sha256"]].append(fe)

    # Phase 1: Detect true in-place modifications (same path, old_sha gone, brand-new new_sha)
    superseded_map: dict[str, str] = {}
    replaced_from_map: dict[str, tuple[str, str]] = {}
    modified_events: list[dict[str, Any]] = []

    for wp, fe in sorted(disk_by_path.items()):
        old_entry = prev_by_path.get(wp)
        if old_entry is None:
            continue
        old_sha = old_entry.get("sha256", "")
        new_sha = fe["sha256"]
        if (
            old_sha
            and old_sha != new_sha
            and old_sha not in disk_by_sha
            and new_sha not in prev_by_sha
            and new_sha not in registry.get("by_sha256", {})
        ):
            superseded_map[old_sha] = new_sha
            replaced_from_map[new_sha] = (old_entry["id"], old_sha)
            modified_events.append({
                "path": wp,
                "old_id": old_entry["id"],
                "old_sha256": old_sha,
                "new_sha256": new_sha,
                "impact": citations_by_sha.get(old_sha, {"people": [], "claims": [], "contradictions": [], "dna_matches": []}),
            })

    next_id_num = int(registry.get("next_id_num", 1))

    def alloc_id() -> str:
        nonlocal next_id_num
        fid = format_file_id(next_id_num)
        next_id_num += 1
        return fid

    plan_entries: list[dict[str, Any]] = []
    path_rename_map: dict[str, str] = {}
    moved_events: list[dict[str, Any]] = []
    added_events: list[dict[str, Any]] = []
    duplicated_events: list[dict[str, Any]] = []
    partial_dup_deleted_events: list[dict[str, Any]] = []
    resurrected_events: list[dict[str, Any]] = []
    deleted_events: list[dict[str, Any]] = []
    touched_hashes: set[str] = set()
    newly_added_hashes: set[str] = set()
    dirty_people_add: set[str] = set()

    # Phase 2: Match live hashes on disk
    for sha, cur_fes in sorted(disk_by_sha.items()):
        # Preserve original walk order within group
        old_entries = prev_by_sha.get(sha, [])

        if old_entries:
            old_by_p = {norm_nfc(e["workspace_path"]): e for e in old_entries}
            group_plans: list[dict[str, Any]] = []
            unmatched_new_fes: list[dict[str, Any]] = []
            matched_old_paths: set[str] = set()

            # 2a. Exact path matches
            for fe in cur_fes:
                wp = fe["workspace_path"]
                if wp in old_by_p:
                    oe = old_by_p[wp]
                    matched_old_paths.add(wp)
                    group_plans.append({
                        "id": oe["id"],
                        "fe": fe,
                        "prev_record": dict(oe),
                        "needs_extract": False,
                        "was_canonical": not oe.get("is_duplicate"),
                    })
                else:
                    unmatched_new_fes.append(fe)

            unmatched_old = [e for e in old_entries if norm_nfc(e["workspace_path"]) not in matched_old_paths]

            # 2b. Pair moved copies
            pairs, rem_old, rem_new = pair_moved_paths(unmatched_old, unmatched_new_fes)
            for oe, fe in pairs:
                old_p = norm_nfc(oe["workspace_path"])
                new_p = fe["workspace_path"]
                path_rename_map[old_p] = new_p
                touched_hashes.add(sha)
                moved_events.append({
                    "id": oe["id"],
                    "sha256": sha,
                    "old_path": old_p,
                    "new_path": new_p,
                })
                group_plans.append({
                    "id": oe["id"],
                    "fe": fe,
                    "prev_record": dict(oe),
                    "needs_extract": False,
                    "was_canonical": not oe.get("is_duplicate"),
                })

            # Canonical election among surviving entries
            canon_plan = next((p for p in group_plans if p["was_canonical"]), None)
            promoted_from_deleted_canon = None
            if canon_plan is None and group_plans:
                group_plans.sort(key=lambda p: parse_id_num(p["id"]))
                canon_plan = group_plans[0]
                promoted_from_deleted_canon = next((e for e in rem_old if not e.get("is_duplicate")), None)
                if promoted_from_deleted_canon and canon_plan["prev_record"]:
                    pr = canon_plan["prev_record"]
                    if not pr.get("text_path") and promoted_from_deleted_canon.get("text_path"):
                        pr["text_path"] = promoted_from_deleted_canon["text_path"]
                        pr["text_chars"] = promoted_from_deleted_canon.get("text_chars", 0)
                        pr["extracted_media"] = promoted_from_deleted_canon.get("extracted_media", [])
                        pr["embedded_media_count"] = promoted_from_deleted_canon.get("embedded_media_count", 0)
                touched_hashes.add(sha)

            assert canon_plan is not None
            canon_id = canon_plan["id"]
            canon_rel = canon_plan["fe"]["rel"]
            canon_wp = canon_plan["fe"]["workspace_path"]

            # 2c. Leftover new paths = new duplicate copies
            for fe in rem_new:
                new_id = alloc_id()
                duplicated_events.append({
                    "id": new_id,
                    "canonical_id": canon_id,
                    "sha256": sha,
                    "path": fe["workspace_path"],
                    "duplicate_of": canon_wp,
                })
                cloned_prev = dict(canon_plan["prev_record"]) if canon_plan["prev_record"] else None
                if cloned_prev:
                    cloned_prev["text_path"] = ""
                    cloned_prev["text_chars"] = 0
                    cloned_prev["extracted_media"] = []
                    cloned_prev["embedded_media_count"] = 0
                group_plans.append({
                    "id": new_id,
                    "fe": fe,
                    "prev_record": cloned_prev,
                    "needs_extract": cloned_prev is None,
                    "was_canonical": False,
                })

            # 2d. Leftover old entries = partial duplicate deletion
            for oe in rem_old:
                old_p = norm_nfc(oe["workspace_path"])
                path_rename_map[old_p] = canon_wp
                touched_hashes.add(sha)
                partial_dup_deleted_events.append({
                    "removed_id": oe["id"],
                    "removed_path": old_p,
                    "surviving_id": canon_id,
                    "surviving_path": canon_wp,
                    "sha256": sha,
                })

            # 2e. Assign canonical/dup fields
            for p in group_plans:
                p["canonical_id"] = canon_id
                p["is_duplicate"] = p["id"] != canon_id
                p["duplicate_of"] = None if p["id"] == canon_id else canon_rel
                p["duplicate_count_in_corpus"] = len(group_plans)
                plan_entries.append(p)

        elif sha in registry.get("by_sha256", {}):
            # Case 2: Resurrection of a previously deleted / superseded hash!
            reg_rec = registry["by_sha256"][sha]
            old_canon_path = norm_nfc(reg_rec.get("canonical_path", ""))
            ordered_fes = list(cur_fes)
            match_idx = next((i for i, f in enumerate(ordered_fes) if f["workspace_path"] == old_canon_path), -1)
            if match_idx > 0:
                ordered_fes.insert(0, ordered_fes.pop(match_idx))

            fe0 = ordered_fes[0]
            restored_id = reg_rec["canonical_id"]
            snap = reg_rec.get("last_entry_snapshot")
            group_plans = [{
                "id": restored_id,
                "fe": fe0,
                "prev_record": dict(snap) if snap else None,
                "needs_extract": snap is None,
                "canonical_id": restored_id,
                "is_duplicate": False,
                "duplicate_of": None,
                "duplicate_count_in_corpus": len(ordered_fes),
            }]
            for extra_fe in ordered_fes[1:]:
                dup_id = alloc_id()
                cloned = dict(snap) if snap else None
                if cloned:
                    cloned["text_path"] = ""
                    cloned["text_chars"] = 0
                    cloned["extracted_media"] = []
                    cloned["embedded_media_count"] = 0
                group_plans.append({
                    "id": dup_id,
                    "fe": extra_fe,
                    "prev_record": cloned,
                    "needs_extract": cloned is None,
                    "canonical_id": restored_id,
                    "is_duplicate": True,
                    "duplicate_of": fe0["rel"],
                    "duplicate_count_in_corpus": len(ordered_fes),
                })

            if old_canon_path and old_canon_path != fe0["workspace_path"]:
                path_rename_map[old_canon_path] = fe0["workspace_path"]
            for hist_p in reg_rec.get("path_history", []):
                nh = norm_nfc(hist_p)
                if nh != fe0["workspace_path"] and nh not in disk_by_path:
                    path_rename_map.setdefault(nh, fe0["workspace_path"])

            touched_hashes.add(sha)
            resurrected_events.append({
                "id": restored_id,
                "sha256": sha,
                "previous_path": old_canon_path,
                "restored_path": fe0["workspace_path"],
            })
            plan_entries.extend(group_plans)

        else:
            # Case 3: Brand-new unique content!
            fe0 = cur_fes[0]
            new_id = alloc_id()
            replaces_info = replaced_from_map.get(sha)
            if replaces_info:
                for me in modified_events:
                    if me["new_sha256"] == sha:
                        me["new_id"] = new_id
            else:
                added_events.append({
                    "id": new_id,
                    "sha256": sha,
                    "path": fe0["workspace_path"],
                    "extra_copies": [f["workspace_path"] for f in cur_fes[1:]],
                    "size_bytes": fe0["size_bytes"],
                    "origin": fe0["origin"],
                })

            newly_added_hashes.add(sha)
            group_plans = [{
                "id": new_id,
                "fe": fe0,
                "prev_record": None,
                "needs_extract": True,
                "canonical_id": new_id,
                "is_duplicate": False,
                "duplicate_of": None,
                "duplicate_count_in_corpus": len(cur_fes),
                "replaces_id": replaces_info[0] if replaces_info else None,
                "replaces_sha256": replaces_info[1] if replaces_info else None,
            }]
            for extra_fe in cur_fes[1:]:
                dup_id = alloc_id()
                group_plans.append({
                    "id": dup_id,
                    "fe": extra_fe,
                    "prev_record": None,
                    "needs_extract": True,
                    "canonical_id": new_id,
                    "is_duplicate": True,
                    "duplicate_of": fe0["rel"],
                    "duplicate_count_in_corpus": len(cur_fes),
                    "replaces_id": None,
                    "replaces_sha256": None,
                })
            plan_entries.extend(group_plans)

    # Phase 3: Detect full deletions (previously live hash now absent from disk)
    for sha, old_entries in sorted(prev_by_sha.items()):
        if sha in disk_by_sha:
            continue
        canon_old = next((e for e in old_entries if not e.get("is_duplicate")), old_entries[0])
        is_superseded = sha in superseded_map
        touched_hashes.add(sha)
        impact = citations_by_sha.get(sha, {"people": [], "claims": [], "contradictions": [], "dna_matches": []})
        for pid in impact["people"]:
            dirty_people_add.add(pid)
        if not is_superseded:
            deleted_events.append({
                "id": canon_old["id"],
                "sha256": sha,
                "last_known_path": norm_nfc(canon_old["workspace_path"]),
                "all_old_paths": [norm_nfc(e["workspace_path"]) for e in old_entries],
                "impact": impact,
            })

    # Keep deterministic ordering by permanent numeric ID (user_archive then agent_research if newly bootstrapped, else ID order)
    plan_entries.sort(key=lambda p: parse_id_num(p["id"]))

    return {
        "plan_entries": plan_entries,
        "next_id_num": next_id_num,
        "superseded_map": superseded_map,
        "path_rename_map": path_rename_map,
        "moved_events": moved_events,
        "added_events": added_events,
        "duplicated_events": duplicated_events,
        "partial_dup_deleted_events": partial_dup_deleted_events,
        "deleted_events": deleted_events,
        "modified_events": modified_events,
        "resurrected_events": resurrected_events,
        "touched_hashes": touched_hashes,
        "newly_added_hashes": newly_added_hashes,
        "dirty_people_add": dirty_people_add,
        "citations_by_sha": citations_by_sha,
        "disk_by_path": disk_by_path,
    }


def finalize_registry_update(
    registry: dict[str, Any],
    records: list[dict[str, Any]],
    reconcile: dict[str, Any],
    now: str,
) -> list[dict[str, Any]]:
    """
    Update `registry` in-place from finalized manifest `records` and return
    the sorted `deleted_files` tombstone list for `manifest.json`.
    """
    live_by_sha: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        live_by_sha[rec["sha256"]].append(rec)

    disk_by_path = reconcile["disk_by_path"]
    superseded_map = reconcile["superseded_map"]
    path_rename_map = reconcile["path_rename_map"]
    deleted_events = reconcile["deleted_events"]
    citations_by_sha = reconcile["citations_by_sha"]

    new_stat_cache: dict[str, dict[str, Any]] = {}
    for wp, fe in disk_by_path.items():
        if fe.get("origin") == "user_archive":
            new_stat_cache[wp] = {
                "size_bytes": fe["size_bytes"],
                "mtime_ns": fe["mtime_ns"],
                "sha256": fe["sha256"],
            }

    for sha, entries in live_by_sha.items():
        canon = next((e for e in entries if not e.get("is_duplicate")), entries[0])
        r = registry["by_sha256"].get(sha)
        was_tombstoned = r is not None and r.get("archive_status") != "present"
        if r is None:
            r = {
                "sha256": sha,
                "short_hash": sha[:12],
                "canonical_id": canon["id"],
                "src_id": file_id_to_src_id(canon["id"]),
                "origin": canon.get("origin", "user_archive"),
                "archive_status": "present",
                "canonical_path": norm_nfc(canon["workspace_path"]),
                "live_paths": [],
                "path_history": [],
                "member_ids": {},
                "id_aliases": [],
                "first_seen_at": now,
                "last_seen_at": now,
                "deleted_at": None,
                "restored_at": None,
                "superseded_by_sha256": None,
                "size_bytes": canon.get("size_bytes", 0),
                "magic": canon.get("magic", ""),
                "status": canon.get("status", ""),
                "last_entry_snapshot": dict(canon),
            }
            registry["by_sha256"][sha] = r
        else:
            if r.get("canonical_id") and r["canonical_id"] != canon["id"]:
                if r["canonical_id"] not in r.setdefault("id_aliases", []):
                    r["id_aliases"].append(r["canonical_id"])
            r["canonical_id"] = canon["id"]
            r["src_id"] = file_id_to_src_id(canon["id"])
            r["archive_status"] = "present"
            r["canonical_path"] = norm_nfc(canon["workspace_path"])
            r["last_seen_at"] = now
            r["deleted_at"] = None
            r["superseded_by_sha256"] = None
            if was_tombstoned:
                r["restored_at"] = now
            r["size_bytes"] = canon.get("size_bytes", r.get("size_bytes", 0))
            r["magic"] = canon.get("magic", r.get("magic", ""))
            r["status"] = canon.get("status", r.get("status", ""))
            r["last_entry_snapshot"] = dict(canon)

        r["live_paths"] = [norm_nfc(e["workspace_path"]) for e in entries]
        for e in entries:
            wp = norm_nfc(e["workspace_path"])
            if wp not in r["path_history"]:
                r["path_history"].append(wp)
            r["member_ids"][wp] = e["id"]
            registry["id_to_sha256"][e["id"]] = sha

    # Mark tombstones for hashes not currently live
    for sha, r in registry["by_sha256"].items():
        if sha in live_by_sha:
            continue
        if sha in superseded_map:
            r["archive_status"] = "superseded"
            r["superseded_by_sha256"] = superseded_map[sha]
            if not r.get("deleted_at"):
                r["deleted_at"] = now
            r["live_paths"] = []
        elif r.get("archive_status", "present") == "present":
            r["archive_status"] = "deleted"
            r["deleted_at"] = now
            r["live_paths"] = []

    # Re-chain existing redirects BEFORE inserting this sync's moves (prevents double-hopping!)
    redirects: dict[str, dict[str, Any]] = registry.setdefault("path_redirects", {})
    for prev_old, rinfo in list(redirects.items()):
        cur_t = rinfo.get("current_path")
        if cur_t and cur_t in path_rename_map:
            rinfo["current_path"] = path_rename_map[cur_t]
            rinfo["updated_at"] = now
    for old_p, new_p in path_rename_map.items():
        if old_p in disk_by_path:
            redirects.pop(old_p, None)
            continue
        sha = disk_by_path[new_p]["sha256"] if new_p in disk_by_path else ""
        cid = registry["by_sha256"][sha]["canonical_id"] if sha in registry["by_sha256"] else ""
        redirects[old_p] = {
            "current_path": new_p,
            "sha256": sha,
            "canonical_id": cid,
            "status": "moved",
            "updated_at": now,
        }
    for prev_old in list(redirects.keys()):
        if prev_old in disk_by_path:
            del redirects[prev_old]
    for de in deleted_events:
        for old_p in de["all_old_paths"]:
            if old_p not in disk_by_path:
                redirects[old_p] = {
                    "current_path": None,
                    "sha256": de["sha256"],
                    "canonical_id": de["id"],
                    "status": "deleted",
                    "updated_at": now,
                }

    registry["next_id_num"] = reconcile["next_id_num"]
    registry["updated_at"] = now
    registry["stat_cache"] = new_stat_cache

    deleted_files_list: list[dict[str, Any]] = []
    for sha, r in sorted(registry["by_sha256"].items(), key=lambda kv: parse_id_num(kv[1].get("canonical_id", ""))):
        if r.get("archive_status", "present") != "present":
            deleted_files_list.append({
                "id": r["canonical_id"],
                "sha256": sha,
                "last_known_path": r.get("canonical_path", ""),
                "archive_status": r["archive_status"],
                "deleted_at": r.get("deleted_at"),
                "superseded_by_sha256": r.get("superseded_by_sha256"),
                "status": r.get("status", ""),
                "size_bytes": r.get("size_bytes", 0),
                "impact": citations_by_sha.get(sha, {"people": [], "claims": [], "contradictions": [], "dna_matches": []}),
            })
    return deleted_files_list


# ---------------------------------------------------------------------------
# Downstream propagation across Split-SSoT & published artifacts
# ---------------------------------------------------------------------------

def resolve_live_path_for_evidence(
    ev_path: str,
    sha: str,
    registry: dict[str, Any],
    rename_map: dict[str, str],
) -> tuple[str, str | None, str | None]:
    rec = registry.get("by_sha256", {}).get(sha)
    if rec is None:
        return rename_map.get(ev_path, ev_path), None, None
    status = rec.get("archive_status", "present")
    if status == "present":
        live_paths = rec.get("live_paths", [])
        if ev_path in live_paths:
            return ev_path, None, None
        mapped = rename_map.get(ev_path)
        if mapped and mapped in live_paths:
            return mapped, None, None
        return rec.get("canonical_path") or (live_paths[0] if live_paths else ev_path), None, None
    if status == "superseded":
        return ev_path, "source_modified_reverify", rec.get("superseded_by_sha256")
    return ev_path, "missing_from_sources", None


def propagate_reconciliation(
    workspace: str | Path,
    registry: dict[str, Any],
    prev_manifest: dict[str, Any] | None,
    new_manifest: dict[str, Any],
    reconcile: dict[str, Any],
    now: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    Propagate all moves, promotions, tombstones, resurrections, in-place edits,
    and missing DNA `sha256` links across the entire Split-SSoT workspace.
    """
    ws = Path(workspace)
    rename_map: dict[str, str] = reconcile["path_rename_map"]
    touched_hashes: set[str] = reconcile["touched_hashes"]
    rx = compile_rename_regex(rename_map)

    prev_by_path = {
        norm_nfc(f.get("workspace_path") or f"sources/{f['rel_path']}"): f
        for f in (prev_manifest or {}).get("files", [])
    }
    live_by_path = {
        norm_nfc(f.get("workspace_path") or f"sources/{f['rel_path']}"): f
        for f in new_manifest.get("files", [])
    }

    # 1. Update 02_extractions/by_hash/<sha12>.md for touched hashes
    by_hash_updated = 0
    by_hash_dir = ws / "02_extractions" / "by_hash"
    if by_hash_dir.is_dir() and touched_hashes:
        for sha in sorted(touched_hashes):
            rec = registry.get("by_sha256", {}).get(sha)
            if not rec:
                continue
            md_path = by_hash_dir / f"{sha[:12]}.md"
            if not md_path.is_file():
                continue
            orig = md_path.read_text(encoding="utf-8", errors="replace")
            if not orig.startswith("---\n") or "\n---\n" not in orig:
                continue
            fm_raw, body = orig.split("\n---\n", 1)
            fm_lines = fm_raw.splitlines()

            new_canon_id = rec["canonical_id"]
            new_path = rec["canonical_path"]
            arch_status = rec.get("archive_status", "present")

            old_source_path = None
            for ln in fm_lines:
                if ln.startswith("source_path:"):
                    raw_v = ln[len("source_path:"):].strip()
                    try:
                        old_source_path = json.loads(raw_v) if raw_v.startswith('"') else raw_v.strip("'")
                    except Exception:
                        old_source_path = raw_v.strip('"').strip("'")
                    break

            out_lines: list[str] = []
            seen_arch = seen_del = seen_sup = False
            for ln in fm_lines:
                if ln.startswith("canonical_source_id:"):
                    # Keep RES-YYYY-NNNN canonical IDs on agent_research extractions
                    raw_cid = ln[len("canonical_source_id:"):].strip().strip('"').strip("'")
                    if raw_cid.startswith("RES-"):
                        out_lines.append(ln)
                    else:
                        out_lines.append(f"canonical_source_id: {yaml_quote(new_canon_id)}")
                elif ln.startswith("source_path:"):
                    out_lines.append(f"source_path: {yaml_quote(new_path)}")
                elif ln.startswith("archive_status:"):
                    seen_arch = True
                    if arch_status == "present":
                        continue
                    sval = "missing_from_sources" if arch_status == "deleted" else "superseded"
                    out_lines.append(f"archive_status: {yaml_quote(sval)}")
                elif ln.startswith("deleted_at:"):
                    seen_del = True
                    if arch_status == "present":
                        continue
                    out_lines.append(f"deleted_at: {yaml_quote(rec.get('deleted_at') or now)}")
                elif ln.startswith("superseded_by_sha256:"):
                    seen_sup = True
                    if arch_status != "superseded" or not rec.get("superseded_by_sha256"):
                        continue
                    out_lines.append(f"superseded_by_sha256: {yaml_quote(rec['superseded_by_sha256'])}")
                elif re.match(r'^\s+citation:\s*"(?:sources|research_sources)/', ln):
                    m_cit = re.match(r'^(\s+citation:\s*)"(.*)"\s*$', ln)
                    if m_cit:
                        try:
                            cit_val = json.loads(f'"{m_cit.group(2)}"')
                        except Exception:
                            cit_val = m_cit.group(2)
                        if cit_val == old_source_path:
                            out_lines.append(f"{m_cit.group(1)}{yaml_quote(new_path)}")
                        elif cit_val in rename_map:
                            out_lines.append(f"{m_cit.group(1)}{yaml_quote(rename_map[cit_val])}")
                        else:
                            out_lines.append(ln)
                    else:
                        out_lines.append(ln)
                else:
                    out_lines.append(ln)

            if arch_status in ("deleted", "superseded"):
                sval = "missing_from_sources" if arch_status == "deleted" else "superseded"
                if not seen_arch:
                    out_lines.append(f"archive_status: {yaml_quote(sval)}")
                if not seen_del:
                    out_lines.append(f"deleted_at: {yaml_quote(rec.get('deleted_at') or now)}")
                if arch_status == "superseded" and rec.get("superseded_by_sha256") and not seen_sup:
                    out_lines.append(f"superseded_by_sha256: {yaml_quote(rec['superseded_by_sha256'])}")

            new_text = "\n".join(out_lines) + "\n---\n" + body
            if new_text != orig:
                by_hash_updated += 1
                if not dry_run:
                    atomic_write_text(md_path, new_text)

    # 2. Update 03_knowledge/ledger/claims.jsonl
    claims_updated = 0
    claims_path = ws / "03_knowledge" / "ledger" / "claims.jsonl"
    if claims_path.is_file():
        new_lines: list[str] = []
        for ln in claims_path.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            cl = json.loads(ln)
            c_changed = False
            for ev in cl.get("evidence", []):
                sha = ev.get("sha256", "")
                old_sp = norm_nfc(ev.get("source_path", ""))
                if not sha and old_sp:
                    mf = prev_by_path.get(old_sp) or live_by_path.get(rename_map.get(old_sp, old_sp))
                    if mf and mf.get("sha256"):
                        sha = mf["sha256"]
                        ev["sha256"] = sha
                        c_changed = True
                if sha:
                    new_sp, arch_st, sup_sha = resolve_live_path_for_evidence(old_sp, sha, registry, rename_map)
                    if new_sp != ev.get("source_path", ""):
                        ev["source_path"] = new_sp
                        c_changed = True
                    if arch_st:
                        if ev.get("archive_status") != arch_st:
                            ev["archive_status"] = arch_st
                            c_changed = True
                        if sup_sha and ev.get("superseded_by_sha256") != sup_sha:
                            ev["superseded_by_sha256"] = sup_sha
                            c_changed = True
                        elif not sup_sha and "superseded_by_sha256" in ev:
                            del ev["superseded_by_sha256"]
                            c_changed = True
                    else:
                        if "archive_status" in ev:
                            del ev["archive_status"]
                            c_changed = True
                        if "superseded_by_sha256" in ev:
                            del ev["superseded_by_sha256"]
                            c_changed = True
                elif old_sp in rename_map:
                    ev["source_path"] = rename_map[old_sp]
                    c_changed = True

            ain = cl.get("anti_inflation_notes", "")
            if ain and "sources/" in ain:
                new_ain, cnt = apply_simultaneous_replace(ain, rename_map, rx)
                if cnt > 0:
                    cl["anti_inflation_notes"] = new_ain
                    c_changed = True

            if c_changed:
                claims_updated += 1
            new_lines.append(json.dumps(cl, ensure_ascii=False))
        if claims_updated > 0 and not dry_run:
            atomic_write_text(claims_path, "\n".join(new_lines) + "\n")

    # 3. Update & backfill 03_knowledge/ledger/dna_matches.jsonl
    dna_updated = 0
    dna_backfilled = 0
    dna_path = ws / "03_knowledge" / "ledger" / "dna_matches.jsonl"
    if dna_path.is_file():
        new_lines = []
        for ln in dna_path.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            d = json.loads(ln)
            d_changed = False
            sp = norm_nfc(d.get("source_path", ""))
            sha = d.get("sha256", "")
            if not sha and sp:
                mf = prev_by_path.get(sp) or live_by_path.get(rename_map.get(sp, sp))
                if mf and mf.get("sha256"):
                    sha = mf["sha256"]
                    d["sha256"] = sha
                    if not d.get("source_id"):
                        d["source_id"] = file_id_to_src_id(mf.get("canonical_id", mf["id"]))
                    d_changed = True
                    dna_backfilled += 1
            if sha:
                new_sp, arch_st, sup_sha = resolve_live_path_for_evidence(sp, sha, registry, rename_map)
                if new_sp != d.get("source_path", ""):
                    d["source_path"] = new_sp
                    d_changed = True
                if arch_st:
                    if d.get("archive_status") != arch_st:
                        d["archive_status"] = arch_st
                        d_changed = True
                    if sup_sha and d.get("superseded_by_sha256") != sup_sha:
                        d["superseded_by_sha256"] = sup_sha
                        d_changed = True
                    elif not sup_sha and "superseded_by_sha256" in d:
                        del d["superseded_by_sha256"]
                        d_changed = True
                else:
                    if "archive_status" in d:
                        del d["archive_status"]
                        d_changed = True
                    if "superseded_by_sha256" in d:
                        del d["superseded_by_sha256"]
                        d_changed = True
            elif sp in rename_map:
                d["source_path"] = rename_map[sp]
                d_changed = True
            if d_changed:
                dna_updated += 1
            new_lines.append(json.dumps(d, ensure_ascii=False))
        if dna_updated > 0 and not dry_run:
            atomic_write_text(dna_path, "\n".join(new_lines) + "\n")

    # 4. Update 04_audit/contradictions/X-*.md (sides JSON + markdown body)
    contradictions_updated = 0
    contras_dir = ws / "04_audit" / "contradictions"
    if contras_dir.is_dir():
        for xf in sorted(contras_dir.glob("X-*.md")):
            orig = xf.read_text(encoding="utf-8", errors="replace")
            if not orig.startswith("---\n") or "\n---\n" not in orig:
                continue
            fm_raw, body = orig.split("\n---\n", 1)
            fm_lines = fm_raw.splitlines()
            new_fm_lines: list[str] = []
            f_changed = False
            for ln in fm_lines:
                if ln.startswith("sides:"):
                    try:
                        sides = json.loads(ln[len("sides:"):].strip())
                        s_changed = False
                        for side in sides:
                            for sc in side.get("sources", []):
                                sha = sc.get("sha256", "")
                                old_sp = norm_nfc(sc.get("source_path", ""))
                                if not sha and old_sp:
                                    mf = prev_by_path.get(old_sp) or live_by_path.get(rename_map.get(old_sp, old_sp))
                                    if mf and mf.get("sha256"):
                                        sha = mf["sha256"]
                                        sc["sha256"] = sha
                                        s_changed = True
                                if sha:
                                    new_sp, arch_st, sup_sha = resolve_live_path_for_evidence(old_sp, sha, registry, rename_map)
                                    if new_sp != sc.get("source_path", ""):
                                        sc["source_path"] = new_sp
                                        s_changed = True
                                    if arch_st:
                                        if sc.get("archive_status") != arch_st:
                                            sc["archive_status"] = arch_st
                                            s_changed = True
                                        if sup_sha and sc.get("superseded_by_sha256") != sup_sha:
                                            sc["superseded_by_sha256"] = sup_sha
                                            s_changed = True
                                        elif not sup_sha and "superseded_by_sha256" in sc:
                                            del sc["superseded_by_sha256"]
                                            s_changed = True
                                    else:
                                        if "archive_status" in sc:
                                            del sc["archive_status"]
                                            s_changed = True
                                        if "superseded_by_sha256" in sc:
                                            del sc["superseded_by_sha256"]
                                            s_changed = True
                                elif old_sp in rename_map:
                                    sc["source_path"] = rename_map[old_sp]
                                    s_changed = True
                        if s_changed:
                            f_changed = True
                            new_fm_lines.append("sides: " + json.dumps(sides, ensure_ascii=False))
                        else:
                            new_fm_lines.append(ln)
                    except Exception:
                        new_fm_lines.append(ln)
                else:
                    new_fm_lines.append(ln)

            new_body, b_cnt = apply_simultaneous_replace(body, rename_map, rx)
            if b_cnt > 0:
                f_changed = True
            if f_changed:
                contradictions_updated += 1
                if not dry_run:
                    atomic_write_text(xf, "\n".join(new_fm_lines) + "\n---\n" + new_body)

    # 5. Simultaneous path updates across Markdown knowledge/audit/research docs
    def _update_dir(rel_dir: str, pattern: str = "*.md") -> int:
        d = ws / rel_dir
        if not d.is_dir() or rx is None:
            return 0
        cnt_files = 0
        for fp in sorted(d.glob(pattern)):
            orig = fp.read_text(encoding="utf-8", errors="replace")
            nt, c = apply_simultaneous_replace(orig, rename_map, rx)
            if c > 0:
                cnt_files += 1
                if not dry_run:
                    atomic_write_text(fp, nt)
        return cnt_files

    people_updated = _update_dir("03_knowledge/people")
    other_md_updated = (
        _update_dir("03_knowledge/families")
        + _update_dir("03_knowledge/places")
        + _update_dir("04_audit/proof_arguments")
        + _update_dir("04_audit/weak_claims")
        + _update_dir("05_research_log/human_packets")
    )

    # 6. Update 06_published/AUDIT_REPORT.md paths & accounting tables
    audit_report_changed = _update_audit_report(ws, new_manifest, rename_map, rx, dry_run=dry_run)

    # 7. Update 06_published/family_tree.ged paths
    ged_replacements = 0
    ged_path = ws / "06_published" / "family_tree.ged"
    if ged_path.is_file() and rx is not None:
        orig = ged_path.read_text(encoding="utf-8", errors="replace")
        nt, ged_replacements = apply_simultaneous_replace(orig, rename_map, rx)
        if ged_replacements > 0 and not dry_run:
            atomic_write_text(ged_path, nt)

    # 8. Update 01_catalog/media_subagent_queue.json paths/IDs for moved/deleted items
    mq_path = ws / "01_catalog" / "media_subagent_queue.json"
    if mq_path.is_file():
        mq = json.loads(mq_path.read_text(encoding="utf-8"))
        live_canon_by_sha = {f["sha256"]: f for f in new_manifest.get("files", []) if not f.get("is_duplicate")}
        new_items: list[dict[str, Any]] = []
        changed_mq = False
        for batch in mq.get("batches_of_3", []):
            for it in batch:
                sha = it.get("sha256", "")
                mf = live_canon_by_sha.get(sha)
                if mf is None:
                    changed_mq = True
                    continue
                new_it = dict(it)
                if new_it.get("id") != mf["id"] or new_it.get("source_path") != mf["workspace_path"]:
                    new_it["id"] = mf["id"]
                    new_it["source_path"] = mf["workspace_path"]
                    changed_mq = True
                new_items.append(new_it)
        if changed_mq and not dry_run:
            mq["pending_count"] = len(new_items)
            mq["batches_of_3"] = [new_items[i : i + 3] for i in range(0, len(new_items), 3)]
            atomic_write_json(mq_path, mq)

    artifacts = {
        "by_hash_files": by_hash_updated,
        "claims_rows": claims_updated,
        "dna_matches_rows": dna_updated,
        "dna_matches_backfilled_sha": dna_backfilled,
        "contradiction_files": contradictions_updated,
        "people_files": people_updated,
        "other_markdown_files": other_md_updated,
        "audit_report_changed": audit_report_changed,
        "gedcom_replacements": ged_replacements,
    }

    has_changes = bool(
        reconcile["moved_events"]
        or reconcile["added_events"]
        or reconcile["duplicated_events"]
        or reconcile["partial_dup_deleted_events"]
        or reconcile["deleted_events"]
        or reconcile["modified_events"]
        or reconcile["resurrected_events"]
        or dna_backfilled > 0
        or by_hash_updated > 0
        or claims_updated > 0
        or contradictions_updated > 0
    )

    if not dry_run and has_changes:
        hist_path = ws / "01_catalog" / "sync_history.jsonl"
        hist_row = {
            "ts": now,
            "counts": {
                "moved": len(reconcile["moved_events"]),
                "added": len(reconcile["added_events"]),
                "duplicated": len(reconcile["duplicated_events"]),
                "partial_duplicate_deleted": len(reconcile["partial_dup_deleted_events"]),
                "deleted": len(reconcile["deleted_events"]),
                "modified_in_place": len(reconcile["modified_events"]),
                "resurrected": len(reconcile["resurrected_events"]),
            },
            "artifacts_updated": artifacts,
            "moved": reconcile["moved_events"],
            "added": reconcile["added_events"],
            "duplicated": reconcile["duplicated_events"],
            "partial_duplicate_deleted": reconcile["partial_dup_deleted_events"],
            "deleted": reconcile["deleted_events"],
            "modified_in_place": reconcile["modified_events"],
            "resurrected": reconcile["resurrected_events"],
        }
        hist_path.parent.mkdir(parents=True, exist_ok=True)
        with open(hist_path, "a", encoding="utf-8") as hf:
            hf.write(json.dumps(hist_row, ensure_ascii=False) + "\n")
        atomic_write_text(
            ws / "01_catalog" / "last_sync_report.md",
            render_sync_report(reconcile, new_manifest, artifacts, now, dry_run=False),
        )

    return artifacts


def _update_audit_report(
    ws: Path,
    manifest: dict[str, Any],
    rename_map: dict[str, str],
    rx: re.Pattern[str] | None,
    dry_run: bool,
) -> bool:
    rp = ws / "06_published" / "AUDIT_REPORT.md"
    if not rp.is_file():
        return False
    orig = rp.read_text(encoding="utf-8", errors="replace")
    txt, _ = apply_simultaneous_replace(orig, rename_map, rx)

    # Update structured accounting rows if present in standard AUDIT_REPORT format
    files = manifest.get("files", [])
    approved = [f for f in files if f.get("origin") == "user_archive" or f.get("review_status") == "accepted"]
    user_cnt = sum(1 for f in approved if f.get("origin") == "user_archive")
    res_cnt = sum(1 for f in approved if f.get("origin") == "agent_research")
    by_sha: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in approved:
        by_sha[f["sha256"]].append(f)
    tot = len(approved)
    uniq = len(by_sha)
    dups = tot - uniq
    dgrps = sum(1 for v in by_sha.values() if len(v) > 1)
    by_hash_dir = ws / "02_extractions" / "by_hash"
    cached_shorts = {fn[:-3] for fn in os.listdir(by_hash_dir) if fn.endswith(".md")} if by_hash_dir.is_dir() else set()
    cached = sum(1 for s in by_sha if s[:12] in cached_shorts)
    uncached = uniq - cached
    junk_c = manifest.get("excluded_os_junk_count", 0)
    lock_c = len(manifest.get("excluded_office_lockfiles", []))
    empty_c = len(manifest.get("empty_directories", []))

    txt = re.sub(
        r"^\| Total Real Archive Files \|[^\n]+$",
        lambda _m: f"| Total Real Archive Files | {tot:,} | Sum of all real non-junk files in `sources/` ({user_cnt:,}) + `research_sources/` ({res_cnt} accepted) (`{tot}` total) |",
        txt,
        flags=re.M,
    )
    txt = re.sub(
        r"^\| Unique Content Files \(SHA-256\) \|[^\n]+$",
        lambda _m: f"| Unique Content Files (SHA-256) | {uniq:,} | Deduplicated into single canonical extraction targets |",
        txt,
        flags=re.M,
    )
    txt = re.sub(
        r"^\| Exact SHA-256 Duplicates \|[^\n]+$",
        lambda _m: f"| Exact SHA-256 Duplicates | {dups:,} | Across {dgrps} duplicate groups; collapsed to 1 source under Anti-Inflation |",
        txt,
        flags=re.M,
    )
    txt = re.sub(
        r"^\| Cached Content Extractions \|[^\n]+$",
        lambda _m: f"| Cached Content Extractions | {cached:,} | Text, multimodal OCR/paleography, and visual transcriptions |",
        txt,
        flags=re.M,
    )
    txt = re.sub(
        r"^\| Uncached Special Files \| [0-9,]+ \|",
        lambda _m: f"| Uncached Special Files | {uncached:,} |",
        txt,
        flags=re.M,
    )
    txt = re.sub(
        r"^\| Excluded OS Junk / Office Lockfiles / Empty Dirs \|[^\n]+$",
        lambda _m: f"| Excluded OS Junk / Office Lockfiles / Empty Dirs | {junk_c} / {lock_c} / {empty_c} | Non-archival filesystem artifacts excluded deterministically |",
        txt,
        flags=re.M,
    )

    del_files = manifest.get("deleted_files", [])
    del_c = len(del_files)
    cited_del_c = sum(1 for d in del_files if any(d.get("impact", {}).values()))
    tomb_row = f"| Tombstoned / Missing Sources | {del_c:,} | Deleted or superseded in `sources/` ({cited_del_c} cited; cached extractions & thumbnails preserved) |"
    if re.search(r"^\| Tombstoned / Missing Sources \|[^\n]+$", txt, flags=re.M):
        if del_c > 0:
            txt = re.sub(r"^\| Tombstoned / Missing Sources \|[^\n]+$", lambda _m: tomb_row, txt, flags=re.M)
        else:
            txt = re.sub(r"^\| Tombstoned / Missing Sources \|[^\n]+\n", "", txt, flags=re.M)
    elif del_c > 0:
        txt = re.sub(
            r"(^\| Excluded OS Junk / Office Lockfiles / Empty Dirs \|[^\n]+$)",
            lambda m: m.group(1) + "\n" + tomb_row,
            txt,
            flags=re.M,
        )

    pii_list = [
        {"path": f["workspace_path"], "warnings": f["pii_warnings"]}
        for f in approved
        if f.get("pii_warnings")
    ]
    pii_block = (
        "\n".join(
            f"- `{p['path']}` — flagged warnings: " + ", ".join(f"`{w}`" for w in p["warnings"])
            for p in pii_list
        )
        if pii_list
        else "- None detected."
    )
    txt = re.sub(
        r"(### Sensitive PII Warnings \(Review Before Sharing Raw Sources\)\n\n)(?:- [^\n]+\n)+",
        lambda m: m.group(1) + pii_block + "\n",
        txt,
    )

    changed = txt != orig
    if changed and not dry_run:
        atomic_write_text(rp, txt)
    return changed


def render_sync_report(
    reconcile: dict[str, Any],
    manifest: dict[str, Any],
    artifacts: dict[str, Any],
    now: str,
    dry_run: bool,
) -> str:
    lines = [
        "# Last Source Sync Report",
        "",
        f"- **Timestamp (UTC):** `{now}`",
        f"- **Mode:** `{'dry-run' if dry_run else 'applied'}`",
        f"- **Live archive totals:** {manifest.get('user_archive_files', 0):,} user archive + {manifest.get('agent_research_files', 0)} agent research ({manifest.get('unique_files', 0):,} unique SHA-256 hashes)",
        f"- **Deleted tombstones preserved:** {manifest.get('deleted_files_count', 0)}",
        "",
        "## Change Summary",
        "",
        "| Category | Count |",
        "|---|---:|",
        f"| Moved / Renamed (ID & extractions preserved) | {len(reconcile['moved_events'])} |",
        f"| Added (new unique content) | {len(reconcile['added_events'])} |",
        f"| Added Duplicates | {len(reconcile['duplicated_events'])} |",
        f"| Partial Duplicate Deleted (repointed to survivor) | {len(reconcile['partial_dup_deleted_events'])} |",
        f"| Modified In Place (old hash superseded; re-verify) | {len(reconcile['modified_events'])} |",
        f"| Deleted (tombstoned non-destructively) | {len(reconcile['deleted_events'])} |",
        f"| Resurrected (restored original ID) | {len(reconcile['resurrected_events'])} |",
        "",
        "## Downstream Artifacts Updated",
        "",
        f"- `02_extractions/by_hash/`: {artifacts['by_hash_files']} files",
        f"- `03_knowledge/ledger/claims.jsonl`: {artifacts['claims_rows']} claims",
        f"- `03_knowledge/ledger/dna_matches.jsonl`: {artifacts['dna_matches_rows']} rows (backfilled SHA-256: {artifacts['dna_matches_backfilled_sha']})",
        f"- `03_knowledge/people/`: {artifacts['people_files']} files",
        f"- `04_audit/contradictions/`: {artifacts['contradiction_files']} files",
        f"- Other Markdown docs: {artifacts['other_markdown_files']} files",
        f"- `06_published/AUDIT_REPORT.md`: {'updated' if artifacts['audit_report_changed'] else 'unchanged'}",
        f"- `06_published/family_tree.ged`: {artifacts['gedcom_replacements']} path replacements",
        "",
    ]
    for title, key, fmt in [
        ("Moved / Renamed Files", "moved_events", lambda x: f"- `{x['id']}` (`{x['sha256'][:12]}`): `{x['old_path']}` → `{x['new_path']}`"),
        ("Added Files", "added_events", lambda x: f"- `{x['id']}` (`{x['sha256'][:12]}`): `{x['path']}`"),
        ("Added Duplicates", "duplicated_events", lambda x: f"- `{x['id']}` → duplicate of `{x['canonical_id']}`: `{x['path']}`"),
        ("Partial Duplicates Removed", "partial_dup_deleted_events", lambda x: f"- `{x['removed_id']}` (`{x['removed_path']}`) → `{x['surviving_path']}`"),
        ("Modified In Place (Re-verify Citations)", "modified_events", lambda x: f"- `{x['path']}` (`{x['old_sha256'][:12]}` → `{x['new_sha256'][:12]}`) | affected: {', '.join(x['impact']['claims'] + x['impact']['contradictions'] + x['impact']['dna_matches']) or 'none cited'}"),
        ("Deleted Files (Tombstoned)", "deleted_events", lambda x: f"- `{x['id']}` (`{x['sha256'][:12]}`): `{x['last_known_path']}` | affected: {', '.join(x['impact']['claims'] + x['impact']['contradictions'] + x['impact']['dna_matches']) or 'none cited'}"),
        ("Resurrected Files", "resurrected_events", lambda x: f"- `{x['id']}` (`{x['sha256'][:12]}`): `{x['previous_path']}` → `{x['restored_path']}`"),
    ]:
        items = reconcile[key]
        if items:
            lines.append(f"## {title}")
            lines.append("")
            for it in items:
                lines.append(fmt(it))
            lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# `gw sync-sources` CLI entrypoint
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Reconcile genealogy workspace after syncing/moving/adding/deleting files in sources/."
    )
    parser.add_argument("--workspace", required=True, help="Workspace root directory")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files")
    parser.add_argument("--fast", action="store_true", help="Skip re-hashing unchanged (path, size, mtime) files")
    parser.add_argument("--force-reextract", action="store_true", help="Re-run format text extraction on unchanged files")
    parser.add_argument("--rebuild", action="store_true", help="Also run sync-state, build-story, workbench --build-only, and export-gedcom")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = parser.parse_args(argv)

    script_dir = os.path.dirname(os.path.abspath(__file__))
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)

    import ingest  # noqa: E402

    ws = os.path.abspath(args.workspace)
    summary = ingest.run_ingest_workspace(
        ws_root=ws,
        fast=args.fast,
        dry_run=args.dry_run,
        force_reextract=args.force_reextract,
        propagate=True,
        quiet=args.json,
    )

    if args.rebuild and not args.dry_run:
        import build_story_site  # noqa: E402
        import export_gedcom  # noqa: E402
        import state_graph  # noqa: E402
        import workbench_server  # noqa: E402

        summary["sync_state"] = state_graph.sync_state(ws)
        summary["story_site"] = build_story_site.build_story_site(ws, quiet=args.json)
        summary["workbench_dir"] = workbench_server.build_workbench_assets(ws)
        summary["gedcom_path"] = export_gedcom.export_gedcom(ws)

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
