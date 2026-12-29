"""
run_workflow script: Bounded Closed-Loop Archival Research Sprint.

Args:
  workspace (str): Absolute path to family genealogy workspace
  ticket_id (str, optional): Specific contradiction/claim ID (e.g. X-014); omit for bounded Tier 1-2 batch
  max_tickets (int, optional): Max tickets in batch mode (default: 5)
  max_rounds (int, optional): Max search rounds per ticket (default: 3)
"""
import json
import os

ws = args["workspace"]
ticket_id = args.get("ticket_id", "")
max_tickets = int(args.get("max_tickets", 5))
max_rounds = int(args.get("max_rounds", 3))
plugin_dir = os.path.expanduser("~/.gemini/config/plugins/genealogy-workforce")
gw = os.path.join(plugin_dir, "cli", "gw.py")

phase("Select Bounded Research Tickets")
tickets = []
if ticket_id:
    tickets = [{"ticket_id": ticket_id}]
else:
    rq_path = os.path.join(ws, "04_audit", "research_queue.json")
    if os.path.isfile(rq_path):
        with open(rq_path, "r", encoding="utf-8") as f:
            all_t = json.load(f).get("tickets", [])
        open_t = [t for t in all_t if t.get("status", "open") == "open" and int(t.get("tier", 3)) <= 2]
        tickets = open_t[:max_tickets]

log(f"Dispatching {len(tickets)} bounded ticket(s) (max_rounds={max_rounds})...")
if tickets:
    phase("Execute Tiered Archival Research")
    results = await parallel(
        tickets,
        lambda t: agent(
            f"Workspace: {ws}\nTicket: {json.dumps(t)}\nMax search rounds: {max_rounds}.\nFollow `{plugin_dir}/skills/gw-research-sprint/SKILL.md`: verify internal manifest first, run `gw.py log-search --check` before every query, log every attempt, capture found records exclusively via `gw.py add-research-source`, or write a Human Action Packet in `05_research_log/human_packets/` on paywall/courthouse/DNA.",
            schema={"type": "object", "properties": {"ticket_id": {"type": "string"}, "outcome": {"type": "string"}, "new_research_ids": {"type": "array", "items": {"type": "string"}}}},
            role=f"Research {t.get('ticket_id', 'ticket')}",
            type_name="gw-researcher",
        ),
    )
    log(f"Research outcomes: {results}")

    phase("Incremental Re-Ingest & Dirty-Set Re-Audit")
    prep = await call_tool("run_command", CommandLine=f'python3 "{gw}" ingest --workspace "{ws}" && python3 "{gw}" media-extract --workspace "{ws}" --include-text && python3 "{gw}" sync-state --workspace "{ws}"', toolSummary="Re-ingest research_sources")
    log(prep)

    state_path = os.path.join(ws, "01_catalog", "state.json")
    with open(state_path, "r", encoding="utf-8") as sf:
        st = json.load(sf)
    dirty = st.get("dirty_people", [])
    await agent(
        f"Workspace: {ws}\nIncremental dirty-set update for newly captured `research_sources/` items.\nDirty people: {dirty}\nNew uncached/dirty hashes: {st.get('dirty_hashes', [])}\nUpdate affected claims/contradictions/proof arguments/profiles while preserving `origin: agent_research`, `review_status: unreviewed`, and all `human_locked: true` records. Always create target files (`PA-###`, `X-###`, `C-####`) before referencing their IDs in prose. Run `gw.py score-check`, `gw.py sync-state`, and `gw.py verify`.",
        schema={"type": "string"},
        role="Incremental Re-Synthesizer",
        type_name="gw-synthesizer",
    )

    pub = await call_tool("run_command", CommandLine=f'python3 "{gw}" verify --workspace "{ws}" && python3 "{gw}" build-story --workspace "{ws}" && python3 "{gw}" workbench --workspace "{ws}" --build-only && python3 "{gw}" export-gedcom --workspace "{ws}"', toolSummary="Verify and republish outputs")
    log(pub)
