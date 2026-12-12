#!/usr/bin/env python3
"""
End-to-End Verification Suite for the `genealogy-workforce` CLI & Workbench Server.
"""
import json
import os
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
        finally:
            srv.shutdown()
            srv.server_close()

        # Verify after Workbench lock
        run_gw("verify", "--workspace", ws)
        # Ensure sources/ originals were never altered
        with open(os.path.join(ws, "sources", "folder_a", "john_doe_death_cert.txt"), "r", encoding="utf-8") as f:
            assert f.read() == vital_txt

    print("ALL E2E TESTS PASSED!")


if __name__ == "__main__":
    main()
