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
                "bio_markdown": "",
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


STORY_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Family History &amp; Verified Pedigree</title>
  <link rel="stylesheet" href="styles.css" />
</head>
<body>
  <header class="topbar">
    <div class="brand">
      <h1>Family History &amp; Pedigree</h1>
      <p class="subtitle">Verified against primary records with full source traceability</p>
    </div>
    <div class="controls">
      <label class="toggle">
        <input type="checkbox" id="includeResearchToggle" checked />
        <span>Include Agent-Researched Additions</span>
      </label>
      <input type="search" id="searchInput" placeholder="Search people, places, or claims..." />
    </div>
  </header>
  <nav class="tabs">
    <button class="tab active" data-tab="overview">Overview &amp; Pedigree</button>
    <button class="tab" data-tab="people">People &amp; Stories</button>
    <button class="tab" data-tab="timeline">Timeline</button>
    <button class="tab" data-tab="arguments">Proof Arguments</button>
  </nav>
  <main id="app"></main>
  <dialog id="citationDialog">
    <div class="dialog-head">
      <h3 id="citTitle">Source Citation</h3>
      <button onclick="document.getElementById('citationDialog').close()">Close</button>
    </div>
    <div id="citBody"></div>
  </dialog>
  <script src="data.js"></script>
  <script src="app.js"></script>
</body>
</html>
"""

STORY_CSS = """
:root { --bg:#faf7f2; --card:#fff; --ink:#1f2937; --muted:#6b7280; --border:#e5dfd5; --accent:#0f766e; --strong:#059669; --mod:#0284c7; --weak:#d97706; --disp:#dc2626; }
* { box-sizing:border-box; }
body { margin:0; font-family: Georgia, "Times New Roman", serif; background:var(--bg); color:var(--ink); line-height:1.55; }
.topbar { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:1rem; padding:1.25rem 2rem; background:#1e293b; color:#f8fafc; }
.topbar h1 { margin:0; font-size:1.5rem; }
.subtitle { margin:0.2rem 0 0; font-size:0.9rem; color:#cbd5e1; font-family: system-ui, sans-serif; }
.controls { display:flex; gap:1rem; align-items:center; font-family: system-ui, sans-serif; font-size:0.9rem; }
.controls input[type="search"] { padding:0.45rem 0.75rem; border-radius:6px; border:1px solid #475569; min-width:230px; }
.tabs { display:flex; gap:0.5rem; padding:0.75rem 2rem; background:#fff; border-bottom:1px solid var(--border); font-family: system-ui, sans-serif; }
.tab { border:1px solid var(--border); background:#fff; padding:0.45rem 0.9rem; border-radius:6px; cursor:pointer; font-weight:600; }
.tab.active { background:var(--accent); color:#fff; border-color:var(--accent); }
main { max-width:1100px; margin:1.5rem auto; padding:0 1.25rem 3rem; }
.grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(290px, 1fr)); gap:1rem; }
.card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:1rem 1.15rem; box-shadow:0 1px 2px rgba(0,0,0,0.03); }
.card.tier-STRONG { border-left:5px solid var(--strong); }
.card.tier-MODERATE { border-left:5px solid var(--mod); }
.card.tier-WEAK { border-left:5px dashed var(--weak); }
.card.tier-DISPUTED { border-left:5px dashed var(--disp); }
.badge { display:inline-block; font-family:system-ui, sans-serif; font-size:0.72rem; font-weight:700; padding:0.15rem 0.5rem; border-radius:999px; background:#f1f5f9; color:#334155; margin-right:0.35rem; }
.badge.STRONG { background:#d1fae5; color:#065f46; }
.badge.MODERATE { background:#e0f2fe; color:#075985; }
.badge.WEAK { background:#fef3c7; color:#92400e; }
.badge.DISPUTED { background:#fee2e2; color:#991b1b; }
.badge.research { background:#ede9fe; color:#5b21b6; }
.badge.missing { background:#fee2e2; color:#991b1b; }
.badge.modified { background:#fef3c7; color:#92400e; }
.cit-btn { font-family:system-ui, sans-serif; font-size:0.78rem; color:var(--accent); background:none; border:1px solid #cbd5e1; border-radius:4px; padding:0.1rem 0.45rem; cursor:pointer; margin:0.15rem 0.25rem 0.15rem 0; }
.cit-btn.cit-warn { border-color:#d97706; color:#92400e; background:#fffbeb; }
.cit-btn:hover { background:#f0fdfa; }
.muted { color:var(--muted); font-family:system-ui, sans-serif; font-size:0.88rem; }
dialog { max-width:680px; width:92%; border:1px solid var(--border); border-radius:10px; padding:1.25rem; }
.dialog-head { display:flex; justify-content:space-between; align-items:center; margin-bottom:0.75rem; }
blockquote { margin:0.5rem 0; padding:0.5rem 0.75rem; background:#f8fafc; border-left:3px solid var(--accent); font-style:italic; }
img.thumb-preview { max-width:100%; border:1px solid var(--border); border-radius:6px; margin-top:0.5rem; }
"""

STORY_JS = """
const DATA = window.FAMILY_STORY_DATA || {};
let activeTab = "overview";
let includeResearch = true;
let query = "";

function tierClass(tier) {
  if (!tier) return "WEAK";
  if (tier.startsWith("DISPUTED") || tier.startsWith("UNSUBSTANTIATED")) return "DISPUTED";
  return tier;
}

function activeClaims() {
  return (DATA.claims || []).filter(c => {
    const evs = (c.evidence || []).filter(e => e.review_status !== "quarantined" && (includeResearch || e.origin !== "agent_research"));
    if (evs.length === 0 && (c.evidence || []).length > 0 && !includeResearch) return false;
    if (query) {
      const blob = JSON.stringify(c).toLowerCase();
      if (!blob.includes(query)) return false;
    }
    return true;
  });
}

function visibleEvidence(claim) {
  return (claim.evidence || []).filter(e => e.review_status !== "quarantined" && (includeResearch || e.origin !== "agent_research"));
}

function resolveSource(ev) {
  const shortHash = ev && ev.sha256 ? String(ev.sha256).slice(0, 12) : "";
  const reg = shortHash ? (DATA.source_by_hash || {})[shortHash] : null;
  const path = (reg && reg.path) || (ev && ev.source_path) || "";
  const archiveStatus = (ev && ev.archive_status) || (reg && reg.status) || "present";
  return { path, shortHash, archiveStatus };
}

function resolveThumb(ev) {
  const { path, shortHash } = resolveSource(ev);
  if (shortHash && (DATA.thumb_by_hash || {})[shortHash]) {
    return DATA.thumb_by_hash[shortHash];
  }
  const bySrc = DATA.thumb_by_source || {};
  return bySrc[path] || (ev && bySrc[ev.source_path]) || null;
}

function archiveStatusBadge(status) {
  if (status === "missing_from_sources") {
    return `<span class="badge missing">Missing from sources/ (cached)</span>`;
  }
  if (status === "source_modified_reverify") {
    return `<span class="badge modified">Source modified — re-verify</span>`;
  }
  return "";
}

function openCitation(claimId, evIdx) {
  const cl = (DATA.claims || []).find(c => c.id === claimId);
  if (!cl) return;
  const ev = visibleEvidence(cl)[evIdx];
  if (!ev) return;
  document.getElementById("citTitle").textContent = `${cl.subject} — ${cl.claim_type}`;
  const { path, shortHash, archiveStatus } = resolveSource(ev);
  const thumb = resolveThumb(ev);
  let html = `<p><span class="badge">${ev.source_class || "Source"}</span> <span class="badge">${ev.origin || "user_archive"}</span> <span class="badge">${ev.review_status || "approved"}</span>${archiveStatusBadge(archiveStatus)}</p>`;
  html += `<p class="muted"><strong>Path:</strong> <code>${path}</code>${shortHash ? ` <span class="muted">(${shortHash})</span>` : ""}<br/><strong>Locator:</strong> ${ev.locator || "N/A"}</p>`;
  if (ev.quote) html += `<blockquote>"${ev.quote}"</blockquote>`;
  if (thumb) html += `<img class="thumb-preview" src="thumbs/${thumb}" alt="Source scan preview" />`;
  document.getElementById("citBody").innerHTML = html;
  document.getElementById("citationDialog").showModal();
}

function renderOverview(root) {
  const claims = activeClaims();
  const strong = claims.filter(c => c.tier === "STRONG").length;
  const openConf = (DATA.contradictions || []).filter(x => x.status !== "resolved").length;
  const ah = DATA.archive_health || {};
  const delNote = ah.deleted_files_count ? ` · ${ah.deleted_files_count} tombstoned` : "";
  let html = `<div class="grid">
    <div class="card"><h3>People</h3><p style="font-size:1.8rem;margin:0">${(DATA.people || []).length}</p><p class="muted">Resolved individuals</p></div>
    <div class="card"><h3>Audited Claims</h3><p style="font-size:1.8rem;margin:0">${claims.length}</p><p class="muted">${strong} STRONG (85-100 GPS)</p></div>
    <div class="card"><h3>Open Conflicts</h3><p style="font-size:1.8rem;margin:0">${openConf}</p><p class="muted">Tracked transparently</p></div>
    <div class="card"><h3>Archive Files</h3><p style="font-size:1.8rem;margin:0">${ah.total_real_files || 0}</p><p class="muted">100% accounted for${delNote}</p></div>
  </div>`;
  if (DATA.goals) html += `<div class="card" style="margin-top:1rem"><h3>Research Scope</h3><pre style="white-space:pre-wrap;font-family:inherit">${DATA.goals}</pre></div>`;
  html += `<h2 style="margin-top:1.5rem">Pedigree Connections</h2><div class="grid">`;
  for (const p of (DATA.people || [])) {
    const pClaims = claims.filter(c => c.person_id === p.id);
    const topScore = pClaims.length ? Math.max(...pClaims.map(c => c.score || 0)) : 0;
    const tc = pClaims.length ? tierClass(pClaims[0].tier) : "WEAK";
    html += `<div class="card tier-${tc}"><strong>${p.name}</strong> <span class="muted">(${p.birth_year || "?"}–${p.death_year || "?"})</span><br/><span class="muted">${p.lineage_branch || ""}</span><br/><span class="badge ${tc}">Max GPS: ${topScore}</span></div>`;
  }
  html += `</div>`;
  root.innerHTML = html;
}

function renderPeople(root) {
  const claims = activeClaims();
  const people = (DATA.people || []).filter(p => !query || JSON.stringify(p).toLowerCase().includes(query) || claims.some(c => c.person_id === p.id));
  let html = "";
  for (const p of people) {
    const pClaims = claims.filter(c => c.person_id === p.id);
    html += `<div class="card" style="margin-bottom:1rem"><h3>${p.name} <span class="muted">(${p.birth_year || "?"}–${p.death_year || "?"})</span></h3>`;
    if (p.bio_markdown) html += `<p>${p.bio_markdown.slice(0, 600)}</p>`;
    for (const cl of pClaims) {
      const tc = tierClass(cl.tier);
      const evs = visibleEvidence(cl);
      const hasRes = evs.some(e => e.origin === "agent_research");
      const btns = evs.map((e, i) => {
        const { path, archiveStatus } = resolveSource(e);
        const label = path ? path.split('/').pop() : e.source_id;
        const warnCls = archiveStatus !== "present" ? " cit-warn" : "";
        const warnPrefix = archiveStatus === "missing_from_sources" ? "⚠ " : (archiveStatus === "source_modified_reverify" ? "↻ " : "");
        return `<button class="cit-btn${warnCls}" onclick="openCitation('${cl.id}', ${i})">[${i+1}] ${warnPrefix}${label}</button>`;
      }).join("");
      html += `<div class="card tier-${tc}" style="margin-top:0.5rem"><span class="badge ${tc}">${cl.score}/100 ${cl.tier}</span>${hasRes ? '<span class="badge research">Includes Agent Research</span>' : ''}<strong>${cl.claim_type}:</strong> ${cl.assertion}<div>${btns}</div></div>`;
    }
    html += `</div>`;
  }
  root.innerHTML = html || `<p class="muted">No matching people or claims.</p>`;
}

function renderTimeline(root) {
  const claims = activeClaims().slice().sort((a, b) => String(a.value || "9999").localeCompare(String(b.value || "9999")));
  let html = `<div class="card"><h2>Chronological Timeline</h2>`;
  for (const cl of claims) {
    const tc = tierClass(cl.tier);
    html += `<p><span class="badge ${tc}">${cl.value || "undated"}</span> <strong>${cl.subject}</strong> — ${cl.assertion} <span class="muted">(${cl.score}/100)</span></p>`;
  }
  html += `</div>`;
  root.innerHTML = html;
}

function renderArguments(root) {
  const pas = DATA.proof_arguments || [];
  let html = pas.map(pa => `<div class="card" style="margin-bottom:1rem"><h3>${pa.title}</h3><pre style="white-space:pre-wrap;font-family:inherit">${pa.body}</pre></div>`).join("");
  root.innerHTML = html || `<div class="card"><p class="muted">No formal BCG Proof Arguments authored yet.</p></div>`;
}

function render() {
  const root = document.getElementById("app");
  if (activeTab === "overview") renderOverview(root);
  else if (activeTab === "people") renderPeople(root);
  else if (activeTab === "timeline") renderTimeline(root);
  else renderArguments(root);
}

document.querySelectorAll(".tab").forEach(btn => btn.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");
  activeTab = btn.dataset.tab;
  render();
}));
document.getElementById("includeResearchToggle").addEventListener("change", e => { includeResearch = e.target.checked; render(); });
document.getElementById("searchInput").addEventListener("input", e => { query = e.target.value.trim().toLowerCase(); render(); });
render();
"""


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

    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(STORY_HTML)
    with open(os.path.join(out, "styles.css"), "w", encoding="utf-8") as f:
        f.write(STORY_CSS)
    with open(os.path.join(out, "app.js"), "w", encoding="utf-8") as f:
        f.write(STORY_JS)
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
