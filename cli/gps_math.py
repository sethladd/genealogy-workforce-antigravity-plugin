#!/usr/bin/env python3
"""
Deterministic GPS 0-100 Scoring, Anti-Inflation & BCG DNA Standards (51-57) Calculator.
"""
import argparse
import json
import os
import sys

VALID_BASE_VALUES = {5, 15, 28, 38, 50}

# Empirical Shared cM Project v4 bounds (min_cm, max_cm, avg_cm)
SHARED_CM_RANGES = {
    "parent_child": (2376.0, 3720.0, 3485.0),
    "full_sibling": (1613.0, 3488.0, 2613.0),
    "grandparent_grandchild": (984.0, 2462.0, 1754.0),
    "aunt_uncle": (1201.0, 2282.0, 1741.0),
    "half_sibling": (1160.0, 2436.0, 1759.0),
    "1c": (396.0, 1397.0, 866.0),
    "half_1c": (156.0, 979.0, 449.0),
    "1c1r": (102.0, 980.0, 433.0),
    "2c": (41.0, 592.0, 229.0),
    "2c1r": (14.0, 353.0, 122.0),
    "3c": (0.0, 234.0, 73.0),
    "3c1r": (0.0, 192.0, 48.0),
    "4c_plus": (0.0, 139.0, 35.0),
}


def expected_tier(score: int) -> str:
    if score >= 85:
        return "STRONG"
    if score >= 65:
        return "MODERATE"
    if score >= 40:
        return "WEAK"
    if score >= 15:
        return "DISPUTED / FRAGILE"
    return "UNSUBSTANTIATED / REFUTED"


def corroboration_points(independent_count: int, dna_corroborated: bool = False) -> int:
    pts = 0
    if independent_count >= 2:
        pts += 15
    if independent_count >= 3:
        pts += 10
    if independent_count >= 4 or (independent_count >= 1 and dna_corroborated):
        pts += 5
    return min(30, pts)


def count_independent_sources(evidence: list[dict], dedup_groups: dict | None = None) -> tuple[int, list[str]]:
    """
    Enforce Anti-Inflation Rule:
    - Exclude `quarantined` research sources.
    - Deduplicate by SHA-256 / canonical_id / derivation_group.
    Returns (independent_count, warnings).
    """
    dedup_groups = dedup_groups or {}
    seen_keys: set[str] = set()
    warnings: list[str] = []

    for ev in evidence:
        if ev.get("review_status") == "quarantined":
            continue
        sha = ev.get("sha256", "")
        if sha and sha in dedup_groups:
            key = f"canon:{dedup_groups[sha]['canonical_id']}"
        elif sha:
            key = f"sha:{sha}"
        elif ev.get("source_id"):
            key = f"src:{ev['source_id']}"
        else:
            key = f"path:{ev.get('source_path', '')}"

        deriv = ev.get("derivation_group")
        if deriv:
            key = f"deriv:{deriv}"

        if key in seen_keys:
            warnings.append(f"Anti-Inflation collapsed duplicate/derived evidence: {ev.get('source_path', key)}")
        else:
            seen_keys.add(key)

    return len(seen_keys), warnings


def compute_gps_score(
    base: int,
    indirect: int = 0,
    independent_sources: int = 1,
    provenance: int = 0,
    precision: int = 0,
    penalties: int = 0,
    dna_corroborated: bool = False,
) -> dict:
    if base not in VALID_BASE_VALUES:
        raise ValueError(f"Base score must be one of {sorted(VALID_BASE_VALUES)}, got {base}")
    if indirect not in (0, 5):
        raise ValueError(f"Indirect penalty must be 0 or 5, got {indirect}")
    corrob = corroboration_points(independent_sources, dna_corroborated=dna_corroborated)
    prov = max(0, min(10, int(provenance)))
    prec = max(0, min(10, int(precision)))
    pen = max(0, int(penalties))
    raw = base - indirect + corrob + prov + prec - pen
    score = max(0, min(100, raw))
    tier = expected_tier(score)
    breakdown = f"Base {base} - Indirect {indirect} + Corrob {corrob} + Prov {prov} + Prec {prec} - Penalty {pen} = {score}"
    return {
        "score": score,
        "tier": tier,
        "corroboration_bonus": corrob,
        "breakdown": breakdown,
    }


def evaluate_dna_match(
    shared_cm: float,
    predicted_relationship: str,
    triangulated: bool = False,
    endogamy: bool = False,
) -> dict:
    """Evaluate a DNA match against Shared cM Project v4 bounds per BCG DNA Standards 51-57."""
    rel = predicted_relationship.strip().lower().replace("-", "_").replace(" ", "_")
    if rel not in SHARED_CM_RANGES:
        return {
            "plausibility": "unknown_relationship",
            "gps_corroboration_eligible": False,
            "penalty_suggested": 0,
            "note": f"Relationship '{predicted_relationship}' not in standard table; review manually.",
        }

    lo, hi, avg = SHARED_CM_RANGES[rel]
    if lo <= shared_cm <= hi:
        if endogamy and shared_cm < 90.0 and not triangulated:
            return {
                "plausibility": "possible_outlier",
                "gps_corroboration_eligible": False,
                "penalty_suggested": 0,
                "note": f"{shared_cm} cM within {rel} range ({lo}-{hi}), but endogamy caveat with <90 cM and no triangulation blocks corroboration.",
            }
        eligible = triangulated or shared_cm >= 40.0
        return {
            "plausibility": "plausible",
            "gps_corroboration_eligible": eligible,
            "penalty_suggested": 0,
            "note": f"{shared_cm} cM fits {rel} range ({lo}-{hi}, avg {avg}).",
        }

    # Allow 15% soft margin as possible_outlier before calling implausible_refutes
    if (lo * 0.85) <= shared_cm <= (hi * 1.15):
        return {
            "plausibility": "possible_outlier",
            "gps_corroboration_eligible": False,
            "penalty_suggested": 0,
            "note": f"{shared_cm} cM is borderline outside {rel} range ({lo}-{hi}); check half-relationship or endogamy.",
        }

    return {
        "plausibility": "implausible_refutes",
        "gps_corroboration_eligible": False,
        "penalty_suggested": 35 if rel in ("parent_child", "full_sibling", "grandparent_grandchild", "aunt_uncle", "1c") else 15,
        "note": f"{shared_cm} cM is outside empirical {rel} range ({lo}-{hi}, avg {avg}); refutes relationship unless NPE/half/pedigree error.",
    }


def check_claims_ledger(workspace: str) -> tuple[list[str], list[str]]:
    claims_path = os.path.join(workspace, "03_knowledge", "ledger", "claims.jsonl")
    dedup_path = os.path.join(workspace, "01_catalog", "dedup_groups.json")
    dna_path = os.path.join(workspace, "03_knowledge", "ledger", "dna_matches.jsonl")

    dedup_groups = {}
    if os.path.isfile(dedup_path):
        with open(dedup_path, "r", encoding="utf-8") as df:
            dedup_groups = json.load(df).get("groups", {})

    errors: list[str] = []
    warnings: list[str] = []

    if os.path.isfile(claims_path):
        with open(claims_path, "r", encoding="utf-8") as cf:
            for ln_no, ln in enumerate(cf, 1):
                s = ln.strip()
                if not s:
                    continue
                cl = json.loads(s)
                cid = cl.get("id", f"line:{ln_no}")
                sc = cl.get("score")
                tr = cl.get("tier")
                if not isinstance(sc, int) or not (0 <= sc <= 100):
                    errors.append(f"{cid}: invalid score {sc}")
                    continue
                if tr != expected_tier(sc):
                    errors.append(f"{cid}: tier '{tr}' != expected '{expected_tier(sc)}' for score {sc}")
                ev = cl.get("evidence", [])
                ind_cnt, dup_warns = count_independent_sources(ev, dedup_groups)
                warnings.extend([f"{cid}: {w}" for w in dup_warns])
                recorded_cnt = cl.get("independent_source_count")
                if recorded_cnt is not None and recorded_cnt > ind_cnt:
                    errors.append(f"{cid}: independent_source_count={recorded_cnt} exceeds deduplicated active sources={ind_cnt}")
                if "base_score" in cl:
                    calc = compute_gps_score(
                        base=int(cl["base_score"]),
                        indirect=int(cl.get("indirect_penalty", 0)),
                        independent_sources=ind_cnt,
                        provenance=int(cl.get("provenance_bonus", 0)),
                        precision=int(cl.get("precision_bonus", 0)),
                        penalties=int(cl.get("penalties", 0)),
                        dna_corroborated=bool(cl.get("dna_corroborated", False)),
                    )
                    if calc["score"] != sc:
                        errors.append(f"{cid}: recorded score {sc} != computed {calc['score']} ({calc['breakdown']})")

    if os.path.isfile(dna_path):
        with open(dna_path, "r", encoding="utf-8") as dnf:
            for ln_no, ln in enumerate(dnf, 1):
                s = ln.strip()
                if not s:
                    continue
                dm = json.loads(s)
                did = dm.get("id", f"dna:{ln_no}")
                res = evaluate_dna_match(
                    shared_cm=float(dm.get("shared_cm", 0)),
                    predicted_relationship=dm.get("predicted_relationship", ""),
                    triangulated=bool(dm.get("triangulated_group")),
                    endogamy=bool(dm.get("endogamy_caveat", False)),
                )
                if dm.get("plausibility") and dm["plausibility"] != res["plausibility"]:
                    warnings.append(f"{did}: recorded plausibility '{dm['plausibility']}' vs computed '{res['plausibility']}' ({res['note']})")

    return errors, warnings


def main():
    parser = argparse.ArgumentParser(description="Validate GPS 0-100 math and BCG DNA plausibility.")
    parser.add_argument("--workspace", help="Workspace root containing 03_knowledge/ledger/claims.jsonl")
    parser.add_argument("--dna-cm", type=float, help="Optional single DNA check: shared cM")
    parser.add_argument("--dna-rel", help="Optional single DNA check: relationship (e.g. 2c, 1c1r)")
    parser.add_argument("--triangulated", action="store_true")
    parser.add_argument("--endogamy", action="store_true")
    args = parser.parse_args()

    if args.dna_cm is not None and args.dna_rel:
        print(json.dumps(evaluate_dna_match(args.dna_cm, args.dna_rel, args.triangulated, args.endogamy), indent=2))
        return

    if not args.workspace:
        parser.error("Provide --workspace <dir> or --dna-cm + --dna-rel.")

    errors, warnings = check_claims_ledger(os.path.abspath(args.workspace))
    for w in warnings:
        print(f"WARN: {w}")
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    if errors:
        sys.exit(1)
    print(f"SCORE CHECK PASSED (0 errors, {len(warnings)} warnings)")


if __name__ == "__main__":
    main()
