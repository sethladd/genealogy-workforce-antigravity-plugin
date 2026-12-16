"""
run_workflow script: Incremental Dirty-Set Rebuild (after remote sources/ syncs, moves,
additions, deletions, or Workbench decisions).

Args:
  workspace (str): Absolute path to family genealogy workspace
"""
import json
import os

ws = args["workspace"]
plugin_dir = os.path.expanduser("~/.gemini/config/plugins/genealogy-workforce")
gw = os.path.join(plugin_dir, "cli", "gw.py")

phase("Reconcile sources/, Media-Extract & Replay Human Decisions")
out = await call_tool(
    "run_command",
    CommandLine=f'python3 "{gw}" sync-sources --workspace "{ws}" && python3 "{gw}" media-extract --workspace "{ws}" --include-text && python3 "{gw}" sync-state --workspace "{ws}"',
    toolSummary="Reconcile sources, extract media, sync state",
)
log(out)

with open(os.path.join(ws, "01_catalog", "state.json"), "r", encoding="utf-8") as sf:
    st = json.load(sf)

if st.get("dirty_hashes") or st.get("dirty_people"):
    phase("Dirty-Set Re-Synthesis")
    await agent(
        f"Workspace: {ws}\n"
        f"New/modified dirty hashes detected: {st.get('dirty_hashes', [])}\n"
        f"Affected people (new, modified, or tombstoned sources): {st.get('dirty_people', [])}\n"
        f"Cited missing/superseded hashes: {st.get('cited_missing_hashes', [])}\n"
        f"Update only affected entity pages, claims, DNA matches (always include sha256), and contradictions while respecting all `human_locked: true` flags and preserving tombstoned citations cleanly. Run `gw.py score-check` and `gw.py sync-state`.",
        schema={"type": "string"},
        role="Incremental Re-Synthesizer",
        type_name="gw-synthesizer",
    )

phase("Verify & Republish")
pub = await call_tool("run_command", CommandLine=f'python3 "{gw}" verify --workspace "{ws}" && python3 "{gw}" build-story --workspace "{ws}" && python3 "{gw}" workbench --workspace "{ws}" --build-only && python3 "{gw}" export-gedcom --workspace "{ws}"', toolSummary="Verify and republish derived views")
log(pub)
