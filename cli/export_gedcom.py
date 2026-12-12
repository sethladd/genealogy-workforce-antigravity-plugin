#!/usr/bin/env python3
"""
Standards-Compliant GEDCOM 7.0 Exporter (`gw export-gedcom`).

Reads `03_knowledge/people/`, `03_knowledge/ledger/{claims,links}.jsonl`, and writes
`06_published/family_tree.ged` with SOUR, PAGE, DATA/TEXT, QUAY (GPS tier), and NOTE records.
"""
import argparse
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import state_graph  # noqa: E402


def tier_to_quay(tier: str) -> str:
    t = (tier or "").upper()
    if t == "STRONG":
        return "3"
    if t == "MODERATE":
        return "2"
    if t == "WEAK":
        return "1"
    return "0"


def format_ged_name(name: str) -> str:
    parts = (name or "Unknown").strip().split()
    if len(parts) <= 1:
        return f"/{name or 'Unknown'}/"
    return f"{' '.join(parts[:-1])} /{parts[-1]}/"


def export_gedcom(workspace: str, out_path: str | None = None) -> str:
    ws = os.path.abspath(workspace)
    if out_path is None:
        out_path = os.path.join(ws, "06_published", "family_tree.ged")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    claims = state_graph.read_jsonl(os.path.join(ws, "03_knowledge", "ledger", "claims.jsonl"))
    links = state_graph.read_jsonl(os.path.join(ws, "03_knowledge", "ledger", "links.jsonl"))

    people_dir = os.path.join(ws, "03_knowledge", "people")
    people: dict[str, dict] = {}
    if os.path.isdir(people_dir):
        for fn in sorted(os.listdir(people_dir)):
            if fn.endswith(".md") and not fn.startswith("_"):
                meta, _ = state_graph.parse_md_frontmatter(os.path.join(people_dir, fn))
                pid = str(meta.get("id") or fn[:-3])
                people[pid] = {
                    "id": pid,
                    "name": meta.get("name", pid),
                    "sex": meta.get("sex", "U"),
                    "birth_year": meta.get("birth_year", ""),
                    "death_year": meta.get("death_year", ""),
                }

    # Ensure any person referenced in claims or links exists
    for cl in claims:
        pid = cl.get("person_id")
        if pid and pid not in people:
            people[pid] = {"id": pid, "name": re.sub(r"\s*\([^)]*\)\s*$", "", cl.get("subject", pid)), "sex": "U"}

    # Collect unique sources across claims
    sources: dict[str, str] = {}
    src_counter = 1

    def get_sour_xref(sp: str) -> str:
        nonlocal src_counter
        if sp not in sources:
            sources[sp] = f"@S{src_counter}@"
            src_counter += 1
        return sources[sp]

    claims_by_person: dict[str, list[dict]] = {}
    for cl in claims:
        claims_by_person.setdefault(cl.get("person_id", ""), []).append(cl)
        for ev in cl.get("evidence", []):
            if ev.get("review_status") == "quarantined":
                continue
            sp = ev.get("source_path") or ev.get("source_id") or "Unspecified"
            get_sour_xref(sp)

    # Build family groups from spouse_of and parent_of links
    fams: dict[str, dict] = {}
    fam_counter = 1
    pair_to_fam: dict[tuple[str, str], str] = {}

    def get_fam(p1: str, p2: str = "") -> str:
        nonlocal fam_counter
        key = tuple(sorted([p1, p2]))
        if key not in pair_to_fam:
            fx = f"@F{fam_counter}@"
            fam_counter += 1
            pair_to_fam[key] = fx
            fams[fx] = {"husb": p1 if p1 else "", "wife": p2 if p2 else "", "children": []}
        return pair_to_fam[key]

    for lk in links:
        rt = lk.get("rel_type")
        if rt == "spouse_of":
            get_fam(lk.get("from_id", ""), lk.get("to_id", ""))

    # Attach parent_of links to existing spouse families or single-parent families
    child_parents: dict[str, list[str]] = {}
    for lk in links:
        if lk.get("rel_type") == "parent_of":
            child_parents.setdefault(lk.get("to_id", ""), []).append(lk.get("from_id", ""))

    famc_map: dict[str, list[str]] = {}
    fams_map: dict[str, list[str]] = {}
    for child_id, parents in child_parents.items():
        if not child_id or not parents:
            continue
        p1 = parents[0]
        p2 = parents[1] if len(parents) > 1 else ""
        # Check if p1 already has a spouse fam when only 1 parent listed
        fx = None
        if not p2:
            for k, existing_fx in pair_to_fam.items():
                if p1 in k and "" not in k:
                    fx = existing_fx
                    break
        if fx is None:
            fx = get_fam(p1, p2)
        if child_id not in fams[fx]["children"]:
            fams[fx]["children"].append(child_id)
        famc_map.setdefault(child_id, []).append(fx)

    for fx, fobj in fams.items():
        if fobj["husb"]:
            fams_map.setdefault(fobj["husb"], []).append(fx)
        if fobj["wife"]:
            fams_map.setdefault(fobj["wife"], []).append(fx)

    lines = [
        "0 HEAD",
        "1 GEDC",
        "2 VERS 7.0",
        "1 SOUR genealogy-workforce",
        "2 NAME Antigravity Genealogy Workforce",
        "1 CHAR UTF-8",
    ]

    for pid in sorted(people.keys()):
        p = people[pid]
        xref = f"@{pid}@"
        lines.append(f"0 {xref} INDI")
        lines.append(f"1 NAME {format_ged_name(p.get('name', pid))}")
        sex = (p.get("sex") or "U").upper()[:1]
        if sex not in ("M", "F", "X", "U"):
            sex = "U"
        lines.append(f"1 SEX {sex}")

        for cl in claims_by_person.get(pid, []):
            ct = (cl.get("claim_type") or "").lower()
            tag = {"birth": "BIRT", "death": "DEAT", "residence_property": "RESI", "origin_immigration": "IMMI"}.get(ct, "EVEN")
            lines.append(f"1 {tag}")
            if tag == "EVEN":
                lines.append(f"2 TYPE {cl.get('claim_type', 'fact')}")
            val = cl.get("value") or cl.get("assertion", "")
            if val and tag in ("BIRT", "DEAT", "RESI", "IMMI"):
                lines.append(f"2 DATE {val}")
            lines.append(f"2 NOTE GPS {cl.get('score', 0)}/100 ({cl.get('tier', 'UNSPECIFIED')}): {cl.get('assertion', '')}")
            for ev in cl.get("evidence", []):
                if ev.get("review_status") == "quarantined":
                    continue
                sp = ev.get("source_path") or ev.get("source_id") or "Unspecified"
                sref = get_sour_xref(sp)
                lines.append(f"2 SOUR {sref}")
                if ev.get("locator"):
                    lines.append(f"3 PAGE {ev['locator']}")
                if ev.get("quote"):
                    lines.append("3 DATA")
                    lines.append(f"4 TEXT {ev['quote']}")
                lines.append(f"3 QUAY {tier_to_quay(cl.get('tier', ''))}")

        for fx in fams_map.get(pid, []):
            lines.append(f"1 FAMS {fx}")
        for fx in famc_map.get(pid, []):
            lines.append(f"1 FAMC {fx}")

    for fx, fobj in fams.items():
        lines.append(f"0 {fx} FAM")
        if fobj["husb"]:
            lines.append(f"1 HUSB @{fobj['husb']}@")
        if fobj["wife"]:
            lines.append(f"1 WIFE @{fobj['wife']}@")
        for ch in fobj["children"]:
            lines.append(f"1 CHIL @{ch}@")

    for sp, sref in sources.items():
        lines.append(f"0 {sref} SOUR")
        lines.append(f"1 TITL {sp}")

    lines.append("0 TRLR")
    with open(out_path, "w", encoding="utf-8") as gf:
        gf.write("\n".join(lines) + "\n")
    return out_path


def main():
    parser = argparse.ArgumentParser(description="Export canonical genealogy SSoT to GEDCOM 7.0.")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--out", help="Optional output .ged path")
    args = parser.parse_args()
    out = export_gedcom(args.workspace, args.out)
    print(f"GEDCOM 7.0 EXPORT COMPLETE: {out}")


if __name__ == "__main__":
    main()
