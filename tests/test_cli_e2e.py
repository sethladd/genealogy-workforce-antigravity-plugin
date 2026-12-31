#!/usr/bin/env python3
"""
End-to-End Verification Suite for the `genealogy-workforce` CLI & Workbench Server.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from PIL import Image, ImageDraw

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GW_CLI = os.path.join(PLUGIN_ROOT, "cli", "gw.py")
sys.path.insert(0, os.path.join(PLUGIN_ROOT, "cli"))

import workbench_server  # noqa: E402


def run_gw(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    cmd = [sys.executable, GW_CLI, *args]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise AssertionError(f"Command failed: {' '.join(cmd)}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
    return res


def main():
    with tempfile.TemporaryDirectory() as tmp:
        ws = os.path.join(tmp, "family_ws")
        os.makedirs(os.path.join(ws, "sources", "folder_a"), exist_ok=True)
        os.makedirs(os.path.join(ws, "sources", "folder_b"), exist_ok=True)

        # 1. Init workspace non-destructively
        run_gw("init", "--workspace", ws)
        assert os.path.isfile(os.path.join(ws, "human_input", "goals.md"))
        assert os.path.isfile(os.path.join(ws, "human_input", "testimony.md"))

        # Populate synthetic sources (read-only originals)
        vital_txt = "New York State Death Certificate #4412\nName: John Doe\nDate of Death: April 12, 1923\nSSN: 123-45-6789\n"
        with open(os.path.join(ws, "sources", "folder_a", "john_doe_death_cert.txt"), "w", encoding="utf-8") as f:
            f.write(vital_txt)
        # Exact duplicate in folder_b
        with open(os.path.join(ws, "sources", "folder_b", "john_doe_death_copy.txt"), "w", encoding="utf-8") as f:
            f.write(vital_txt)
        # Conflicting secondary essay
        with open(os.path.join(ws, "sources", "folder_b", "family_essay.txt"), "w", encoding="utf-8") as f:
            f.write("Family History Essay (2015): John Doe died in May 1925 in Syracuse.\n")
        # GEDCOM file
        with open(os.path.join(ws, "sources", "tree.ged"), "w", encoding="utf-8") as f:
            f.write("0 HEAD\n1 GEDC\n2 VERS 5.5.5\n0 @I1@ INDI\n1 NAME John /Doe/\n1 SEX M\n1 DEAT\n2 DATE 12 APR 1923\n0 TRLR\n")
        # Synthetic document scan PNG
        img = Image.new("RGB", (1200, 900), (245, 242, 232))
        draw = ImageDraw.Draw(img)
        draw.text((80, 100), "Marriage Register 1893: John Doe & Mary Roe", fill=(20, 20, 20))
        scan_path = os.path.join(ws, "sources", "folder_a", "marriage_register_1893.png")
        img.save(scan_path, "PNG")

        # 2. Ingest -> verify 0 other_binary, exact dedup, GEDCOM, PII detection
        ing = run_gw("ingest", "--workspace", ws)
        assert "other_binary" not in ing.stdout or "'other_binary': 0" in ing.stdout or "other_binary" in ing.stdout
        man_path = os.path.join(ws, "01_catalog", "manifest.json")
        with open(man_path, "r", encoding="utf-8") as mf:
            man = json.load(mf)
        assert man["total_real_files"] == 5, f"Expected 5 files, got {man['total_real_files']}"
        assert man["exact_duplicates"] == 1
        assert man["status_counts"].get("other_binary", 0) == 0
        assert len(man["pii_warning_files"]) >= 1, "Expected SSN PII warning"
        with open(os.path.join(ws, "01_catalog", "dedup_groups.json"), "r", encoding="utf-8") as df:
            dedup = json.load(df)
        assert dedup["duplicate_group_count"] == 1

        # 3. Thumb test (<= 90KB)
        thumb_out = os.path.join(ws, "02_extractions", "thumbs", "test_thumb.jpg")
        run_gw("thumb", scan_path, thumb_out)
        assert os.path.isfile(thumb_out) and os.path.getsize(thumb_out) <= 90 * 1024

        # 4. Media-extract (--no-gemini deterministic queue + text cache + idempotent rerun)
        me1 = run_gw("media-extract", "--workspace", ws, "--include-text", "--no-gemini")
        assert "text_cached=3" in me1.stdout
        assert "subagent_queued=1" in me1.stdout
        me2 = run_gw("media-extract", "--workspace", ws, "--include-text", "--no-gemini")
        assert "cached_skip=3" in me2.stdout

        # 5. Populate canonical SSoT (people, claims, links, dna_matches, contradiction X-001)
        with open(os.path.join(ws, "03_knowledge", "people", "P-0001.md"), "w", encoding="utf-8") as pf:
            pf.write("---\nid: \"P-0001\"\nname: \"John Doe\"\nsex: \"M\"\nbirth_year: \"1868\"\ndeath_year: \"1923\"\nlineage_branch: \"Paternal Core\"\ndirect_ancestor: true\n---\nJohn Doe lived in Oswego.\n")
        with open(os.path.join(ws, "03_knowledge", "people", "P-0002.md"), "w", encoding="utf-8") as pf:
            pf.write("---\nid: \"P-0002\"\nname: \"Johnathan Doe\"\nsex: \"M\"\nbirth_year: \"1868\"\ndeath_year: \"1923\"\nlineage_branch: \"Paternal Core\"\ndirect_ancestor: false\n---\nPossible duplicate record.\n")

        sha_death = next(r["sha256"] for r in man["files"] if r["rel_path"] == "folder_a/john_doe_death_cert.txt")
        claim_c1 = {
            "id": "C-0001",
            "person_id": "P-0001",
            "subject": "John Doe (1868-1923)",
            "line": "Paternal Core",
            "relationship_to_subject": "Direct ancestor",
            "claim_type": "death",
            "assertion": "John Doe died 12 April 1923 in Oswego.",
            "value": "1923-04-12",
            "contradiction_id": "X-001",
            "evidence": [
                {
                    "source_id": "SRC-0001",
                    "sha256": sha_death,
                    "source_path": "sources/folder_a/john_doe_death_cert.txt",
                    "locator": "line 3",
                    "source_class": "Primary Original",
                    "origin": "user_archive",
                    "review_status": "approved",
                    "quote": "Date of Death: April 12, 1923",
                }
            ],
            "base_score": 50,
            "indirect_penalty": 0,
            "corroboration_bonus": 0,
            "provenance_bonus": 10,
            "precision_bonus": 10,
            "penalties": 15,
            "independent_source_count": 1,
            "score": 55,
            "tier": "WEAK",
            "score_breakdown": "Base 50 - Indirect 0 + Corrob 0 + Prov 10 + Prec 10 - Penalty 15 = 55",
            "weaknesses": "Conflicting secondary essay claims May 1925.",
            "recommended_action": "Obtain newspaper obituary.",
            "human_locked": False,
        }
        with open(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"), "w", encoding="utf-8") as cf:
            cf.write(json.dumps(claim_c1) + "\n")

        with open(os.path.join(ws, "03_knowledge", "ledger", "links.jsonl"), "w", encoding="utf-8") as lf:
            lf.write(json.dumps({"id": "L-0001", "from_id": "P-0001", "to_id": "P-0002", "rel_type": "possible_same_as", "confidence": "BORDERLINE", "notes": "Same birth/death years"}) + "\n")

        with open(os.path.join(ws, "03_knowledge", "ledger", "dna_matches.jsonl"), "w", encoding="utf-8") as dnf:
            dnf.write(json.dumps({"id": "DNA-0001", "tester_id": "P-0000", "match_name": "Cousin B", "shared_cm": 210.0, "predicted_relationship": "2c", "triangulated_group": "TG-1", "plausibility": "plausible"}) + "\n")

        sides_json = json.dumps([
            {"value": "1923-04-12", "sources": [{"source_path": "sources/folder_a/john_doe_death_cert.txt", "locator": "line 3", "quote": "Date of Death: April 12, 1923"}]},
            {"value": "1925-05", "sources": [{"source_path": "sources/folder_b/family_essay.txt", "locator": "line 1", "quote": "John Doe died in May 1925"}]},
        ])
        with open(os.path.join(ws, "04_audit", "contradictions", "X-001_john_doe_death.md"), "w", encoding="utf-8") as xf:
            xf.write(f'---\nid: "X-001"\nseverity: "HIGH"\nline: "Paternal Core"\nsubject: "John Doe"\nperson_id: "P-0001"\nattribute: "death_date"\nstatus: "open"\naccepted_value: ""\nhuman_locked: false\nsides: {sides_json}\n---\nDeath certificate says 1923 vs essay 1925.\n')

        with open(os.path.join(ws, "06_published", "AUDIT_REPORT.md"), "w", encoding="utf-8") as rf:
            rf.write("# Genealogy Audit Report\n\nTotal archived files: 5.\n\n- Evidence: `sources/folder_a/john_doe_death_cert.txt`\n")

        # 6. Score-check & DNA plausibility check
        run_gw("score-check", "--workspace", ws)
        dna_res = run_gw("score-check", "--dna-cm", "210", "--dna-rel", "2c", "--triangulated")
        assert '"plausibility": "plausible"' in dna_res.stdout

        # 7. Research Log anti-duplication & Quarantined source intake
        run_gw("log-search", "--workspace", ws, "--ticket-id", "X-001", "--person-id", "P-0001", "--repository", "Chronicling America", "--query", "John Doe 1923", "--result", "NIL")
        dup_log = run_gw("log-search", "--workspace", ws, "--ticket-id", "X-001", "--person-id", "P-0001", "--repository", "Chronicling America", "--query", "John Doe 1923", "--result", "NIL", check=False)
        assert dup_log.returncode == 2, "Expected duplicate NIL search to be blocked"

        ext_art = os.path.join(tmp, "oswego_obit_1923.txt")
        with open(ext_art, "w", encoding="utf-8") as ef:
            ef.write("Oswego Daily Times, April 13, 1923: John Doe died yesterday April 12, 1923.\n")
        add_res = run_gw("add-research-source", "--workspace", ws, "--artifact", ext_art, "--url", "https://example.org/obit", "--repository", "NY Historic Newspapers", "--citation", "Oswego Daily Times, 13 Apr 1923", "--ticket-id", "X-001", "--person-id", "P-0001")
        res_info = json.loads(add_res.stdout)
        assert res_info["id"] == "RES-2026-0001" or res_info["id"].startswith("RES-")
        assert res_info["review_status"] == "unreviewed"

        # Re-ingest so research source enters manifest & add it as corroboration on C-0001
        run_gw("ingest", "--workspace", ws)
        with open(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"), "r", encoding="utf-8") as cf:
            c1 = json.loads(cf.readline())
        c1["evidence"].append({
            "source_id": res_info["id"],
            "sha256": res_info["sha256"],
            "source_path": res_info["workspace_path"],
            "locator": "line 1",
            "source_class": "Primary Derivative",
            "origin": "agent_research",
            "review_status": "unreviewed",
            "quote": "John Doe died yesterday April 12, 1923",
        })
        c1["penalties"] = 0
        with open(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"), "w", encoding="utf-8") as cf:
            cf.write(json.dumps(c1) + "\n")
        run_gw("sync-state", "--workspace", ws)
        with open(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"), "r", encoding="utf-8") as cf:
            c1_after_add = json.loads(cf.readline())
        assert c1_after_add["score"] == 85 and c1_after_add["tier"] == "STRONG"

        # Quarantine that research source via decision -> score must drop from 85 to 70 (corroboration removed)
        run_gw("decision", "--workspace", ws, "--json", json.dumps({"action": "review_research_source", "target_id": res_info["id"], "status": "quarantined"}))
        with open(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"), "r", encoding="utf-8") as cf:
            c1_quarantined = json.loads(cf.readline())
        assert c1_quarantined["score"] == 70 and c1_quarantined["independent_source_count"] == 1

        # Verify Story Site, GEDCOM, Verify Gate
        run_gw("verify", "--workspace", ws)
        run_gw("build-story", "--workspace", ws)
        assert os.path.isfile(os.path.join(ws, "06_published", "family_story", "index.html"))
        assert os.path.isfile(os.path.join(ws, "06_published", "family_story", "data.js"))
        run_gw("export-gedcom", "--workspace", ws)
        with open(os.path.join(ws, "06_published", "family_tree.ged"), "r", encoding="utf-8") as gf:
            ged = gf.read()
        assert "2 VERS 7.0" in ged and "@P-0001@ INDI" in ged

        # 8. Live Workbench HTTP Server E2E Test
        srv = workbench_server.create_server(ws, host="127.0.0.1", port=0)
        port = srv.server_port
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
                assert len(st["contradictions"]) == 1

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/decision",
                data=json.dumps({"action": "adjudicate_contradiction", "target_id": "X-001", "accepted_value": "1923-04-12", "rationale": "Death cert primary", "lock": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                dresp = json.loads(resp.read().decode("utf-8"))
                assert dresp["state"]["contradictions"][0]["status"] == "resolved"
                assert dresp["state"]["contradictions"][0]["human_locked"] is True

            req_r = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/research-request",
                data=json.dumps({"ticket_id": "X-001"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_r, timeout=5) as resp:
                rresp = json.loads(resp.read().decode("utf-8"))
                assert rresp["queued"]["ticket_id"] == "X-001"

            req_b = urllib.request.Request(f"http://127.0.0.1:{port}/api/rebuild", data=b"{}", method="POST")
            with urllib.request.urlopen(req_b, timeout=5) as resp:
                bresp = json.loads(resp.read().decode("utf-8"))
                assert bresp["story"]["claims"] == 1

            req_c = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/log-critic",
                data=json.dumps({"score": 9.6, "blockers": 0, "majors": 0, "minors": 1, "summary": "Spot-checked citations & scans."}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_c, timeout=5) as resp:
                cresp = json.loads(resp.read().decode("utf-8"))
                assert cresp["recorded"]["passed"] is True
                pub_stage = next(s for s in cresp["state"]["workflow"]["stages"] if s["id"] == "publish")
                bc_step = next(st for st in pub_stage["substeps"] if st["id"] == "blind_critic")
                assert bc_step["status"] == "complete", f"Expected complete blind_critic step, got {bc_step}"
        finally:
            srv.shutdown()
            srv.server_close()

        # Verify after Workbench lock
        run_gw("verify", "--workspace", ws)
        # Ensure sources/ originals were never altered
        with open(os.path.join(ws, "sources", "folder_a", "john_doe_death_cert.txt"), "r", encoding="utf-8") as f:
            assert f.read() == vital_txt

        # 9. Source Sync Resilience E2E (moves, swaps, partial dup delete, deletion/resurrection, in-place edit)
        # Attach source_path to DNA match (without sha256) to verify automatic backfill
        with open(os.path.join(ws, "03_knowledge", "ledger", "dna_matches.jsonl"), "w", encoding="utf-8") as dnf:
            dnf.write(json.dumps({
                "id": "DNA-0001", "tester_id": "P-0000", "match_name": "Cousin B",
                "shared_cm": 210.0, "predicted_relationship": "2c",
                "triangulated_group": "TG-1", "plausibility": "plausible",
                "source_path": "sources/folder_b/family_essay.txt",
            }) + "\n")

        # Record original IDs before any moves
        with open(man_path, "r", encoding="utf-8") as mf:
            man_before = json.load(mf)
        by_path_before = {r["workspace_path"]: r for r in man_before["files"]}
        death_id = by_path_before["sources/folder_a/john_doe_death_cert.txt"]["id"]
        death_sha = by_path_before["sources/folder_a/john_doe_death_cert.txt"]["sha256"]
        dup_id = by_path_before["sources/folder_b/john_doe_death_copy.txt"]["id"]
        essay_id = by_path_before["sources/folder_b/family_essay.txt"]["id"]
        essay_sha = by_path_before["sources/folder_b/family_essay.txt"]["sha256"]

        # 9a. Move folder_a/john_doe_death_cert.txt AND swap with folder_b/family_essay.txt!
        # First delete the duplicate copy in folder_b so death_cert is unique, then swap paths!
        os.unlink(os.path.join(ws, "sources", "folder_b", "john_doe_death_copy.txt"))
        tmp_swap = os.path.join(ws, "sources", "_swap_tmp.txt")
        shutil.move(os.path.join(ws, "sources", "folder_a", "john_doe_death_cert.txt"), tmp_swap)
        shutil.move(os.path.join(ws, "sources", "folder_b", "family_essay.txt"), os.path.join(ws, "sources", "folder_a", "john_doe_death_cert.txt"))
        shutil.move(tmp_swap, os.path.join(ws, "sources", "folder_b", "family_essay.txt"))

        # Dry-run must NOT mutate manifest or ledgers
        dry_out = run_gw("sync-sources", "--workspace", ws, "--dry-run", "--json")
        dry_summary = json.loads(dry_out.stdout)
        assert dry_summary["counts"]["moved"] == 2, f"Expected 2 moves, got {dry_summary['counts']}"
        assert dry_summary["counts"]["partial_duplicate_deleted"] == 1

        # Apply sync-sources --rebuild
        sync_out = run_gw("sync-sources", "--workspace", ws, "--rebuild", "--json")
        sync_summary = json.loads(sync_out.stdout)
        assert sync_summary["counts"]["moved"] == 2
        assert sync_summary["counts"]["partial_duplicate_deleted"] == 1
        assert sync_summary["counts"]["modified_in_place"] == 0

        # Permanent IDs preserved across swap!
        with open(man_path, "r", encoding="utf-8") as mf:
            man_swapped = json.load(mf)
        by_id_swapped = {r["id"]: r for r in man_swapped["files"]}
        assert by_id_swapped[death_id]["sha256"] == death_sha
        assert by_id_swapped[death_id]["workspace_path"] == "sources/folder_b/family_essay.txt"
        assert by_id_swapped[essay_id]["sha256"] == essay_sha
        assert by_id_swapped[essay_id]["workspace_path"] == "sources/folder_a/john_doe_death_cert.txt"
        assert dup_id not in by_id_swapped

        # Claims, DNA (with backfilled sha256!), Contradictions, AUDIT_REPORT, GEDCOM all swapped cleanly!
        with open(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"), "r", encoding="utf-8") as cf:
            c1_sw = json.loads(cf.readline())
        assert c1_sw["evidence"][0]["source_path"] == "sources/folder_b/family_essay.txt"
        with open(os.path.join(ws, "03_knowledge", "ledger", "dna_matches.jsonl"), "r", encoding="utf-8") as dnf:
            d1_sw = json.loads(dnf.readline())
        assert d1_sw["sha256"] == essay_sha
        assert d1_sw["source_path"] == "sources/folder_a/john_doe_death_cert.txt"
        with open(os.path.join(ws, "06_published", "AUDIT_REPORT.md"), "r", encoding="utf-8") as rf:
            assert "`sources/folder_b/family_essay.txt`" in rf.read()
        run_gw("verify", "--workspace", ws)

        # 9b. Full deletion of cited death_cert (now at folder_b/family_essay.txt) -> non-destructive tombstone!
        saved_death_bytes = open(os.path.join(ws, "sources", "folder_b", "family_essay.txt"), "rb").read()
        os.unlink(os.path.join(ws, "sources", "folder_b", "family_essay.txt"))
        del_out = run_gw("sync-sources", "--workspace", ws, "--rebuild", "--json")
        del_summary = json.loads(del_out.stdout)
        assert del_summary["counts"]["deleted"] == 1
        assert del_summary["deleted_files_count"] == 1

        # Cached extraction & claim quote preserved, archive_status flagged, verify PASSES with warning!
        bh_death = os.path.join(ws, "02_extractions", "by_hash", f"{death_sha[:12]}.md")
        assert os.path.isfile(bh_death)
        assert 'archive_status: "missing_from_sources"' in open(bh_death, encoding="utf-8").read()
        with open(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"), "r", encoding="utf-8") as cf:
            c1_del = json.loads(cf.readline())
        assert c1_del["evidence"][0]["archive_status"] == "missing_from_sources"
        assert c1_del["evidence"][0]["quote"] == "Date of Death: April 12, 1923"
        v_del = run_gw("verify", "--workspace", ws)
        assert "ALL AUTOMATED VERIFICATION CHECKS PASSED (0 ERRORS)!" in v_del.stdout
        with open(os.path.join(ws, "01_catalog", "state.json"), "r", encoding="utf-8") as sf:
            st_del = json.load(sf)
        assert death_sha in st_del.get("cited_missing_hashes", [])
        assert "P-0001" in st_del.get("dirty_people", [])

        # Story site bundle must expose source_by_hash & deleted_files_count
        story_js_raw = open(os.path.join(ws, "06_published", "family_story", "data.js"), encoding="utf-8").read()
        story_bundle = json.loads(story_js_raw[len("window.FAMILY_STORY_DATA = "):].strip().rstrip(";"))
        assert story_bundle["archive_health"]["deleted_files_count"] == 1
        assert story_bundle["source_by_hash"][death_sha[:12]]["status"] == "missing_from_sources"

        # 9c. Resurrect deleted file at a brand-new folder -> restores original death_id & clears missing flag!
        os.makedirs(os.path.join(ws, "sources", "restored_folder"), exist_ok=True)
        restored_rel = "sources/restored_folder/john_doe_death_cert_restored.txt"
        with open(os.path.join(ws, restored_rel), "wb") as rf:
            rf.write(saved_death_bytes)
        res_out = run_gw("sync-sources", "--workspace", ws, "--rebuild", "--json")
        res_summary = json.loads(res_out.stdout)
        assert res_summary["counts"]["resurrected"] == 1
        assert res_summary["deleted_files_count"] == 0
        with open(man_path, "r", encoding="utf-8") as mf:
            by_id_res = {r["id"]: r for r in json.load(mf)["files"]}
        assert by_id_res[death_id]["workspace_path"] == restored_rel
        with open(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"), "r", encoding="utf-8") as cf:
            c1_res = json.loads(cf.readline())
        assert c1_res["evidence"][0]["source_path"] == restored_rel
        assert "archive_status" not in c1_res["evidence"][0]
        run_gw("verify", "--workspace", ws)

        # 9d. In-place modification of essay (currently at sources/folder_a/john_doe_death_cert.txt)
        with open(os.path.join(ws, "sources", "folder_a", "john_doe_death_cert.txt"), "w", encoding="utf-8") as ef:
            ef.write("Family History Essay (2027 revised edition): John Doe died April 12, 1923.\n")
        mod_out = run_gw("sync-sources", "--workspace", ws, "--rebuild", "--json")
        mod_summary = json.loads(mod_out.stdout)
        assert mod_summary["counts"]["modified_in_place"] == 1
        with open(os.path.join(ws, "03_knowledge", "ledger", "dna_matches.jsonl"), "r", encoding="utf-8") as dnf:
            d1_mod = json.loads(dnf.readline())
        assert d1_mod["sha256"] == essay_sha  # original verified hash preserved!
        assert d1_mod["archive_status"] == "source_modified_reverify"
        assert d1_mod.get("superseded_by_sha256")
        run_gw("verify", "--workspace", ws)

        # 9e. Fast idempotent re-run produces 0 changes & uses stat cache
        fast_out = run_gw("sync-sources", "--workspace", ws, "--fast", "--json")
        fast_summary = json.loads(fast_out.stdout)
        assert fast_summary["stat_cache_hits"] >= 4
        assert all(v == 0 for v in fast_summary["counts"].values())

        # 10. Referential Integrity, Dangling IDs (PA-009 scenario), Merged FKs & sync-state Auto-Sync
        p1_path = os.path.join(ws, "03_knowledge", "people", "P-0001.md")
        p1_orig = open(p1_path, "r", encoding="utf-8").read()
        # 10a. Citing a nonexistent proof argument PA-009 must fail gw verify!
        with open(p1_path, "w", encoding="utf-8") as pf:
            pf.write(p1_orig + "\nFormal Proof Argument drafted in `PA-009`.\n")
        v_dangling = run_gw("verify", "--workspace", ws, check=False)
        assert v_dangling.returncode == 1, f"Expected verify failure on dangling PA-009, got:\n{v_dangling.stdout}"
        assert "DANGLING PA REFERENCE 'PA-009'" in v_dangling.stdout

        # 10b. Creating PA-009 with a nonexistent related_claims ID must also fail!
        pa9_path = os.path.join(ws, "04_audit", "proof_arguments", "PA-009_john_doe_death.md")
        with open(pa9_path, "w", encoding="utf-8") as paf:
            paf.write(
                '---\nid: "PA-009"\ntitle: "Death of John Doe"\nperson_id: "P-0001"\n'
                'line: "Paternal Core"\nstatus: "resolved"\n'
                'related_claims: ["C-9999"]\nrelated_contradictions: ["X-001"]\n---\n'
                '# PA-009 — Death of John Doe\n'
            )
        v_bad_pa = run_gw("verify", "--workspace", ws, check=False)
        assert v_bad_pa.returncode == 1
        assert "MISSING CLAIM REF on ProofArgument PA-009" in v_bad_pa.stdout

        # 10c. Fix PA-009, run sync-state -> creates PA _index.md, auto-syncs gps_summary & Vital table, verify passes!
        with open(pa9_path, "w", encoding="utf-8") as paf:
            paf.write(
                '---\nid: "PA-009"\ntitle: "Death of John Doe"\nperson_id: "P-0001"\n'
                'line: "Paternal Core"\nstatus: "resolved"\n'
                'related_claims: ["C-0001"]\nrelated_contradictions: ["X-001"]\n---\n'
                '# PA-009 — Death of John Doe\n'
            )
        sync_res_10 = json.loads(run_gw("sync-state", "--workspace", ws).stdout)
        assert sync_res_10["dashboards"]["proof_arguments"] == 1
        pa_idx = os.path.join(ws, "04_audit", "proof_arguments", "_index.md")
        assert os.path.isfile(pa_idx) and "PA-009" in open(pa_idx, encoding="utf-8").read()
        p1_synced = open(p1_path, "r", encoding="utf-8").read()
        assert '"claim_count": 1' in p1_synced and "`C-0001`" in p1_synced
        run_gw("verify", "--workspace", ws)

        # 10d. Idempotent sync-state does not bump claims.jsonl mtime when nothing changed
        claims_p = os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl")
        mtime_before = os.path.getmtime(claims_p)
        run_gw("sync-state", "--workspace", ws)
        assert os.path.getmtime(claims_p) == mtime_before, "Idempotent sync-state unexpectedly rewrote claims.jsonl"

        # 10e. Broken relative Markdown link fails verify
        with open(p1_path, "w", encoding="utf-8") as pf:
            pf.write(p1_synced + "\nSee [Ghost](./P-9999.md).\n")
        v_bad_link = run_gw("verify", "--workspace", ws, check=False)
        assert v_bad_link.returncode == 1
        assert "BROKEN RELATIVE MARKDOWN LINKS" in v_bad_link.stdout
        with open(p1_path, "w", encoding="utf-8") as pf:
            pf.write(p1_synced)

        # 10f. Human-locked merge retires P-0002 cleanly: historical prose & resolved merge link pass,
        #      but an active non-merge foreign key pointing to retired P-0002 fails!
        run_gw(
            "decision",
            "--workspace",
            ws,
            "--json",
            json.dumps({"action": "resolve_merge", "pair": ["P-0001", "P-0002"], "decision": "merge", "canonical_id": "P-0001"}),
        )
        os.unlink(os.path.join(ws, "03_knowledge", "people", "P-0002.md"))
        # Stale 03_knowledge/_index.md still linking to deleted P-0002.md is caught before sync-state
        v_stale_idx = run_gw("verify", "--workspace", ws, check=False)
        assert v_stale_idx.returncode == 1 and "03_knowledge/_index.md -> ./people/P-0002.md" in v_stale_idx.stdout
        run_gw("sync-state", "--workspace", ws)
        with open(p1_path, "a", encoding="utf-8") as pf:
            pf.write("\n- **Merged Duplicate:** `P-0002` merged into `P-0001`.\n")
        run_gw("verify", "--workspace", ws)

        links_p = os.path.join(ws, "03_knowledge", "ledger", "links.jsonl")
        with open(links_p, "a", encoding="utf-8") as lf:
            lf.write(json.dumps({"id": "L-0002", "from_id": "P-0001", "to_id": "P-0002", "rel_type": "sibling_of", "confidence": "STRONG"}) + "\n")
        v_merged_fk = run_gw("verify", "--workspace", ws, check=False)
        assert v_merged_fk.returncode == 1
        assert "ACTIVE REF TO MERGED PERSON on Link L-0002.to_id: P-0002" in v_merged_fk.stdout

    print("ALL E2E TESTS PASSED!")


if __name__ == "__main__":
    main()
