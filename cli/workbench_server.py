#!/usr/bin/env python3
"""
Localhost Researcher Workbench App & Server (`gw workbench`).

Builds the interactive Researcher Workbench SPA in `06_published/workbench/` and serves
it on `127.0.0.1:<port>` with live endpoints that write human decisions atomically to
`human_input/decisions.jsonl` and replay them onto canonical state.
"""
import argparse
import datetime
import functools
import http.server
import json
import os
import sys
import urllib.parse

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import build_story_site  # noqa: E402
import state_graph  # noqa: E402

WORKBENCH_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Genealogy Researcher Workbench</title>
  <link rel="stylesheet" href="styles.css" />
</head>
<body>
  <header class="topbar">
    <div>
      <h1>Genealogy Researcher Workbench</h1>
      <p class="sub">Adjudicate contradictions, review agent discoveries, merge entities &amp; manage research</p>
    </div>
    <div class="actions">
      <button id="rebuildBtn" class="btn primary">Rebuild Story Site &amp; Sync</button>
      <span id="statusBanner" class="pill">Ready</span>
    </div>
  </header>
  <nav class="tabs">
    <button class="tab active" data-tab="contradictions">Contradictions</button>
    <button class="tab" data-tab="inbox">Research Inbox</button>
    <button class="tab" data-tab="merges">Merge Queue</button>
    <button class="tab" data-tab="weak">Weak Claims &amp; DNA</button>
    <button class="tab" data-tab="health">Research Log &amp; Health</button>
  </nav>
  <main id="workbenchRoot"></main>
  <script src="app.js"></script>
</body>
</html>
"""

WORKBENCH_CSS = """
:root { --bg:#0f172a; --panel:#1e293b; --card:#ffffff; --ink:#0f172a; --muted:#64748b; --border:#cbd5e1; --accent:#2563eb; --ok:#059669; --warn:#d97706; --bad:#dc2626; }
* { box-sizing:border-box; }
body { margin:0; font-family: system-ui, -apple-system, sans-serif; background:#f1f5f9; color:var(--ink); }
.topbar { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:1rem; padding:1rem 1.5rem; background:var(--bg); color:#f8fafc; }
.topbar h1 { margin:0; font-size:1.3rem; }
.sub { margin:0.2rem 0 0; font-size:0.85rem; color:#94a3b8; }
.actions { display:flex; align-items:center; gap:0.75rem; }
.tabs { display:flex; flex-wrap:wrap; gap:0.5rem; padding:0.75rem 1.5rem; background:#fff; border-bottom:1px solid var(--border); }
.tab { padding:0.45rem 0.9rem; border:1px solid var(--border); border-radius:6px; background:#fff; cursor:pointer; font-weight:600; }
.tab.active { background:var(--accent); color:#fff; border-color:var(--accent); }
main { max-width:1200px; margin:1.25rem auto; padding:0 1rem 3rem; }
.card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:1rem 1.2rem; margin-bottom:1rem; }
.split { display:grid; grid-template-columns:1fr 1fr; gap:1rem; margin:0.75rem 0; }
.side { background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:0.75rem; }
.btn { padding:0.4rem 0.8rem; border-radius:6px; border:1px solid var(--border); background:#fff; cursor:pointer; font-weight:600; font-size:0.85rem; margin-right:0.4rem; }
.btn.primary { background:var(--accent); color:#fff; border-color:var(--accent); }
.btn.ok { background:var(--ok); color:#fff; border-color:var(--ok); }
.btn.bad { background:var(--bad); color:#fff; border-color:var(--bad); }
.pill { display:inline-block; padding:0.2rem 0.6rem; border-radius:999px; font-size:0.75rem; font-weight:700; background:#e2e8f0; color:#1e293b; }
.pill.CRITICAL, .pill.quarantined { background:#fee2e2; color:#991b1b; }
.pill.HIGH, .pill.unreviewed { background:#fef3c7; color:#92400e; }
.pill.resolved, .pill.accepted { background:#d1fae5; color:#065f46; }
table { width:100%; border-collapse:collapse; font-size:0.88rem; }
th, td { text-align:left; padding:0.5rem; border-bottom:1px solid #e2e8f0; }
img.thumb { max-width:260px; max-height:220px; border:1px solid var(--border); border-radius:4px; margin-top:0.4rem; display:block; }
"""

WORKBENCH_JS = """
let STATE = {};
let ACTIVE_TAB = "contradictions";

function setStatus(msg) {
  document.getElementById("statusBanner").textContent = msg;
}

async function fetchState() {
  const res = await fetch("/api/state");
  STATE = await res.json();
  render();
}

async function postDecision(payload) {
  setStatus("Saving decision...");
  const res = await fetch("/api/decision", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) { setStatus("Error: " + (data.error || "failed")); return; }
  STATE = data.state;
  setStatus("Decision saved & synced");
  render();
}

async function requestResearch(ticketId) {
  setStatus("Queueing research...");
  const res = await fetch("/api/research-request", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ticket_id: ticketId }),
  });
  const data = await res.json();
  setStatus("Queued: " + (data.prompt || ticketId));
}

function resolveWorkbenchSource(sc) {
  const shortHash = sc && sc.sha256 ? String(sc.sha256).slice(0, 12) : "";
  const reg = shortHash ? (STATE.source_by_hash || {})[shortHash] : null;
  const path = (reg && reg.path) || (sc && sc.source_path) || "";
  const archiveStatus = (sc && sc.archive_status) || (reg && reg.status) || "present";
  const thumb = (shortHash && (STATE.thumb_by_hash || {})[shortHash])
    || (STATE.thumb_by_source || {})[path]
    || (sc && (STATE.thumb_by_source || {})[sc.source_path])
    || null;
  return { path, shortHash, archiveStatus, thumb };
}

function renderContradictions(root) {
  const items = STATE.contradictions || [];
  if (!items.length) { root.innerHTML = `<div class="card">No contradictions logged.</div>`; return; }
  root.innerHTML = items.map(x => {
    const sides = (x.sides || []).map((s, idx) => {
      const srcs = (s.sources || []).map(sc => {
        const { path, archiveStatus, thumb: th } = resolveWorkbenchSource(sc);
        const stPill = archiveStatus === "missing_from_sources"
          ? ` <span class="pill CRITICAL">missing from sources/</span>`
          : (archiveStatus === "source_modified_reverify" ? ` <span class="pill HIGH">source modified — re-verify</span>` : "");
        return `<div style="margin-top:0.35rem"><code>${path}</code> (${sc.locator || ""})${stPill}<br/><em>"${sc.quote || ""}"</em>${th ? `<img class="thumb" src="/thumb/${th}" />` : ""}</div>`;
      }).join("");
      return `<div class="side"><strong>Side ${idx+1}: ${s.value || ""}</strong>${srcs}</div>`;
    }).join("");
    const valA = x.sides?.[0]?.value || "";
    const valB = x.sides?.[1]?.value || "";
    return `<div class="card">
      <div><span class="pill ${x.severity}">${x.severity}</span> <span class="pill ${x.status}">${x.status}</span> <strong>${x.id}: ${x.subject}</strong> (${x.attribute})</div>
      <div class="split">${sides}</div>
      <div>
        <button class="btn ok" onclick='postDecision(${JSON.stringify({action:"adjudicate_contradiction",target_id:x.id,accepted_value:valA,rationale:"Accepted Side 1 in Workbench",lock:true})})'>Accept Side 1</button>
        <button class="btn ok" onclick='postDecision(${JSON.stringify({action:"adjudicate_contradiction",target_id:x.id,accepted_value:valB,rationale:"Accepted Side 2 in Workbench",lock:true})})'>Accept Side 2</button>
        <button class="btn primary" onclick='requestResearch(${JSON.stringify(x.id)})'>Trigger Targeted Research</button>
      </div>
    </div>`;
  }).join("");
}

function renderInbox(root) {
  const items = STATE.research_sources || [];
  if (!items.length) { root.innerHTML = `<div class="card">No agent-discovered research sources yet.</div>`; return; }
  root.innerHTML = items.map(r => `<div class="card">
    <span class="pill ${r.review_status}">${r.review_status}</span> <strong>${r.id}</strong> — <code>${r.workspace_path}</code>
    <div style="margin-top:0.5rem">
      <button class="btn ok" onclick='postDecision(${JSON.stringify({action:"review_research_source",target_id:r.id,status:"accepted"})})'>Accept</button>
      <button class="btn bad" onclick='postDecision(${JSON.stringify({action:"review_research_source",target_id:r.id,status:"quarantined"})})'>Quarantine</button>
    </div>
  </div>`).join("");
}

function renderMerges(root) {
  const merges = (STATE.links || []).filter(l => l.rel_type === "possible_same_as");
  if (!merges.length) { root.innerHTML = `<div class="card">No borderline entity merges pending.</div>`; return; }
  root.innerHTML = merges.map(l => `<div class="card">
    <strong>${l.from_id}</strong> &harr; <strong>${l.to_id}</strong> <span class="pill">${l.resolution || "pending"}</span>
    <p>${l.notes || ""}</p>
    <button class="btn ok" onclick='postDecision(${JSON.stringify({action:"resolve_merge",pair:[l.from_id,l.to_id],decision:"merge",canonical_id:l.from_id})})'>Merge</button>
    <button class="btn bad" onclick='postDecision(${JSON.stringify({action:"resolve_merge",pair:[l.from_id,l.to_id],decision:"distinct"})})'>Keep Distinct</button>
  </div>`).join("");
}

function renderWeak(root) {
  const weak = (STATE.claims || []).filter(c => (c.score || 0) < 65);
  const dna = STATE.dna_matches || [];
  let html = `<div class="card"><h3>Weak Claims &amp; Brick Walls (&lt; 65 GPS)</h3><table><tr><th>ID</th><th>Score</th><th>Tier</th><th>Subject</th><th>Weaknesses</th><th>Action</th></tr>`;
  html += weak.map(c => `<tr><td>${c.id}</td><td>${c.score}</td><td>${c.tier}</td><td>${c.subject}</td><td>${c.weaknesses || ""}</td><td><button class="btn primary" onclick='requestResearch(${JSON.stringify(c.id)})'>Research</button></td></tr>`).join("");
  html += `</table></div>`;
  html += `<div class="card"><h3>BCG DNA Matches (${dna.length})</h3><table><tr><th>ID</th><th>Match</th><th>Shared cM</th><th>Predicted</th><th>Plausibility</th><th>Triangulated</th></tr>`;
  html += dna.map(d => `<tr><td>${d.id}</td><td>${d.match_name}</td><td>${d.shared_cm}</td><td>${d.predicted_relationship}</td><td>${d.plausibility || ""}</td><td>${d.triangulated_group || "No"}</td></tr>`).join("");
  html += `</table></div>`;
  root.innerHTML = html;
}

function renderHealth(root) {
  const ah = STATE.archive_health || {};
  const pii = ah.pii_warning_files || [];
  const log = STATE.search_log || [];
  let html = `<div class="card"><h3>Archive Health</h3><p>Total real files: <strong>${ah.total_real_files || 0}</strong> | Unique: <strong>${ah.unique_files || 0}</strong> | Exact duplicates: <strong>${ah.exact_duplicates || 0}</strong> | Agent research: <strong>${ah.agent_research_files || 0}</strong></p>`;
  if (ah.deleted_files_count) {
    html += `<p style="color:#92400e"><strong>Tombstoned / Missing Sources:</strong> ${ah.deleted_files_count} (${ah.cited_missing_sources_count || 0} cited in claims/contradictions — cached extractions &amp; thumbnails preserved)</p>`;
  }
  if (pii.length) html += `<p style="color:#991b1b"><strong>PII Warnings (${pii.length}):</strong> ${pii.map(p => p.path).join(", ")}</p>`;
  html += `</div><div class="card"><h3>Anti-Duplication Search Log (${log.length})</h3><table><tr><th>Time</th><th>Ticket</th><th>Person</th><th>Repository</th><th>Query</th><th>Result</th></tr>`;
  html += log.map(r => `<tr><td>${r.ts}</td><td>${r.ticket_id}</td><td>${r.person_id}</td><td>${r.repository}</td><td>${r.query}</td><td>${r.result}</td></tr>`).join("");
  html += `</table></div>`;
  root.innerHTML = html;
}

function render() {
  const root = document.getElementById("workbenchRoot");
  if (ACTIVE_TAB === "contradictions") renderContradictions(root);
  else if (ACTIVE_TAB === "inbox") renderInbox(root);
  else if (ACTIVE_TAB === "merges") renderMerges(root);
  else if (ACTIVE_TAB === "weak") renderWeak(root);
  else renderHealth(root);
}

document.querySelectorAll(".tab").forEach(btn => btn.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");
  ACTIVE_TAB = btn.dataset.tab;
  render();
}));
document.getElementById("rebuildBtn").addEventListener("click", async () => {
  setStatus("Rebuilding...");
  const res = await fetch("/api/rebuild", { method: "POST" });
  const data = await res.json();
  STATE = data.state;
  setStatus("Story site rebuilt");
  render();
});
fetchState();
"""


def build_workbench_assets(workspace: str, out_dir: str | None = None) -> str:
    ws = os.path.abspath(workspace)
    out = os.path.abspath(out_dir or os.path.join(ws, "06_published", "workbench"))
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(WORKBENCH_HTML)
    with open(os.path.join(out, "styles.css"), "w", encoding="utf-8") as f:
        f.write(WORKBENCH_CSS)
    with open(os.path.join(out, "app.js"), "w", encoding="utf-8") as f:
        f.write(WORKBENCH_JS)
    return out


class WorkbenchHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, workspace: str, static_dir: str, **kwargs):
        self.workspace = workspace
        super().__init__(*args, directory=static_dir, **kwargs)

    def log_message(self, format, *args):
        pass

    def send_json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/state":
            self.send_json(200, build_story_site.compile_ssot_bundle(self.workspace))
            return
        if parsed.path.startswith("/thumb/"):
            fname = os.path.basename(urllib.parse.unquote(parsed.path[len("/thumb/"):]))
            thumbs_dir = os.path.abspath(os.path.join(self.workspace, "02_extractions", "thumbs"))
            target = os.path.abspath(os.path.join(thumbs_dir, fname))
            if not target.startswith(thumbs_dir + os.sep) or not os.path.isfile(target):
                self.send_error(404, "Thumbnail not found")
                return
            with open(target, "rb") as tf:
                data = tf.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        try:
            if parsed.path == "/api/decision":
                payload = self.read_json_body()
                if "action" not in payload:
                    self.send_json(400, {"error": "Missing 'action' field"})
                    return
                row = state_graph.append_decision(self.workspace, payload)
                sync = state_graph.sync_state(self.workspace)
                self.send_json(200, {"recorded": row, "sync": sync, "state": build_story_site.compile_ssot_bundle(self.workspace)})
                return

            if parsed.path == "/api/research-request":
                payload = self.read_json_body()
                ticket = payload.get("ticket_id", "")
                req_path = os.path.join(self.workspace, "04_audit", "research_requests.jsonl")
                os.makedirs(os.path.dirname(req_path), exist_ok=True)
                entry = {
                    "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "ticket_id": ticket,
                    "notes": payload.get("notes", ""),
                }
                with open(req_path, "a", encoding="utf-8") as rf:
                    rf.write(json.dumps(entry) + "\n")
                self.send_json(200, {"queued": entry, "prompt": f"Run gw-research-sprint on ticket {ticket}"})
                return

            if parsed.path == "/api/rebuild":
                sync = state_graph.sync_state(self.workspace)
                story = build_story_site.build_story_site(self.workspace)
                self.send_json(200, {"sync": sync, "story": story, "state": build_story_site.compile_ssot_bundle(self.workspace)})
                return

            self.send_json(404, {"error": "Unknown endpoint"})
        except Exception as e:
            self.send_json(500, {"error": str(e)})


def create_server(workspace: str, host: str = "127.0.0.1", port: int = 8765) -> http.server.ThreadingHTTPServer:
    ws = os.path.abspath(workspace)
    static_dir = build_workbench_assets(ws)
    handler = functools.partial(WorkbenchHandler, workspace=ws, static_dir=static_dir)
    return http.server.ThreadingHTTPServer((host, port), handler)


def main():
    parser = argparse.ArgumentParser(description="Build and serve localhost Researcher Workbench.")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--build-only", action="store_true", help="Only write static workbench assets without starting server")
    args = parser.parse_args()

    out = build_workbench_assets(args.workspace)
    if args.build_only:
        print(f"WORKBENCH ASSETS BUILT: {out}")
        return

    srv = create_server(args.workspace, args.host, args.port)
    print(f"RESEARCHER WORKBENCH SERVING at http://{args.host}:{srv.server_port} (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nWorkbench stopped.")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
